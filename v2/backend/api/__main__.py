"""Start the React dashboard API with python -m api."""
import argparse
import getpass
import os
import sys

import uvicorn

from api.app import create_app
from api.auth import Auth, MIN_PASSWORD
from api.environments.configuration import ConfigurationError, load_profile
from api.environments.settings import resolve_settings
from api.state import build_state
from dashboard_core.config import DEFAULT_KUBECTL


def _env_list(name):
    raw = os.environ.get(name)
    return [v.strip() for v in raw.split(',') if v.strip()] if raw else None


def main():
    parser = argparse.ArgumentParser(description='Run:ai dashboard API (FastAPI)')
    parser.add_argument('--environment-config', default=os.environ.get('ENVIRONMENT_CONFIG_PATH'),
                        help='optional installation YAML (env ENVIRONMENT_CONFIG_PATH)')
    parser.add_argument('--check-config', action='store_true',
                        help='validate startup settings offline and exit before sign-in or cluster access')
    parser.add_argument('--port', type=int, default=os.environ.get('PORT', '8088'))
    parser.add_argument('--bind-host', default=os.environ.get('BIND_HOST', '127.0.0.1'))
    parser.add_argument('--allowed-host', action='append', dest='allowed_hosts',
                        default=_env_list('ALLOWED_HOSTS'),
                        help='extra "host:port" values accepted in the Host header (env ALLOWED_HOSTS, comma-separated)')
    parser.add_argument('--project', action='append', dest='projects', default=_env_list('RUNAI_PROJECTS'),
                        help='Run:ai project to show (repeatable; env RUNAI_PROJECTS). Default: all projects')
    parser.add_argument('--runai-base-url', default=os.environ.get('RUNAI_BASE_URL'))
    parser.add_argument('--no-runai', action='store_true',
                        help='skip Run:ai credentials and queries, keeping dashboard sign-in and Kubernetes access')
    parser.add_argument('--kube-context', default=os.environ.get('KUBE_CONTEXT'))
    parser.add_argument('--kubectl', default=os.environ.get('KUBECTL', DEFAULT_KUBECTL))
    parser.add_argument('--loki-context', default=os.environ.get('LOKI_CONTEXT'))
    parser.add_argument('--loki-cluster', default=os.environ.get('LOKI_CLUSTER'))
    parser.add_argument('--control-context', default=os.environ.get('CONTROL_CONTEXT'))
    parser.add_argument('--control-loki-cluster', default=os.environ.get('CONTROL_LOKI_CLUSTER'))
    parser.add_argument('--workload-config', default=os.environ.get('WORKLOAD_CONFIG_PATH'))
    parser.add_argument('--log-ttl', type=float, default=os.environ.get('LOG_CACHE_SECONDS', '20'),
                        help='seconds a /api/logs response is reused (env LOG_CACHE_SECONDS; 0 disables)')
    parser.add_argument('--no-collector', action='store_true',
                        help='turn off the background collector (pages then fetch on demand, as before)')
    parser.add_argument('--collector-idle', type=float, default=os.environ.get('COLLECTOR_IDLE_SECONDS', '900'),
                        help='collect only if a page request arrived within this many seconds (env COLLECTOR_IDLE_SECONDS)')
    parser.add_argument('--log-prewarm', type=float, default=os.environ.get('LOG_PREWARM_SECONDS', '0'),
                        help='refresh the default logs every N seconds; 0 (default) turns this off. '
                             'Must not exceed LOG_CACHE_SECONDS. Adds Loki load while the dashboard is in use.')
    parser.add_argument('--datasources-file', default=os.environ.get(
        'DATASOURCES_FILE', os.path.join(os.path.dirname(__file__), '..', 'data', 'datasources.json')),
        help='where data sources added in the UI are saved (env DATASOURCES_FILE)')
    args = parser.parse_args()

    try:
        profile = load_profile(args.environment_config) if args.environment_config is not None else None
        resolve_settings(args, profile)
    except ConfigurationError as exc:
        parser.error(str(exc))
    from api.keycloak import Keycloak, sso_settings
    try:
        sso = sso_settings(os.environ, args.bind_host, args.port)
    except ValueError as exc:
        parser.error(str(exc))
    if args.check_config:
        print('Configuration valid (offline).')
        return

    client = secret = None
    if args.runai_enabled:
        client = os.environ.get('RUNAI_CLIENT_ID') or input('Run:ai client ID: ').strip()
        if not client:
            raise SystemExit('A client ID is required.')
        secret = os.environ.get('RUNAI_CLIENT_SECRET') or getpass.getpass('Run:ai client secret (hidden): ')
        if not secret:
            raise SystemExit('A client secret is required.')

    # Sign-in is always on. The password lives only in this process; a restart signs everyone out.
    dashboard_user = os.environ.get('DASHBOARD_USER', 'admin')
    if not os.environ.get('DASHBOARD_PASSWORD') and not sys.stdin.isatty():
        # In a container there is no terminal to ask on, so say what to set instead of failing in getpass.
        raise SystemExit('DASHBOARD_PASSWORD is not set and there is no terminal to ask on. '
                         'Set DASHBOARD_PASSWORD (at least %d characters), and optionally DASHBOARD_USER.' % MIN_PASSWORD)
    dashboard_password = os.environ.get('DASHBOARD_PASSWORD') or getpass.getpass(
        'Dashboard sign-in password for user "%s" (hidden, at least %d characters): ' % (dashboard_user, MIN_PASSWORD))
    try:
        keycloak = Keycloak(**sso) if sso else None
        auth = Auth(dashboard_user, dashboard_password, keycloak=keycloak,
                    public_origin=sso.get('origin') if sso else None)
    except (ValueError, OSError) as e:
        raise SystemExit(str(e))

    allowed = {'127.0.0.1:%d' % args.port, 'localhost:%d' % args.port, *(args.allowed_hosts or [])}
    if auth.public_origin:
        from urllib.parse import urlsplit
        allowed.add(urlsplit(auth.public_origin).netloc)
    state = build_state(
        gpu_enabled=args.gpu_enabled, availability_enabled=args.availability_enabled,
        profile=profile,
        client=client, secret=secret, runai_base_url=args.runai_base_url,
        projects=set(args.projects) if args.projects else None,
        kube_context=args.kube_context, kubectl=args.kubectl,
        loki_context=args.loki_context, loki_cluster=args.loki_cluster,
        control_context=args.control_context, control_loki_cluster=args.control_loki_cluster,
        workload_config=args.workload_config, allowed_hosts=allowed, log_ttl=args.log_ttl,
        collector_enabled=not args.no_collector, collector_idle=args.collector_idle,
        log_prewarm=args.log_prewarm, datasource_path=args.datasources_file, auth=auth,
    )
    print('Open http://%s:%d — stop with Ctrl+C' % (args.bind_host, args.port))
    # One worker: the caches live in this process, so more workers would each keep their own copy.
    # OAuth callback URLs include short-lived authorization codes.
    uvicorn.run(create_app(state), host=args.bind_host, port=args.port, workers=1, access_log=keycloak is None)


if __name__ == '__main__':
    main()
