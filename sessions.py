"""Opaque server-side sessions; only token hashes are stored in SQLite."""

import hashlib
import os
import secrets
import time
from http.cookies import CookieError, SimpleCookie

import accounts

COOKIE = 'parts_session'
LIFETIME = 12 * 60 * 60


def init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
        credential_hash TEXT NOT NULL, expires INTEGER NOT NULL)""")
    c.execute('DELETE FROM sessions WHERE expires<=?', (int(time.time()),))


def fingerprint(user):
    return hashlib.sha256(user['password_hash'].encode()).hexdigest()


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def token_from(header):
    try:
        cookies = SimpleCookie()
        cookies.load(header or '')
        value = cookies.get(COOKIE)
        return value.value if value else ''
    except CookieError:
        return ''


def cookie(token, clear=False):
    value = (
        f'{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={0 if clear else LIFETIME}'
    )
    if os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true':
        value += '; Secure'
    return value


def revoke(c, header):
    c.execute('DELETE FROM sessions WHERE token_hash=?', (digest(token_from(header)),))


def login(c, username, password, old_cookie=''):
    if (
        not isinstance(username, str)
        or not isinstance(password, str)
        or len(username) > 64
        or len(password) > 1024
    ):
        return None
    user = c.execute('SELECT * FROM users WHERE username=? AND active=1', (username,)).fetchone()
    if not user or not accounts.verify(password, user['password_hash']):
        return None
    revoke(c, old_cookie)
    token = secrets.token_urlsafe(32)
    c.execute('DELETE FROM sessions WHERE expires<=?', (int(time.time()),))
    c.execute(
        'INSERT INTO sessions VALUES (?,?,?,?)',
        (digest(token), user['id'], fingerprint(user), int(time.time()) + LIFETIME),
    )
    return token


def authenticate(c, header):
    token = token_from(header)
    if not token or len(token) > 128:
        return None
    row = c.execute(
        """SELECT u.*,s.credential_hash FROM sessions s JOIN users u ON u.id=s.user_id
        WHERE s.token_hash=? AND s.expires>? AND u.active=1""",
        (digest(token), int(time.time())),
    ).fetchone()
    if not row or row['credential_hash'] != fingerprint(row):
        return None
    return dict(row)
