import unittest

import app
import test_api


class SuperAdminTests(unittest.TestCase):
    """Super administrators change parts in any lifecycle state (permissions.unlocked).

    Reuses the API test setup: an admin, a drafter called agent and an admin draft
    RES-000000-00. The admin is made a super administrator from the command line
    helper, and self.call uses its API token.
    """

    tearDown = test_api.ApiTokenTests.tearDown
    act = test_api.ApiTokenTests.act
    call = test_api.ApiTokenTests.call

    def setUp(self):
        test_api.ApiTokenTests.setUp(self)
        self.act(self.admin, action='user', username='plain', role='admin', password='x' * 12)
        with app.connect() as c:
            app.accounts.make_superadmin(c, 'admin')
            self.admin = dict(c.execute("SELECT * FROM users WHERE username='admin'").fetchone())
            self.plain = dict(c.execute("SELECT * FROM users WHERE username='plain'").fetchone())
        self.token = self.act(self.admin, action='token_create', scope='api', name='t', days=0)[
            'token'
        ]
        self.part = self.admin_part
        self.act(self.admin, action='lifecycle', id=self.part, lifecycle='active')

    def post(self, d):
        status, r = self.call('POST', '/api/action', d)
        self.assertEqual(status, 200, r)
        return r

    def history(self):
        return self.call('GET', f'/api/parts/{self.part}')[1]['history']

    def test_only_super_administrators_grant_the_role(self):
        me = self.call('GET', '/api/me')[1]
        self.assertEqual(me['role'], 'superadmin')
        self.assertTrue(me['permissions']['change_released_parts'])
        new = {'action': 'user', 'username': 'boss', 'role': 'superadmin', 'password': 'y' * 12}
        with self.assertRaises(PermissionError):
            self.act(self.plain, **new)
        with self.assertRaises(PermissionError):  # Nor change one.
            self.act(self.plain, action='user', id=self.admin['id'], username='admin', role='admin')
        self.act(self.admin, **new)
        with self.assertRaises(ValueError):
            self.act(self.admin, action='user', id=self.admin['id'], username='admin', role='admin')
        # Administrators keep their other powers, and parts stay locked for them.
        self.act(self.plain, action='prefix', code='CAP', description='Capacitors')
        with self.assertRaises(ValueError):
            self.act(self.plain, action='part', id=self.part, description='Changed')
        with app.connect() as c, self.assertRaises(ValueError):
            app.accounts.make_superadmin(c, 'nobody')

    def test_can_do_everything_an_administrator_can(self):
        rank = {False: 0, 'none': 0, 'all_drafts': 1, True: 2, 'all': 2}
        for k, v in app.permissions.PERMISSIONS['admin'].items():
            self.assertGreaterEqual(rank[app.permissions.PERMISSIONS['superadmin'][k]], rank[v], k)
        self.assertTrue(app.permissions.is_admin(self.admin))

    def test_changes_released_parts_and_logs_them(self):
        r = self.post({'action': 'part', 'id': self.part, 'description': 'Fixed typo'})
        self.assertEqual(
            (r['part']['description'], r['part']['lifecycle']), ('Fixed typo', 'active')
        )
        self.assertTrue(r['part']['allowed']['edit'])
        bom = self.post({'action': 'assembly_bom', 'id': self.part})['id']
        child = self.act(self.admin, action='part', prefix_id=1, description='Child')['id']
        self.post({'action': 'line', 'bom_id': bom, 'part_id': child, 'quantity': 2})
        mapping = {'action': 'cad_save', 'part_id': self.part, 'label': 'Main'}
        mapping.update(symbol='Device:R', reference='R')
        m = self.post(mapping)['part']['cad_mappings'][0]
        self.post({**mapping, 'id': m['id'], 'symbol': 'Device:R_Small'})
        status, r = self.call('POST', f'/api/upload?part_id={self.part}&name=a.pdf', raw=b'A')
        self.assertEqual(status, 200, r)
        self.post({'action': 'delete_attachment', 'id': r['id']})
        self.post({'action': 'restore_attachment', 'id': r['id']})
        history = self.history()
        self.assertEqual(
            [e['event'] for e in history[:8]],
            [
                'attachment_restored',
                'attachment_deleted',
                'attachment_added',
                'cad_changed',
                'cad_added',
                'bom_line_added',
                'bom_created',
                'edited',
            ],
        )
        self.assertEqual({e['username'] for e in history[:8]}, {'admin'})
        self.assertTrue(history[0]['can_undo'])
        self.assertEqual(
            self.call('POST', '/api/action', {'action': 'undo', 'id': history[0]['id']})[0], 200
        )
        # A plain administrator sees the same part as locked.
        with self.assertRaises(ValueError):
            self.act(self.plain, action='delete_attachment', id=r['id'])

    def test_any_lifecycle_move_and_delete(self):
        self.post({'action': 'lifecycle', 'id': self.part, 'lifecycle': 'obsolete'})
        self.post({'action': 'lifecycle', 'id': self.part, 'lifecycle': 'active'})
        self.post({'action': 'lifecycle', 'id': self.part, 'lifecycle': 'draft'})
        status, r = self.call(
            'POST', '/api/action', {'action': 'lifecycle', 'id': self.part, 'lifecycle': 'draft'}
        )
        self.assertEqual(status, 400)  # Already a draft.
        changes = [e['details']['changes']['lifecycle'] for e in self.history()[:3]]
        self.assertEqual(
            changes, [['active', 'draft'], ['obsolete', 'active'], ['active', 'obsolete']]
        )
        self.post({'action': 'lifecycle', 'id': self.part, 'lifecycle': 'active'})
        with self.assertRaises(ValueError):  # Others still only move forwards.
            self.act(self.plain, action='lifecycle', id=self.part, lifecycle='draft')
        r = self.post({'action': 'delete_part', 'id': self.part})
        self.assertEqual(r['deleted'], 'RES-000000-00')
        history = self.call('GET', '/api/history?ipn=RES-000000-00')[1]
        self.assertEqual((history[0]['event'], history[0]['username']), ('deleted', 'admin'))


if __name__ == '__main__':
    unittest.main()
