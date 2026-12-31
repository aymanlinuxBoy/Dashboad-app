"""Backend-only Keycloak access for the dedicated ClusterPulse realm."""
import base64
import hashlib
import hmac
import secrets
import ssl
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import httpx
import jwt

from api.environments.access import AccessCatalog, PREFIX

ROLES = ('read', 'write', 'admin')
CLIENT = 'clusterpulse'
ORIGIN = 'http://127.0.0.1:8094'
BASE = 'http://127.0.0.1:8096'


def https_origin(value):
    """Use an explicit HTTPS origin for production. Never derive OAuth URLs from request headers."""
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme == 'https' and parsed.hostname and parsed.port != 0 and
                 value == 'https://' + parsed.netloc and not parsed.username and '@' not in value
                 and not any(c.isspace() or ord(c) < 32 for c in value) and '\\' not in value)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError('SSO requires HTTPS origins without paths, credentials, queries or fragments.')
    return value


def sso_settings(env, bind_host, port):
    secret = env.get('KEYCLOAK_SECRET_FILE')
    origin = env.get('DASHBOARD_PUBLIC_ORIGIN')
    base = env.get('KEYCLOAK_PUBLIC_ORIGIN')
    backend = env.get('KEYCLOAK_BACKEND_ORIGIN')
    ca = env.get('KEYCLOAK_CA_FILE')
    if any((origin, base, backend, ca)):
        if not (secret and origin and base):
            raise ValueError('Configure the dashboard and Keycloak public origins and Keycloak secret file together.')
        return dict(secret_file=secret, origin=https_origin(origin), public=https_origin(base),
                    backend=https_origin(backend or base), ca_file=ca)
    if secret:
        if bind_host != '127.0.0.1' or port != 8094:
            raise ValueError('Local Keycloak requires 127.0.0.1:8094.')
        return dict(secret_file=secret)
    return None


class DirectoryError(Exception):
    def __init__(self, message='Keycloak is unavailable. Check the identity service.', status=503):
        self.message, self.status = message, status


