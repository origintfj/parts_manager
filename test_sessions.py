import base64
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import accounts
import app
import sessions


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.temp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with patch.dict(os.environ, {'ALLOW_EMPTY_PASSWORDS': 'true'}), app.connect() as c:
            c.execute(
                'INSERT INTO users(username,password_hash,role) VALUES (?,?,?)',
                ('reader', accounts.password_hash(''), 'viewer'),
            )
        self.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def req(self, path, data=None, cookie='', extra=None):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        h = {'Cookie': cookie, **(extra or {})}
        if data is not None:
            h.update({'Content-Type': 'application/json', 'X-Parts-Request': '1'})
        c.request(
            'POST' if data is not None else 'GET',
            path,
            body=json.dumps(data) if data is not None else None,
            headers=h,
        )
        r = c.getresponse()
        body = r.read()
        out = (r.status, dict(r.getheaders()), body)
        c.close()
        return out

    def login(self, name='admin', password='test-password-12345', old=''):
        status, h, b = self.req('/api/login', {'username': name, 'password': password}, old)
        self.assertEqual(status, 200)
        self.assertIn('HttpOnly', h['Set-Cookie'])
        self.assertIn('SameSite=Strict', h['Set-Cookie'])
        return h['Set-Cookie'].split(';')[0]

    def test_login_logout_switch_and_blank(self):
        self.assertEqual(self.req('/')[0], 303)
        s, h, b = self.req('/api/state')
        self.assertEqual(s, 401)
        self.assertNotIn('WWW-Authenticate', h)
        self.assertEqual(self.req('/login')[0], 200)
        self.assertEqual(self.req('/api/login', {'username': 'admin', 'password': 'bad'})[0], 401)
        cookie = self.login()
        self.assertEqual(self.req('/api/state', cookie=cookie)[0], 200)
        s, h, b = self.req('/api/logout', {}, cookie)
        self.assertEqual(s, 200)
        self.assertIn('Max-Age=0', h['Set-Cookie'])
        self.assertEqual(self.req('/api/state', cookie=cookie)[0], 401)
        reader = self.login('reader', '')
        self.assertEqual(
            json.loads(self.req('/api/state', cookie=reader)[2])['me']['username'], 'reader'
        )
        self.assertEqual(self.req('/api/action', {'action': 'stock'}, reader)[0], 403)
        new = self.login(old=reader)
        self.assertEqual(self.req('/api/state', cookie=reader)[0], 401)
        self.assertEqual(
            json.loads(self.req('/api/state', cookie=new)[2])['me']['username'], 'admin'
        )
        basic = 'Basic ' + base64.b64encode(b'admin:test-password-12345').decode()
        self.assertEqual(self.req('/api/state', extra={'Authorization': basic})[0], 401)

    def test_invalidation_expiry_and_request_protection(self):
        cookie = self.login()
        with app.connect() as c:
            c.execute(
                'UPDATE users SET password_hash=? WHERE username=?',
                (accounts.password_hash('new-password-12345'), 'admin'),
            )
        self.assertEqual(self.req('/api/state', cookie=cookie)[0], 401)
        cookie = self.login(password='new-password-12345')
        with app.connect() as c:
            c.execute('UPDATE sessions SET expires=?', (int(time.time()) - 1,))
        self.assertEqual(self.req('/api/state', cookie=cookie)[0], 401)
        cookie = self.login(password='new-password-12345')
        self.assertEqual(
            self.req('/api/logout', {}, cookie, {'Origin': 'https://another.example'})[0], 403
        )
        with app.connect() as c:
            c.execute("UPDATE users SET active=0 WHERE username='admin'")
        self.assertEqual(self.req('/api/state', cookie=cookie)[0], 401)
        with patch.dict(os.environ, {'SESSION_COOKIE_SECURE': 'true'}):
            self.assertIn('; Secure', sessions.cookie('token'))


if __name__ == '__main__':
    unittest.main()
