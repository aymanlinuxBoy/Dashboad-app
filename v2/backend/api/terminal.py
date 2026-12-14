"""Read-only kubectl command runner for the dashboard.

A command is parsed and checked against an allow-list before anything runs. Only these verbs
are accepted: get, describe, logs, top and events. Only the flags listed below are accepted,
and secrets and configmaps are never readable. The command runs as an argument list with no
shell, so pipes, redirects and $(...) are plain text that kubectl rejects.
"""
import logging
import re
import shlex
import subprocess

log = logging.getLogger('dashboard.terminal')

MAX_COMMAND = 300
MAX_OUTPUT = 200_000
TIMEOUT_SECONDS = 30

VERBS = {'get', 'describe', 'logs', 'top', 'events'}
# Resource names a user may read. Secrets and configmaps are deliberately absent.
RESOURCES = {
    'pod', 'pods', 'po', 'node', 'nodes', 'no', 'namespace', 'namespaces', 'ns',
    'event', 'events', 'ev', 'deployment', 'deployments', 'deploy', 'daemonset', 'daemonsets', 'ds',
    'statefulset', 'statefulsets', 'sts', 'replicaset', 'replicasets', 'rs', 'job', 'jobs',
    'cronjob', 'cronjobs', 'service', 'services', 'svc', 'persistentvolume', 'persistentvolumes', 'pv',
    'persistentvolumeclaim', 'persistentvolumeclaims', 'pvc',
}
TOP_RESOURCES = {'pod', 'pods', 'po', 'node', 'nodes', 'no'}
OUTPUTS = {'wide', 'json', 'yaml', 'name'}
K8S_NAME = re.compile(r'[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?')
SELECTOR = re.compile(r'[A-Za-z0-9_./=!,() -]{1,200}')
SINCE = re.compile(r'[0-9]{1,4}[smh]')

# Flags that take a value, and the check each value must pass.
VALUE_FLAGS = {
    '-n': ('namespace', K8S_NAME), '--namespace': ('namespace', K8S_NAME),
    '-c': ('container', K8S_NAME), '--container': ('container', K8S_NAME),
    '-o': ('output', OUTPUTS), '--output': ('output', OUTPUTS),
    '-l': ('selector', SELECTOR), '--selector': ('selector', SELECTOR),
    '--field-selector': ('field-selector', SELECTOR),
    '--tail': ('tail', re.compile(r'[0-9]{1,4}')),
    '--since': ('since', SINCE),
}
# Flags that take no value.
BOOL_FLAGS = {'-A', '--all-namespaces', '--previous', '-p'}


def _check(value, pattern):
    if isinstance(pattern, set):
        return value in pattern
    return pattern.fullmatch(value) is not None


def parse_command(text):
    """Return kubectl arguments for a read-only command, or raise ValueError with a reason."""
    if not text or not text.strip():
        raise ValueError('Enter a command, for example: get pods -n runai')
    if len(text) > MAX_COMMAND:
        raise ValueError('Command is too long.')
    try:
        tokens = shlex.split(text)
    except ValueError:
        raise ValueError('Command has unbalanced quotes.')
    if not tokens:
        raise ValueError('Enter a command, for example: get pods -n runai')

    verb, rest = tokens[0], tokens[1:]
    if verb not in VERBS:
        raise ValueError('Only get, describe, logs, top and events are allowed.')

    flags, positional = [], []
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok.startswith('-') and tok != '-':
            if tok in BOOL_FLAGS:
                flags.append(tok)
            else:
                name, _, value = tok.partition('=')
                if name not in VALUE_FLAGS:
                    raise ValueError('Flag %s is not allowed.' % name)
                if not value:
                    i += 1
                    if i >= len(rest):
                        raise ValueError('Flag %s needs a value.' % name)
                    value = rest[i]
                key, pattern = VALUE_FLAGS[name]
                if not _check(value, pattern):
                    raise ValueError('Value for %s is not valid.' % name)
                flags.extend([name, value])
        else:
            positional.append(tok)
        i += 1

    if len(positional) > 2:
        raise ValueError('Too many arguments.')

    if verb == 'events':
        if positional:
            raise ValueError('events takes no resource name. Try: events -A')
        args = ['events']
    elif verb == 'logs':
        if len(positional) != 1:
            raise ValueError('logs needs one pod name, for example: logs pod-name -n runai')
        pod = positional[0].split('/', 1)[-1] if positional[0].lower().startswith('pod') else positional[0]
        if not K8S_NAME.fullmatch(pod):
            raise ValueError('Pod name is not valid.')
        args = ['logs', pod]
    elif verb == 'top':
        if len(positional) != 1 or positional[0].lower().split('/')[0] not in TOP_RESOURCES:
            raise ValueError('top takes nodes or pods, for example: top pods -n runai')
        args = ['top', positional[0].lower()]
    else:  # get, describe
        if not positional:
            raise ValueError('Name a resource, for example: get pods -n runai')
        resource = positional[0].lower()
        base, _, name = resource.partition('/')
        if base not in RESOURCES:
            raise ValueError('That resource is not available here. Secrets and configmaps are never shown.')
        if name and not K8S_NAME.fullmatch(name):
            raise ValueError('Resource name is not valid.')
        if len(positional) == 2:
            if name:
                raise ValueError('Give the name once: resource/name or resource name.')
            name = positional[1].lower()
            if not K8S_NAME.fullmatch(name):
                raise ValueError('Resource name is not valid.')
            resource = base + '/' + name
        args = [verb, resource]

    if verb == 'logs':
        allowed_for_logs = {'-n', '--namespace', '-c', '--container', '--tail', '--since', '-p', '--previous'}
        if any(f not in allowed_for_logs for f in flags if f.startswith('-')) or any(
                f in ('-o', '--output', '-l', '--selector', '-A', '--all-namespaces') for f in flags):
            raise ValueError('That flag does not work with logs.')
    if verb == 'top' and any(f in ('-o', '--output') for f in flags):
        raise ValueError('top does not take -o.')
    return args + flags


def run(kubectl, context, text):
    """Run one checked command against one kubectl context. Returns a dict for the browser."""
    args = parse_command(text)
    argv = [kubectl, '--context', context, '--request-timeout=20s'] + args
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        log.warning('terminal timeout context=%s args=%s', context, args)
        raise RuntimeError('The command timed out.')
    except OSError:
        raise RuntimeError('kubectl could not run.')
    log.info('terminal context=%s args=%s exit=%s', context, args, p.returncode)
    out = p.stdout[:MAX_OUTPUT]
    err = p.stderr.strip().splitlines()
    return {
        'command': ' '.join(args),
        'exitCode': p.returncode,
        'output': out,
        'truncated': len(p.stdout) > MAX_OUTPUT,
        'error': err[0][:300] if p.returncode != 0 and err else None,
    }
