"""A kubectl terminal fixed to one cluster and one namespace.

The browser connects a WebSocket and sends one command line at a time. Each line is checked against
an allow-list, then run as `kubectl --context <cluster> -n <namespace> ...` in a pseudo-terminal, so
`exec` is interactive and `logs -f` streams. The namespace and context are added by the server;
flags that would change them (-n, -A, --context, --kubeconfig, ...) are refused.

This is a second check, not the boundary. Kubernetes RBAC for the service account or kubeconfig
decides what is really possible, and `exec` runs arbitrary commands inside the container.

Messages (JSON, text frames):
  client -> server  {"type": "run", "command": "get pods"}   {"type": "input", "data": "..."}
                    {"type": "interrupt"}                    {"type": "resize", "cols": n, "rows": n}
  server -> client  {"type": "output", "data": "..."}        {"type": "done", "exitCode": n}
                    {"type": "error", "message": "..."}
"""
import asyncio
import codecs
import fcntl
import json
import logging
import os
import pty
import re
import shlex
import signal
import struct
import subprocess
import termios

from api.terminal import K8S_NAME, OUTPUTS, RESOURCES, SELECTOR, SINCE

log = logging.getLogger('dashboard.kubectl_session')

MAX_SESSIONS = 3
IDLE_SECONDS = 15 * 60
MAX_SECONDS = 60 * 60
MAX_COMMAND = 600
MAX_TAIL_ITEMS = 50      # words after "--" in exec
MAX_TAIL_WORD = 500
_active = 0

VERBS = {'get', 'describe', 'logs', 'events', 'top', 'exec'}
NODES = {'node', 'nodes', 'no'}
# Namespaced resources, plus nodes (read-only, cluster-wide). Secrets and configmaps are not listed.
NAMESPACED = RESOURCES - {'namespace', 'namespaces', 'ns'} - NODES
SORT_BY = re.compile(r'[.A-Za-z0-9_\[\]-]{1,100}')
DIGITS = re.compile(r'[0-9]{1,4}')

VALUE_FLAGS = {
    '-o': OUTPUTS, '--output': OUTPUTS,
    '-l': SELECTOR, '--selector': SELECTOR, '--field-selector': SELECTOR,
    '-c': K8S_NAME, '--container': K8S_NAME,
    '--tail': DIGITS, '--since': SINCE, '--sort-by': SORT_BY,
}
BOOL_FLAGS = {'-w', '--watch', '-f', '--follow', '-p', '--previous', '--timestamps',
              '--all-containers', '--show-labels', '--no-headers'}
FLAGS_BY_VERB = {
    'get': {'-o', '--output', '-l', '--selector', '--field-selector', '--sort-by', '-w', '--watch',
            '--show-labels', '--no-headers'},
    'describe': {'-l', '--selector'},
    'logs': {'-c', '--container', '--tail', '--since', '-f', '--follow', '-p', '--previous',
             '--timestamps', '--all-containers', '-l', '--selector'},
    'events': {'-w', '--watch'},
    'top': {'-l', '--selector'},
    'exec': {'-c', '--container'},
}
EXEC_IGNORED = {'-i', '-t', '-it', '-ti', '--stdin', '--tty'}  # exec always gets -it


def _check(value, pattern):
    if isinstance(pattern, set):
        return value in pattern
    return pattern.fullmatch(value) is not None


def _name(token, what):
    name = token.lower().split('/', 1)[-1] if '/' in token else token.lower()
    if not K8S_NAME.fullmatch(name):
        raise ValueError('%s is not a valid name.' % what)
    return name


