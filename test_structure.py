import tempfile
import unittest
from pathlib import Path

import app
import structure


class StructureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.admin = dict(c.execute('SELECT * FROM users').fetchone())
        self.act(action='prefix', code='ANY', description='Any kind')

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, **d):
        with app.connect() as c:
            return app.mutate(c, d, self.admin)

    def test_nested_totals_where_used_and_supplier(self):
        leaf = self.act(action='part', prefix_id=1, supplier='JLCPCB', sku='C123')['id']
        sub = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        top = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        sb = self.act(action='assembly_bom', id=sub)['id']
        tb = self.act(action='assembly_bom', id=top)['id']
        self.act(action='line', bom_id=sb, part_id=leaf, quantity=3)
        self.act(action='line', bom_id=tb, part_id=sub, quantity=2)
        self.act(action='line', bom_id=tb, part_id=leaf, quantity=1)
        with app.connect() as c:
            d = structure.explode(c, top, 4)
            self.assertEqual(d['flat'][0]['required'], '28')
            uses = structure.where_used(c, leaf)['uses']
            self.assertEqual(len(uses), 3)
            self.assertTrue(
                any(
                    x['assembly_id'] == top and x['depth'] == 2 and x['quantity'] == '6'
                    for x in uses
                )
            )
            self.assertEqual(
                c.execute('SELECT sku FROM offers WHERE part_id=?', (leaf,)).fetchone()[0], 'C123'
            )
        self.act(action='part', id=sub, description='Draft with BOM')
        self.act(action='assembly_bom', id=leaf)
        new = self.act(action='revision', id=sub)['id']
        with app.connect() as c:
            self.assertIsNotNone(
                c.execute('SELECT id FROM boms WHERE assembly_id=?', (new,)).fetchone()
            )

    def test_branding_persistence_and_permissions(self):
        self.act(action='settings', company_name='Example Engineering')
        app.init()
        with app.connect() as c:
            self.assertEqual(structure.settings(c)['company_name'], 'Example Engineering')
            with self.assertRaises(PermissionError):
                structure.configure(c, {'company_name': 'Bad'}, {'role': 'editor'})
        self.assertEqual(structure.logo_mime(b'\x89PNG\r\n\x1a\n'), 'image/png')
        with self.assertRaises(ValueError):
            structure.logo_mime(b'<svg/>')
        with self.assertRaises(ValueError):
            structure.logo_mime(b'X' * (2 * 1024 * 1024 + 1))

    def test_logo_http_permissions_and_roundtrip(self):
        import base64
        import threading
        import urllib.error
        import urllib.request

        self.act(action='user', username='editor', password='editor-password-123', role='editor')
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        png = base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWZkAAAAASUVORK5CYII='
        )

        def request(user, password, path, body=None):
            with app.connect() as c:
                auth = app.sessions.login(c, user, password)
            return urllib.request.urlopen(
                urllib.request.Request(
                    'http://127.0.0.1:' + str(server.server_port) + path,
                    data=body,
                    headers={'Cookie': 'parts_session=' + auth, 'X-Parts-Request': '1'},
                )
            )

        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                request('editor', 'editor-password-123', '/api/logo', png)
            self.assertEqual(error.exception.code, 403)
            request('admin', app.PASSWORD, '/api/logo', png).close()
            with request('admin', app.PASSWORD, '/branding/logo') as r:
                self.assertEqual(r.headers['Content-Type'], 'image/png')
                self.assertEqual(r.read(), png)
            with app.connect() as c:
                config = structure.settings(c)
                self.assertTrue((app.DATA / 'branding' / config['logo_file']).is_file())
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_all_revisions_and_empty_assembly(self):
        leaf = self.act(action='part', prefix_id=1)['id']
        new = self.act(action='revision', id=leaf)['id']
        assembly = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        with app.connect() as c:
            self.assertEqual(structure.explode(c, assembly, 1)['flat'][0]['required'], '1')
        b = self.act(action='assembly_bom', id=assembly)['id']
        self.act(action='line', bom_id=b, part_id=new, quantity=1)
        with app.connect() as c:
            self.assertEqual(len(structure.where_used(c, leaf)['uses']), 0)
            self.assertEqual(len(structure.where_used(c, leaf, True)['uses']), 1)


if __name__ == '__main__':
    unittest.main()
