import unittest

import app
import test_api


class HistoryTests(unittest.TestCase):
    """Change log, deleting files and drafts, and reserved part numbers.

    Reuses the API test setup: an admin, a drafter called agent with an API
    token (self.call uses it), and an admin draft RES-000000-00.
    """

    setUp = test_api.ApiTokenTests.setUp
    tearDown = test_api.ApiTokenTests.tearDown
    act = test_api.ApiTokenTests.act
    call = test_api.ApiTokenTests.call

    def make_token(self, user):
        return self.act(user, action='token_create', scope='api', name='t', days=0)['token']

    def events(self, part_id):
        with app.connect() as c:
            return [e['event'] for e in app.history.entries(c, part_id=part_id)][::-1]

    def test_changes_are_logged_with_old_and_new_values(self):
        part = self.call(
            'POST', '/api/action', {'action': 'part', 'prefix_id': 1, 'description': 'Board'}
        )[1]['id']
        self.call('POST', '/api/action', {'action': 'part', 'id': part, 'description': 'Board B'})
        self.call('POST', '/api/action', {'action': 'part', 'id': part, 'description': 'Board B'})
        self.call(
            'POST',
            '/api/action',
            {
                'action': 'offer',
                'part_id': part,
                'supplier': 'JLCPCB',
                'sku': 'C1',
                'currency': 'GBP',
            },
        )
        bom = self.call('POST', '/api/action', {'action': 'assembly_bom', 'id': part})[1]['id']
        line = {'action': 'line', 'bom_id': bom, 'part_id': self.admin_part, 'quantity': 2}
        self.call('POST', '/api/action', line)
        self.call('POST', '/api/action', {**line, 'quantity': 3})
        self.call(
            'POST',
            '/api/action',
            {
                'action': 'cad_save',
                'part_id': part,
                'label': 'Main',
                'symbol': 'Device:R',
                'reference': 'R',
            },
        )
        self.call('POST', f'/api/upload?part_id={part}&name=spec.pdf', raw=b'%PDF')
        self.act(self.admin, action='lifecycle', id=self.admin_part, lifecycle='active')
        self.act(self.admin, action='lifecycle', id=part, lifecycle='active')
        self.assertEqual(
            self.events(part),
            [
                'created',
                'edited',  # The repeated identical save is not logged.
                'supplier_added',
                'bom_created',
                'bom_line_added',
                'bom_line_changed',
                'cad_added',
                'attachment_added',
                'lifecycle',
            ],
        )
        detail = self.call('GET', f'/api/parts/{part}')[1]
        edited = [e for e in detail['history'] if e['event'] == 'edited'][0]
        self.assertEqual(edited['details']['changes'], {'description': ['Board', 'Board B']})
        self.assertEqual(edited['username'], 'agent')
        changed = [e for e in detail['history'] if e['event'] == 'bom_line_changed'][0]
        self.assertEqual(changed['details']['changes'], {'quantity': [2, 3]})
        lifecycle = detail['history'][0]
        self.assertEqual(lifecycle['username'], 'admin')
        self.assertEqual(lifecycle['details']['changes'], {'lifecycle': ['draft', 'active']})
        revision = self.act(self.admin, action='revision', id=part)['id']
        with app.connect() as c:
            first = app.history.entries(c, part_id=revision)[-1]
        self.assertEqual(first['details'], {'revision_of': 'RES-000001-00'})

    def test_attachments_are_soft_deleted_and_restorable(self):
        part = self.call(
            'POST', '/api/action', {'action': 'part', 'prefix_id': 1, 'description': 'Mine'}
        )[1]['id']
        file_id = self.call('POST', f'/api/upload?part_id={part}&name=a.pdf', raw=b'A')[1]['id']
        status, r = self.call('POST', '/api/action', {'action': 'delete_attachment', 'id': file_id})
        self.assertEqual(status, 200)
        self.assertEqual(r['part']['attachments'], [])
        self.assertNotIn('deleted_attachments', r['part'])  # Administrators only.
        self.assertEqual(self.call('GET', f'/attachment/{file_id}')[0], 404)
        status, r = self.call(
            'POST', '/api/action', {'action': 'restore_attachment', 'id': file_id}
        )
        self.assertEqual(status, 403)
        admin = self.make_token(self.admin)
        detail = self.call('GET', f'/api/parts/{part}', token=admin)[1]
        self.assertEqual(detail['deleted_attachments'][0]['deleted_by_name'], 'agent')
        self.assertEqual(self.call('GET', f'/attachment/{file_id}', token=admin), (200, b'A'))
        self.call('POST', '/api/action', {'action': 'restore_attachment', 'id': file_id}, admin)
        self.assertEqual(self.call('GET', f'/attachment/{file_id}'), (200, b'A'))
        self.assertEqual(
            self.events(part)[-3:],
            ['attachment_added', 'attachment_deleted', 'attachment_restored'],
        )

    def test_drafter_deletes_files_only_where_it_works(self):
        file_id = self.call(
            'POST',
            f'/api/upload?part_id={self.admin_part}&name=a.pdf',
            raw=b'A',
            token=self.make_token(self.admin),
        )[1]['id']
        status, _ = self.call('POST', '/api/action', {'action': 'delete_attachment', 'id': file_id})
        self.assertEqual(status, 403)
        self.act(self.admin, action='part', id=self.admin_part, agent_edit=True)
        self.assertEqual(
            self.call('POST', '/api/action', {'action': 'delete_attachment', 'id': file_id})[0], 200
        )

    def test_files_are_locked_on_release(self):
        admin = self.make_token(self.admin)
        upload = f'/api/upload?part_id={self.admin_part}&name=%s.pdf'
        kept = self.call('POST', upload % 'kept', raw=b'K', token=admin)[1]['id']
        gone = self.call('POST', upload % 'gone', raw=b'G', token=admin)[1]['id']
        self.call('POST', '/api/action', {'action': 'delete_attachment', 'id': gone}, admin)
        self.act(self.admin, action='lifecycle', id=self.admin_part, lifecycle='active')
        part = self.call('GET', f'/api/parts/{self.admin_part}', token=admin)[1]
        for permission in ('attach', 'delete_attachments', 'restore_attachments'):
            self.assertFalse(part['allowed'][permission], permission)
        for token in (admin, None):
            status, r = self.call('POST', upload % 'new', raw=b'N', token=token)
            self.assertEqual(status, 400)
            self.assertIn('Files on released parts are locked', r['error'])
        for action, file_id in (('delete_attachment', kept), ('restore_attachment', gone)):
            status, r = self.call('POST', '/api/action', {'action': action, 'id': file_id}, admin)
            self.assertEqual(status, 400)
            self.assertIn('Create a new revision', r['error'])
        # A new revision starts with copies of the current files, which it can change.
        rev = self.call('POST', '/api/action', {'action': 'revision', 'id': self.admin_part})[1]
        self.assertNotIn('copy_files', rev)
        files = rev['part']['attachments']
        self.assertEqual([f['name'] for f in files], ['kept.pdf'])
        self.assertNotEqual(files[0]['id'], kept)
        self.assertEqual(self.call('GET', files[0]['download_url']), (200, b'K'))
        self.call(
            'POST', '/api/action', {'action': 'delete_attachment', 'id': files[0]['id']}, admin
        )
        self.call('POST', '/api/action', {'action': 'delete_part', 'id': rev['id']}, admin)
        # Deleting the revision removes its copy, not the released part's file.
        self.assertEqual(self.call('GET', f'/attachment/{kept}'), (200, b'K'))

    def test_delete_draft_reserves_its_number(self):
        self.act(self.admin, action='lifecycle', id=self.admin_part, lifecycle='active')
        rev1 = self.call('POST', '/api/action', {'action': 'revision', 'id': self.admin_part})[1]
        self.assertEqual(rev1['part']['ipn'], 'RES-000000-01')
        self.call('POST', f'/api/upload?part_id={rev1["id"]}&name=a.pdf', raw=b'A')
        with app.connect() as c:
            stored = c.execute('SELECT stored FROM attachments').fetchone()[0]
        self.assertTrue((app.DATA / 'attachments' / stored).exists())
        status, r = self.call('POST', '/api/action', {'action': 'delete_part', 'id': rev1['id']})
        self.assertEqual((status, r), (200, {'ok': True, 'deleted': 'RES-000000-01'}))
        self.assertFalse((app.DATA / 'attachments' / stored).exists())
        self.assertEqual(self.call('GET', '/api/parts/RES-000000-01')[0], 400)
        # The deleted revision number is skipped, and its history is kept.
        rev2 = self.call('POST', '/api/action', {'action': 'revision', 'id': self.admin_part})[1]
        self.assertEqual(rev2['part']['ipn'], 'RES-000000-02')
        log = self.call('GET', '/api/history?ipn=RES-000000-01')[1]
        self.assertEqual([e['event'] for e in log], ['deleted', 'attachment_added', 'created'])
        self.assertEqual(log[0]['details']['attachments'], ['a.pdf'])
        # It may reuse the deleted draft's id, but not its history.
        self.assertEqual(rev2['id'], rev1['id'])
        self.assertEqual([e['event'] for e in rev2['part']['history']], ['created'])
        # A deleted part number is never allocated again, even after deleting the newest.
        new = self.act(self.admin, action='part', prefix_id=1, description='x')['id']
        self.act(self.admin, action='delete_part', id=new)
        again = self.act(self.admin, action='part', prefix_id=1, description='y')['id']
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT ipn FROM parts WHERE id=?', (again,)).fetchone()[0],
                'RES-000002-00',
            )

    def test_delete_draft_refusals(self):
        status, r = self.call(
            'POST', '/api/action', {'action': 'delete_part', 'id': self.admin_part}
        )
        self.assertEqual(status, 403)  # Drafters delete only their own drafts.
        mine = self.call(
            'POST', '/api/action', {'action': 'part', 'prefix_id': 1, 'description': 'Mine'}
        )[1]['id']
        board = self.act(self.admin, action='part', prefix_id=1, description='Board')['id']
        bom = self.act(self.admin, action='assembly_bom', id=board)['id']
        self.act(self.admin, action='line', bom_id=bom, part_id=mine, quantity=1)
        status, r = self.call('POST', '/api/action', {'action': 'delete_part', 'id': mine})
        self.assertEqual(status, 400)
        self.assertIn('RES-000002-00', r['error'])
        self.act(self.admin, action='stock', part_id=board, location='B', delta=1, reason='x')
        with self.assertRaisesRegex(ValueError, 'stock'):
            self.act(self.admin, action='delete_part', id=board)
        self.act(self.admin, action='lifecycle', id=self.admin_part, lifecycle='active')
        with self.assertRaisesRegex(ValueError, 'Only drafts'):
            self.act(self.admin, action='delete_part', id=self.admin_part)

    def test_parts_report_what_the_user_may_do(self):
        part = self.call('GET', f'/api/parts/{self.admin_part}')[1]
        self.assertFalse(part['can_change'])
        self.assertEqual({k for k, v in part['allowed'].items() if v}, {'revise'})
        self.act(self.admin, action='part', id=self.admin_part, agent_edit=True)
        part = self.call('GET', f'/api/parts/{self.admin_part}')[1]
        self.assertTrue(part['can_change'])
        self.assertFalse(part['allowed']['delete'])
        self.assertFalse(part['allowed']['stock'])
        listed = self.call('GET', '/api/parts')[1]['parts'][0]
        self.assertEqual(listed['agent_edit'], 1)
        self.assertTrue(listed['allowed']['suppliers'])


if __name__ == '__main__':
    unittest.main()