class Keycloak:
    def __init__(self, secret_file, *, origin=ORIGIN, public=BASE, backend=None, ca_file=None):
        self.callback = origin + '/api/keycloak/callback'
        self.issuer = public + '/realms/' + CLIENT
        self.authorization = self.issuer + '/protocol/openid-connect/auth'
        server = backend or public
        self.oidc = server + '/realms/' + CLIENT + '/protocol/openid-connect'
        self.admin = server + '/admin/realms/' + CLIENT
        self.secret = Path(secret_file).read_text().strip()
        self.directory_secret = Path(secret_file).with_name('keycloak-directory').read_text().strip()
        if not self.secret or not self.directory_secret:
            raise ValueError('Empty Keycloak client secret.')
        self.catalog = AccessCatalog([], {})
        self.pending = {}
        verify = ssl.create_default_context(cafile=ca_file) if ca_file else True
        self.http = httpx.Client(timeout=8, trust_env=False, verify=verify)

    def begin(self):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        if len(self.pending) >= 256:
            raise DirectoryError('Too many pending sign-ins. Try again later.', 429)
        state, nonce, verifier, browser = (secrets.token_urlsafe(48) for _ in range(4))
        self.pending[state] = (now + 600, nonce, verifier, browser)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        query = urlencode(dict(client_id=CLIENT, response_type='code', scope='openid profile',
                               state=state, nonce=nonce, redirect_uri=self.callback, prompt='login',
                               code_challenge=challenge, code_challenge_method='S256'))
        return self.authorization + '?' + query, browser

    def request(self, method, url, **kwargs):
        try:
            response = self.http.request(method, url, **kwargs)
            if response.status_code == 409:
                raise DirectoryError('That username is already in use.', 409)
            if response.status_code == 400 and url == self.admin + '/users':
                raise DirectoryError('Keycloak rejected the username or temporary password.', 400)
            response.raise_for_status()
            return response.json() if response.content else None
        except (httpx.HTTPError, ValueError):
            raise DirectoryError() from None

    def token(self, **grant):
        return self.request('POST', self.oidc + '/token', data=dict(grant, client_id=CLIENT, client_secret=self.secret))

    def admin_headers(self):
        token = self.request('POST', self.oidc + '/token', data=dict(grant_type='client_credentials',
                             client_id='clusterpulse-directory', client_secret=self.directory_secret))
        return {'Authorization': 'Bearer ' + token['access_token']}

    def finish(self, state, cookie, code):
        attempt = self.pending.pop(state, None)
        if not attempt or attempt[0] < time.monotonic() or not cookie or not secrets.compare_digest(attempt[3], cookie):
            raise DirectoryError('Sign-in expired.', 403)
        credentials = self.token(grant_type='authorization_code', code=code, redirect_uri=self.callback,
                                 code_verifier=attempt[2])
        raw = credentials['id_token']
        kid = jwt.get_unverified_header(raw)['kid']
        keys = self.request('GET', self.oidc + '/certs')['keys']
        key = next((k for k in keys if k.get('kid') == kid and k.get('use') == 'sig' and k.get('kty') == 'RSA'), None)
        if not key:
            raise DirectoryError('Unrecognized Keycloak signing key.', 403)
        claims = jwt.decode(raw, jwt.PyJWK.from_dict(key).key, algorithms=['RS256'], audience=CLIENT,
                            issuer=self.issuer, options={'require': ['sub', 'exp', 'iat', 'nonce']})
        if not hmac.compare_digest(claims['nonce'], attempt[1]) or claims.get('azp', CLIENT) != CLIENT:
            raise DirectoryError('Invalid sign-in.', 403)
        subject = str(UUID(claims['sub']))
        member = self.member(subject, self.admin_headers())
        if not member['enabled']:
            raise DirectoryError('Account disabled.', 403)
        return member

    def groups(self, headers):
        groups = self.request('GET', self.admin + '/groups', headers=headers, params={'search': CLIENT + '-'})
        result = {role: g['id'] for role in ROLES for g in groups if g['path'] == '/' + CLIENT + '-' + role}
        if len(result) != len(ROLES):
            raise DirectoryError('The Keycloak realm is missing a dashboard role group.')
        return result

    def pages(self, url, headers, **params):
        offset = 0
        while True:
            items = self.request('GET', url, headers=headers, params={**params, 'first': offset, 'max': 100})
            yield from items
            if len(items) < 100:
                return
            offset += len(items)

    def scoped_groups(self, headers):
        return {g['name']: g['id'] for g in self.pages(self.admin + '/groups', headers, search=PREFIX)
                if g['name'].startswith(PREFIX) and g['path'] == '/' + g['name']}

    def account(self, user, paths):
        if user.get('serviceAccountClientId'):
            raise DirectoryError('Service accounts cannot sign in.', 403)
        roles = [role for role in ROLES if '/' + CLIENT + '-' + role in paths]
        row = dict(id=user['id'], username=user['username'], enabled=user['enabled'])
        if any(path.startswith('/' + PREFIX) for path in paths):
            # A scoped membership must never fall back to an installation-wide role.
            grants = {}
            for (key, role), group in self.catalog.groups.items():
                if '/' + group in paths:
                    if key in grants or roles:
                        raise DirectoryError('Conflicting access assignments.', 403)
                    grants[key] = role
            if not grants:
                raise DirectoryError('No assigned cluster in this installation.', 403)
            return dict(row, role='write' if 'write' in grants.values() else 'read', grants=grants)
        if len(roles) != 1:
            raise DirectoryError('This account needs exactly one dashboard role.', 403)
        return dict(row, role=roles[0])

    def member(self, subject, headers):
        url = self.admin + '/users/' + subject
        user = self.request('GET', url, headers=headers)
        return self.account(user, {g['path'] for g in self.pages(url + '/groups', headers)})

    def users(self):
        headers = self.admin_headers()
        groups = {CLIENT + '-' + role: gid for role, gid in self.groups(headers).items()}
        known = set(self.catalog.groups.values())
        groups.update({name: gid for name, gid in self.scoped_groups(headers).items() if name in known})
        members = {}
        for name, group in groups.items():
            for user in self.pages(self.admin + '/groups/' + group + '/members', headers):
                if not user.get('serviceAccountClientId'):
                    _, paths = members.setdefault(user['id'], (user, set()))
                    paths.add('/' + name)
        result = [self.account(user, paths) for user, paths in members.values()]
        return sorted(result, key=lambda row: row['username'])

    def create(self, username, role, password, *, grants=None):
        headers = self.admin_headers()
        if grants is None:
            self.groups(headers)
            paths = ['/' + CLIENT + '-' + role]
        else:
            names = [self.catalog.groups[pair] for pair in grants.items()]
            existing = self.scoped_groups(headers)
            for name in names:
                if name not in existing:
                    try:
                        self.request('POST', self.admin + '/groups', headers=headers, json={'name': name})
                    except DirectoryError as exc:
                        if exc.status != 409 or name not in self.scoped_groups(headers):
                            raise
            paths = ['/' + name for name in names]
        self.request('POST', self.admin + '/users', headers=headers, json={
            'username': username, 'enabled': True, 'groups': paths,
            'credentials': [{'type': 'password', 'value': password, 'temporary': True}],
        })

    def set_enabled(self, subject, enabled):
        headers = self.admin_headers()
        self.member(subject, headers)
        self.request('PUT', self.admin + '/users/' + subject, headers=headers, json={'enabled': enabled})
