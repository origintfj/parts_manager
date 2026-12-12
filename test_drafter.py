import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

import app
import sessions


class DrafterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.admin = dict(c.execute('SELECT * FROM users').fetchone())
        self.act(self.admin, action='prefix', code='RES', description='Resistors')
        for name in ('drafter1', 'drafter2'):
            self.act(
                self.admin,
                action='user',
                username=name,
                role='drafter',
                password='a-long-password-1',
            )
        with app.connect() as c:
            users = {r['username']: dict(r) for r in c.execute('SELECT * FROM users')}
        self.d1, self.d2 = users['drafter1'], users['drafter2']
        self.own = self.act(self.d1, action='part', prefix_id=1, description='Mine')['id']
        self.other = self.act(self.admin, action='part', prefix_id=1, description='Admin')['id']

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, user, **d):
        with app.connect() as c:
            return app.mutate(c, d, user)

    def part(self, part_id):
        with app.connect() as c:
            return dict(c.execute('SELECT * FROM parts WHERE id=?', (part_id,)).fetchone())

    def test_created_parts_record_creator(self):
        self.assertEqual(self.part(self.own)['created_by'], self.d1['id'])
        self.assertEqual(self.part(self.other)['created_by'], self.admin['id'])
        self.assertEqual(self.part(self.own)['lifecycle'], 'draft')

    def test_drafter_can_work_on_own_part(self):
        d1 = self.d1
        self.act(d1, action='part', id=self.own, description='Mine, edited')
        self.act(d1, action='offer', part_id=self.own, supplier='JLC', currency='GBP')
        with app.connect() as c:
            offer = c.execute('SELECT id FROM offers WHERE part_id=?', (self.own,)).fetchone()[0]
        self.act(d1, action='remove_offer', id=offer)
        self.act(
            d1, action='cad_save', part_id=self.own, label='Main', symbol='Device:R', reference='R'
        )
        bom = self.act(d1, action='assembly_bom', id=self.own)['id']
        # BOM lines may reference anyone's parts; only the BOM owner matters.
        self.act(d1, action='line', bom_id=bom, part_id=self.other, quantity=2)
        with app.connect() as c:
            line = c.execute('SELECT id FROM lines WHERE bom_id=?', (bom,)).fetchone()[0]
        self.act(d1, action='remove_line', id=line)
        copy = self.act(d1, action='duplicate', source_id=self.own, prefix_id=1)['id']
        self.assertEqual(self.part(copy)['created_by'], d1['id'])

    def test_drafter_cannot_change_other_parts(self):
        bom = self.act(self.admin, action='assembly_bom', id=self.other)['id']
        self.act(self.admin, action='line', bom_id=bom, part_id=self.own, quantity=1)
        with app.connect() as c:
            line = c.execute('SELECT id FROM lines WHERE bom_id=?', (bom,)).fetchone()[0]
        attempts = [
            dict(action='part', id=self.other, description='x'),
            dict(action='stock', part_id=self.other, location='Bin', delta=1, reason='x'),
            dict(action='offer', part_id=self.other, supplier='JLC', currency='GBP'),
            dict(
                action='cad_save', part_id=self.other, label='M', symbol='Device:R', reference='R'
            ),
            dict(action='assembly_bom', id=self.other),
            dict(action='line', bom_id=bom, part_id=self.own, quantity=3),
            dict(action='remove_line', id=line),
            dict(action='delete_part', id=self.other),
        ]
        for d in attempts:
            with self.subTest(action=d['action']), self.assertRaises(PermissionError):
                self.act(self.d1, **d)
        # Another drafter's part is off limits too.
        with self.assertRaises(PermissionError):
            self.act(self.d2, action='part', id=self.own, description='x')

    def test_drafter_never_adjusts_stock(self):
        for part in (self.own, self.other):
            with self.subTest(part=part), self.assertRaises(PermissionError):
                self.act(self.d1, action='stock', part_id=part, location='B', delta=1, reason='x')

    def test_drafter_copies_any_part(self):
        self.act(self.admin, action='lifecycle', id=self.other, lifecycle='active')
        for d in (
            dict(action='duplicate', source_id=self.other, prefix_id=1),
            dict(action='revision', id=self.other),
        ):
            with self.subTest(action=d['action']):
                new = self.act(self.d1, **d)['id']
                self.assertEqual(self.part(new)['created_by'], self.d1['id'])
                self.assertEqual(self.part(new)['agent_edit'], 0)
                self.act(self.d1, action='part', id=new, description='Improved')

    def test_suppliers_only_on_workable_drafts(self):
        self.act(self.admin, action='lifecycle', id=self.own, lifecycle='active')
        with self.assertRaises(PermissionError):
            self.act(self.d1, action='offer', part_id=self.own, supplier='JLC', currency='GBP')
        self.act(self.admin, action='offer', part_id=self.own, supplier='JLC', currency='GBP')

    def test_draft_opened_to_drafters(self):
        with self.assertRaises(PermissionError):
            self.act(self.d1, action='part', id=self.own, agent_edit=True)
        self.act(self.admin, action='part', id=self.other, agent_edit=True)
        self.assertEqual(self.part(self.other)['agent_edit'], 1)
        for user in (self.d1, self.d2):
            self.act(user, action='part', id=self.other, description='Agent edit')
            self.act(user, action='offer', part_id=self.other, supplier='JLC', currency='GBP')
            self.act(
                user,
                action='cad_save',
                part_id=self.other,
                label=user['username'],
                symbol='Device:R',
                reference='R',
            )
        # Opened drafts can be worked on, but not deleted or closed again by drafters.
        with self.assertRaises(PermissionError):
            self.act(self.d1, action='delete_part', id=self.other)
        with self.assertRaises(PermissionError):
            self.act(self.d1, action='part', id=self.other, agent_edit=False)
        # Leaving agent_edit out keeps it as it is.
        self.act(self.d1, action='part', id=self.other, notes='n')
        self.act(self.admin, action='part', id=self.other, agent_edit='0')
        with self.assertRaises(PermissionError):
            self.act(self.d1, action='part', id=self.other, description='Closed')

    def test_drafter_cannot_change_lifecycle_or_admin_settings(self):
        for target in ('active', 'obsolete'):
            with self.assertRaises(PermissionError):
                self.act(self.d1, action='lifecycle', id=self.own, lifecycle=target)
        self.assertEqual(self.part(self.own)['lifecycle'], 'draft')
        for d in (
            dict(action='settings', company_name='x'),
            dict(action='prefix', code='CAP', description='Caps'),
            dict(action='user', username='x', role='admin', password='a-long-password-1'),
        ):
            with self.subTest(action=d['action']), self.assertRaises(PermissionError):
                self.act(self.d1, **d)

    def test_new_revision_of_own_released_part(self):
        self.act(self.admin, action='lifecycle', id=self.own, lifecycle='active')
        with self.assertRaises(ValueError):
            self.act(self.d1, action='part', id=self.own, description='locked')
        rev = self.act(self.d1, action='revision', id=self.own)['id']
        self.assertEqual(self.part(rev)['lifecycle'], 'draft')
        self.assertEqual(self.part(rev)['created_by'], self.d1['id'])

    def test_drafter_role_is_assignable_and_existing_parts_have_no_creator(self):
        with app.connect() as c:
            c.execute('UPDATE parts SET created_by=NULL WHERE id=?', (self.own,))
        with self.assertRaises(PermissionError):
            self.act(self.d1, action='part', id=self.own, description='legacy')
        self.act(self.admin, action='user', id=self.d2['id'], username='drafter2', role='editor')
        with app.connect() as c:
            role = c.execute('SELECT role FROM users WHERE id=?', (self.d2['id'],)).fetchone()[0]
        self.assertEqual(role, 'editor')

    def test_http_upload_import_and_state(self):
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        with app.connect() as c:
            token = sessions.login(c, 'drafter1', 'a-long-password-1')

        def post(path, body, content_type='application/json'):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
            headers = {
                'Cookie': 'parts_session=' + token,
                'X-Parts-Request': '1',
                'Content-Type': content_type,
            }
            conn.request('POST', path, body, headers)
            r = conn.getresponse()
            result = r.status, json.loads(r.read())
            conn.close()
            return result

        self.assertEqual(post(f'/api/upload?part_id={self.own}&name=a.pdf', b'x', 'x/y')[0], 200)
        self.assertEqual(post(f'/api/upload?part_id={self.other}&name=a.pdf', b'x', 'x/y')[0], 403)
        # Files are locked on release, for every role.
        self.act(self.admin, action='lifecycle', id=self.other, lifecycle='active')
        status, r = post(f'/api/upload?part_id={self.other}&name=b.pdf', b'x', 'x/y')
        self.assertEqual(status, 400)
        self.assertIn('Files on released parts are locked', r['error'])
        status, body = post(
            '/api/action',
            json.dumps({'action': 'lifecycle', 'id': self.own, 'lifecycle': 'active'}),
        )
        self.assertEqual(status, 403)
        csv_text = 'prefix,description\nRES,Imported\n'
        status, preview = post('/api/import', json.dumps({'kind': 'parts', 'csv': csv_text}))
        self.assertEqual(status, 200)
        status, saved = post(
            '/api/import',
            json.dumps(
                {
                    'kind': 'parts',
                    'csv': csv_text,
                    'confirm': True,
                    'preview_digest': preview['preview_digest'],
                }
            ),
        )
        self.assertTrue(saved['saved'])
        with app.connect() as c:
            row = c.execute("SELECT created_by FROM parts WHERE description='Imported'").fetchone()
        self.assertEqual(row[0], self.d1['id'])
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
        conn.request('GET', '/api/state', headers={'Cookie': 'parts_session=' + token})
        state = json.loads(conn.getresponse().read())
        conn.close()
        self.assertEqual(state['me']['role'], 'drafter')
        self.assertEqual(len(state['parts']), 3)  # Drafters see every part, including drafts.
        names = {p['id']: p['created_by_name'] for p in state['parts']}
        self.assertEqual(names[self.own], 'drafter1')


if __name__ == '__main__':
    unittest.main()
