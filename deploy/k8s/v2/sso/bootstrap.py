"""One-time provisioning of the dedicated realm. Send new secrets only through kubectl stdin."""
import argparse
import json
import secrets
import subprocess
from pathlib import Path

AUTH = 'clusterpulse-auth'
APP = 'runai-dashboard'
CALLBACK = 'https://clusterpulse.runai-cluster-integrant.duckdns.org/api/keycloak/callback'


def provision(context):
    def run(*args, body=None):
        result = subprocess.run(['kubectl', '--context', context, '--request-timeout=20s', *args],
                                input=body, text=True, capture_output=True)
        if result.returncode:
            # Invalid object errors can quote the object body, including credentials.
            raise SystemExit('Kubernetes operation failed: ' + ' '.join(args))
        return result.stdout.strip()

    def create(namespace, name, values, kind='Secret'):
        resource = dict(apiVersion='v1', kind=kind, metadata=dict(namespace=namespace, name=name))
        resource['stringData' if kind == 'Secret' else 'data'] = values
        run('create', '-f', '-', body=json.dumps(resource))
        print(f'Created {namespace}/{name}')

    def exists(namespace, kind, name):
        return bool(run('-n', namespace, 'get', kind, name, '--ignore-not-found', '-o', 'name'))

    run('-n', AUTH, 'wait', 'certificate/keycloak-server', '--for=condition=Ready', '--timeout=90s')
    ca = run('-n', AUTH, 'get', 'secret', 'keycloak-server', '-o', 'go-template={{index .data "ca.crt"|base64decode}}')
    if not ca.startswith('-----BEGIN CERTIFICATE-----'):
        raise SystemExit('Missing Keycloak service CA.')
    if not exists(APP, 'configmap', 'dashboard-v2-identity-ca'):
        create(APP, 'dashboard-v2-identity-ca', {'ca.crt': ca + '\n'}, 'ConfigMap')
    if not exists(AUTH, 'secret', 'identity-db'):
        create(AUTH, 'identity-db', {k: secrets.token_urlsafe(48) for k in ('owner', 'keycloak')})
    primary = exists(AUTH, 'secret', 'keycloak-clients')
    replica = exists(APP, 'secret', 'dashboard-v2-sso')
    if not primary and not replica:
        clients = {k: secrets.token_urlsafe(48) for k in ('keycloak-client', 'keycloak-directory')}
        create(AUTH, 'keycloak-clients', clients)
        create(APP, 'dashboard-v2-sso', clients)
    elif primary != replica:
        raise SystemExit('Restore the missing client Secret from its existing counterpart before continuing.')
    if not exists(AUTH, 'configmap', 'clusterpulse-realm'):
        template = Path(__file__).resolve().parents[4] / 'v2/backend/local-keycloak/clusterpulse-realm.json'
        realm = json.loads(template.read_text())
        login = next(c for c in realm['clients'] if c['clientId'] == 'clusterpulse')
        login['redirectUris'] = [CALLBACK]
        realm['sslRequired'] = 'all'
        create(AUTH, 'clusterpulse-realm', {'clusterpulse-realm.json': json.dumps(realm)}, 'ConfigMap')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--context', required=True)
    provision(parser.parse_args().context)
