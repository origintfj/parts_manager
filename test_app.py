import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import app


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.temp.name)
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            c.execute("INSERT INTO part_prefixes(code,description) VALUES ('RES','Resistors')")
        with app.connect() as c:
            self.part = app.mutate(c, {'action': 'part', 'prefix_id': 1, 'minimum': 10})['id']

    def tearDown(self):
        self.temp.cleanup()

    def act(self, **d):
        with app.connect() as c:
            return app.mutate(c, d)

    def test_inventory_rollback_and_persistence(self):
        self.act(
            action='stock', part_id=self.part, location='Drawer A', delta=25, reason='Received'
        )
        self.act(
            action='stock', part_id=self.part, location='Drawer A', delta=-5, reason='Prototype'
        )
        with self.assertRaises(ValueError):
            self.act(
                action='stock', part_id=self.part, location='Drawer A', delta=-21, reason='Too many'
            )
        app.init()
        with app.connect() as c:
            self.assertEqual(c.execute('SELECT quantity FROM stock').fetchone()[0], 20)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM movements').fetchone()[0], 2)

    def test_bom_updates_and_foreign_keys(self):
        assembly = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        bom = self.act(action='assembly_bom', id=assembly)['id']
        self.act(action='line', bom_id=bom, part_id=self.part, quantity=2, refs='R1,R2')
        self.act(action='line', bom_id=bom, part_id=self.part, quantity=3, refs='R1-R3')
        with app.connect() as c:
            self.assertEqual(c.execute('SELECT quantity FROM lines').fetchone()[0], 3)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM lines').fetchone()[0], 1)
        with self.assertRaises(ValueError):
            self.act(action='line', bom_id=bom, part_id=999, quantity=1)

    def test_http_auth_csrf_upload_and_download(self):
        app.PASSWORD = 'test-password-12345'
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        root = 'http://127.0.0.1:' + str(server.server_port)
        with app.connect() as c:
            token = app.sessions.login(c, 'admin', app.PASSWORD)
        auth = {'Cookie': 'parts_session=' + token}

        def request(path, body=None, extra=None):
            return urllib.request.urlopen(
                urllib.request.Request(root + path, data=body, headers={**auth, **(extra or {})})
            )

        try:
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(root + '/api/state')
            self.assertEqual(e.exception.code, 401)
            with self.assertRaises(urllib.error.HTTPError) as e:
                request('/api/action', b'{}')
            self.assertEqual(e.exception.code, 403)
            request('/api/upload?part_id=1&name=test.pdf', b'%PDF-test', {'X-Parts-Request': '1'})
            self.assertEqual(request('/attachment/1').read(), b'%PDF-test')
            state = json.load(request('/api/state'))
            self.assertEqual(state['parts'][0]['ipn'], 'RES-000000-00')
            self.assertIn(b'Parts Manager', request('/').read())
            self.assertIn(b'RES-000000-00', request('/export.csv').read())
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
