import concurrent.futures
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import accounts
import app


class AccountsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.PASSWORD = 'test-password-12345'
        app.USER = 'admin'
        app.init()
        with app.connect() as c:
            self.admin = dict(c.execute('SELECT * FROM users').fetchone())

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, d, user=None):
        with app.connect() as c:
            return app.mutate(c, d, user or self.admin)

    def test_numbering_revision_and_audit(self):
        self.act({'action': 'prefix', 'code': 'RES', 'description': 'Resistors'})

        def create(_):
            return self.act({'action': 'part', 'prefix_id': 1})['id']

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(create, range(8)))
        self.act(
            {
                'action': 'stock',
                'part_id': ids[0],
                'location': 'A',
                'delta': 2,
                'reason': 'received',
            }
        )
        rev = self.act({'action': 'revision', 'id': ids[0]})['id']
        with app.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(DISTINCT ipn) FROM parts').fetchone()[0], 9)
            self.assertEqual(
                c.execute('SELECT revision FROM parts WHERE id=?', (rev,)).fetchone()[0], 1
            )
            self.assertEqual(
                c.execute('SELECT COUNT(*) FROM stock WHERE part_id=?', (rev,)).fetchone()[0], 0
            )
            self.assertEqual(
                c.execute('SELECT user_id FROM movements').fetchone()[0], self.admin['id']
            )
        with self.assertRaises(ValueError):
            self.act({'action': 'prefix', 'id': 1, 'code': 'CAP', 'description': 'renamed'})
        with self.assertRaises(ValueError):
            self.act({'action': 'remove_prefix', 'id': 1})
        self.act(
            {'action': 'prefix', 'id': 1, 'code': 'RES', 'description': 'Resistors', 'active': 0}
        )
        with self.assertRaises(ValueError):
            create(0)

    def test_theme_is_per_user_and_open_to_every_role(self):
        self.act({'action': 'user', 'username': 'guest', 'role': 'viewer', 'password': 'x' * 12})
        with app.connect() as c:
            guest = dict(c.execute("SELECT * FROM users WHERE username='guest'").fetchone())
        self.assertEqual(guest['theme'], 'system')
        self.act({'action': 'theme', 'theme': 'dark'}, guest)
        with self.assertRaises(ValueError):
            self.act({'action': 'theme', 'theme': 'purple'}, guest)
        with app.connect() as c:
            themes = dict(c.execute('SELECT username, theme FROM users'))
        self.assertEqual(themes, {'admin': 'system', 'guest': 'dark'})

    def test_schema_13_upgrade_adds_themes(self):
        with app.connect() as c:
            c.execute('DROP TABLE images')
            c.execute('ALTER TABLE users DROP COLUMN theme')
            c.execute('DROP TABLE categories')
            c.execute('PRAGMA user_version=13')
        app.init()
        with app.connect() as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 17)
            self.assertEqual(c.execute('SELECT theme FROM users').fetchone()[0], 'system')

    def test_password_and_roles_over_http(self):
        self.act(
            {
                'action': 'user',
                'username': 'reader',
                'password': 'reader-password-123',
                'role': 'viewer',
            }
        )
        self.act(
            {
                'action': 'user',
                'username': 'editor',
                'password': 'editor-password-123',
                'role': 'editor',
            }
        )
        with app.connect() as c:
            stored = c.execute(
                "SELECT password_hash FROM users WHERE username='reader'"
            ).fetchone()[0]
            self.assertNotIn('reader-password', stored)
            self.assertTrue(accounts.verify('reader-password-123', stored))
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()

        def req(name, password, path, data=None):
            with app.connect() as c:
                token = app.sessions.login(c, name, password)
            headers = {
                'Cookie': 'parts_session=' + (token or ''),
                'Content-Type': 'application/json',
                'X-Parts-Request': '1',
            }
            return urllib.request.urlopen(
                urllib.request.Request(
                    f'http://127.0.0.1:{server.server_port}' + path,
                    headers=headers,
                    data=json.dumps(data).encode() if data is not None else None,
                )
            )

        try:
            state = json.load(req('reader', 'reader-password-123', '/api/state'))
            self.assertEqual(state['users'], [])
            for name, pwd in [('reader', 'reader-password-123'), ('editor', 'editor-password-123')]:
                with self.assertRaises(urllib.error.HTTPError) as err:
                    req(
                        name,
                        pwd,
                        '/api/action',
                        {'action': 'prefix', 'code': 'CAP', 'description': 'Caps'},
                    )
                self.assertEqual(err.exception.code, 403)
            with self.assertRaises(ValueError):
                self.act(
                    {
                        'action': 'user',
                        'id': self.admin['id'],
                        'username': 'admin',
                        'role': 'viewer',
                    }
                )
            self.act(
                {'action': 'user', 'id': 2, 'username': 'reader', 'role': 'viewer', 'active': 0}
            )
            with self.assertRaises(urllib.error.HTTPError) as err:
                req('reader', 'reader-password-123', '/api/state')
            self.assertEqual(err.exception.code, 401)
        finally:
            server.shutdown()
            server.server_close()
            t.join()