def build_argv(kubectl, context, namespace, text):
    """Return (argv, interactive, label) for one command line, or raise ValueError with a reason.
    `namespace` and `context` come from the server, never from the typed text."""
    text = (text or '').strip()
    if not text:
        raise ValueError('Type a command, for example: get pods')
    if len(text) > MAX_COMMAND:
        raise ValueError('Command is too long.')
    try:
        tokens = shlex.split(text)
    except ValueError:
        raise ValueError('Command has unbalanced quotes.')
    if tokens and tokens[0] == 'kubectl':
        tokens = tokens[1:]
    if not tokens:
        raise ValueError('Type a command, for example: get pods')
    verb, rest = tokens[0], tokens[1:]
    if verb not in VERBS:
        raise ValueError('Allowed commands: get, describe, logs, events, top and exec.')

    tail = None
    if '--' in rest:
        if verb != 'exec':
            raise ValueError('-- is only used with exec.')
        cut = rest.index('--')
        rest, tail = rest[:cut], rest[cut + 1:]

    allowed = FLAGS_BY_VERB[verb]
    flags, positional = [], []
    i = 0
    while i < len(rest):
        token = rest[i]
        if token.startswith('-') and token != '-':
            if verb == 'exec' and token in EXEC_IGNORED:
                i += 1
                continue
            name, _, value = token.partition('=')
            if name in BOOL_FLAGS and name in allowed and not value:
                flags.append(name)
            elif name in VALUE_FLAGS and name in allowed:
                if not value:
                    i += 1
                    if i >= len(rest):
                        raise ValueError('Flag %s needs a value.' % name)
                    value = rest[i]
                if not _check(value, VALUE_FLAGS[name]):
                    raise ValueError('Value for %s is not valid.' % name)
                flags.extend([name, value])
            else:
                raise ValueError('Flag %s is not allowed with %s here.' % (name, verb))
        else:
            positional.append(token)
        i += 1
    if len(positional) > 2:
        raise ValueError('Too many arguments.')

    args = [verb]
    if verb == 'events':
        if positional:
            raise ValueError('events takes no resource name.')
    elif verb == 'top':
        if len(positional) != 1 or positional[0].lower() not in {'pods', 'pod', 'po'} | NODES:
            raise ValueError('top takes pods or nodes.')
        args.append(positional[0].lower())
    elif verb in ('get', 'describe'):
        if not positional:
            raise ValueError('Name a resource, for example: get pods')
        base, _, name = positional[0].lower().partition('/')
        if base not in NAMESPACED | NODES:
            raise ValueError('That resource is not available here. Secrets and configmaps are never shown.')
        if len(positional) == 2:
            if name:
                raise ValueError('Give the name once: resource/name or resource name.')
            name = positional[1].lower()
        if name and not K8S_NAME.fullmatch(name):
            raise ValueError('Resource name is not valid.')
        args.append(base + '/' + name if name else base)
    elif verb == 'logs':
        has_selector = any(f in ('-l', '--selector') for f in flags)
        if len(positional) == 1 and not has_selector:
            args.append(_name(positional[0], 'Pod name'))
        elif not (len(positional) == 0 and has_selector):
            raise ValueError('logs needs one pod name, or -l with a label selector.')
    else:  # exec
        if len(positional) != 1:
            raise ValueError('exec needs one pod name, for example: exec my-pod -- sh')
        args.append(_name(positional[0], 'Pod name'))
        tail = tail if tail else ['sh']
        if len(tail) > MAX_TAIL_ITEMS or any(len(w) > MAX_TAIL_WORD or '\0' in w for w in tail):
            raise ValueError('The command after -- is too long.')

    streaming = verb == 'exec' or any(f in ('-w', '--watch', '-f', '--follow') for f in flags)
    argv = [kubectl, '--context', context, '-n', namespace]
    if not streaming:
        argv.append('--request-timeout=20s')
    argv += args + flags
    shown = argv[len(argv) - len(args) - len(flags):]  # what is logged: no remote command text
    if verb == 'exec':
        argv += ['-it', '--'] + tail
    return argv, verb == 'exec', ' '.join(shown)


def _set_size(fd, rows, cols):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))


