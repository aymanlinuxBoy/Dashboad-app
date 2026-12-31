"""Dashboard sign-in with a bootstrap administrator and optional Keycloak identities.

The password is set at startup (see api/__main__.py), so nothing is stored on disk. Sessions are
random tokens kept in an HttpOnly, SameSite=Strict cookie. A restart signs everyone out.
"""
import hashlib
import hmac
import secrets
import time

COOKIE = 'dashboard_session'
ITERATIONS = 600_000
MIN_PASSWORD = 12
IDLE_SECONDS = 60 * 60         # sign out after an hour without requests
MAX_SECONDS = 12 * 60 * 60     # and after 12 hours in total
MAX_FAILURES = 5               # failed sign-ins inside FAILURE_WINDOW ...
FAILURE_WINDOW = 5 * 60
LOCK_SECONDS = 60              # ... block sign-in for this long


class Locked(Exception):
    """Too many failed sign-ins. The caller should answer 429."""


class Auth:
    def __init__(self, username, password, clock=time.monotonic, *, keycloak=None, public_origin=None):
        if not username or len(username) > 64:
            raise ValueError('The dashboard user name must be 1 to 64 characters.')
        if len(password) < MIN_PASSWORD:
            raise ValueError('The dashboard password must be at least %d characters.' % MIN_PASSWORD)
        self.username = username
        self.keycloak = keycloak
        self.public_origin = public_origin
        self.secure = bool(public_origin)
        self.cookie = '__Host-' + COOKIE if self.secure else COOKIE
        self._clock = clock
        self._salt = secrets.token_bytes(16)
        self._digest = self._hash(password)
        self._sessions = {}
        self._failures = []   # times of recent failed sign-ins
        self._locked_until = 0.0

    def _hash(self, password):
        return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), self._salt, ITERATIONS)

    def login(self, username, password):
        """Return a new session token, or None for wrong credentials. Raises Locked when blocked."""
        now = self._clock()
        if now < self._locked_until:
            raise Locked()
        self._failures = [t for t in self._failures if now - t < FAILURE_WINDOW]
        # Check both fields every time, so the response time does not show which one was wrong.
        name_ok = hmac.compare_digest(username.encode('utf-8'), self.username.encode('utf-8'))
        password_ok = hmac.compare_digest(self._hash(password), self._digest)
        if not (name_ok and password_ok):
            self._failures.append(now)
            if len(self._failures) >= MAX_FAILURES:
                self._locked_until = now + LOCK_SECONDS
                self._failures = []
            return None
        return self.issue(self.username, 'admin')

    def issue(self, username, role, subject=None, *, grants=None):
        now = self._clock()
        token = secrets.token_urlsafe(32)
        self._sessions[token] = {'created': now, 'seen': now, 'user': username, 'terminals': set(),
                                 'role': role, 'subject': subject, 'grants': grants}
        return token

    def valid(self, token):
        return self.identity(token) is not None

    def identity(self, token):
        session = self._sessions.get(token) if token else None
        if session is None:
            return None
        now = self._clock()
        if now - session['created'] > MAX_SECONDS or now - session['seen'] > IDLE_SECONDS:
            self.logout(token)
            return None
        session['seen'] = now
        return session

    def revoke(self, subject):
        for token, session in list(self._sessions.items()):
            if subject and session['subject'] == subject:
                self.logout(token)

    def logout(self, token):
        if token:
            session = self._sessions.pop(token, None)
            if session:
                for task in session['terminals']:
                    task.get_loop().call_soon_threadsafe(task.cancel)


def permitted(role, method, path):
    """Dashboard authorization. New mutation endpoints default to admin only."""
    if role == 'admin':
        return True
    if role not in ('read', 'write') or path.startswith(('/api/admin', '/api/terminal')):
        return False
    if method in ('GET', 'HEAD') or (method == 'POST' and path in ('/api/query', '/api/logout')):
        return True
    return role == 'write' and (
        (method == 'POST' and path in ('/api/alert-rules', '/api/node-alerts', '/api/node-alerts/parse'))
        or (method == 'DELETE' and path.startswith('/api/alert-rules/')))