async def serve(websocket, kubectl, context, namespace, label, build=build_argv):
    """Attach one WebSocket to a sequence of kubectl commands."""
    global _active
    if _active >= MAX_SESSIONS:
        await websocket.close(code=1013, reason='Too many terminal sessions are open.')
        return
    _active += 1
    await websocket.accept()
    log.info('kubectl session start %s', label)

    loop = asyncio.get_running_loop()
    out = asyncio.Queue()
    running = {}                      # proc, master, tty while a command runs
    size = {'rows': 24, 'cols': 80}

    def say(**message):
        out.put_nowait(message)

    async def sender():
        while True:
            message = await out.get()
            if message is None:
                return
            await websocket.send_text(json.dumps(message))

    async def finish(proc, master):
        try:
            code = await asyncio.wait_for(loop.run_in_executor(None, proc.wait), timeout=10)
        except asyncio.TimeoutError:
            proc.kill()
            code = await loop.run_in_executor(None, proc.wait)
        try:
            os.close(master)
        except OSError:
            pass
        if running.get('proc') is proc:
            running.clear()
        say(type='done', exitCode=code)

    def start(argv, tty):
        master, slave = pty.openpty()
        _set_size(master, size['rows'], size['cols'])
        try:
            proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave,
                                    start_new_session=True, close_fds=True)
        except OSError:
            os.close(master)
            os.close(slave)
            return False
        os.close(slave)
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        running.update(proc=proc, master=master, tty=tty)

        def on_readable():
            try:
                data = os.read(master, 4096)
            except OSError:  # the process exited and the pseudo-terminal closed
                data = b''
            if data:
                text = decoder.decode(data)
                if text:
                    say(type='output', data=text)
            else:
                loop.remove_reader(master)
                loop.create_task(finish(proc, master))

        loop.add_reader(master, on_readable)
        return True

    def interrupt():
        proc = running.get('proc')
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGINT)
            except OSError:
                pass

    async def receive():
        while True:
            message = await asyncio.wait_for(websocket.receive_text(), timeout=IDLE_SECONDS)
            try:
                payload = json.loads(message)
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            kind = payload.get('type')
            if kind == 'run' and isinstance(payload.get('command'), str):
                if running:
                    say(type='error', message='A command is already running. Press Ctrl+C to stop it.')
                    continue
                try:
                    argv, tty, shown = build(kubectl, context, namespace, payload['command'])
                except ValueError as e:
                    say(type='error', message=str(e))
                    say(type='done', exitCode=2)
                    continue
                log.info('kubectl session run %s: %s', label, shown)
                if not start(argv, tty):
                    say(type='error', message='kubectl could not start.')
                    say(type='done', exitCode=127)
            elif kind == 'input' and running and isinstance(payload.get('data'), str):
                data = payload['data']
                if '\x03' in data and not running['tty']:
                    interrupt()   # a plain command has no terminal to read Ctrl+C
                else:
                    os.write(running['master'], data.encode('utf-8')[:4096])
            elif kind == 'interrupt':
                interrupt()
            elif kind == 'resize':
                size['cols'] = min(max(int(payload.get('cols', 80)), 10), 500)
                size['rows'] = min(max(int(payload.get('rows', 24)), 5), 200)
                if running:
                    _set_size(running['master'], size['rows'], size['cols'])

    tasks = [asyncio.create_task(sender()), asyncio.create_task(receive())]
    reason = 'closed'
    try:
        done, _ = await asyncio.wait(tasks, timeout=MAX_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        if not done:
            reason = 'time limit reached'
        elif tasks[1] in done and tasks[1].exception() is not None:
            reason = 'client disconnected or idle timeout'
    finally:
        for task in tasks:
            task.cancel()
        proc = running.get('proc')
        if proc is not None:
            loop.remove_reader(running['master'])
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            try:
                os.close(running['master'])
            except OSError:
                pass
        _active -= 1
        log.info('kubectl session end %s reason=%s', label, reason)
        try:
            await websocket.close()
        except Exception:
            pass
