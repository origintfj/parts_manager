import unittest

import app
import test_api


class UndoTests(unittest.TestCase):
    """Undoing change-log entries on drafts (undo.py).

    Reuses the API test setup: an admin, a drafter called agent with an API
    token (self.call uses it), and an admin draft RES-000000-00.
    """

    tearDown = test_api.ApiTokenTests.tearDown
    act = test_api.ApiTokenTests.act
    call = test_api.ApiTokenTests.call

    def setUp(self):
        test_api.ApiTokenTests.setUp(self)
        self.part = self.post({'action': 'part', 'prefix_id': 1, 'description': 'Board'})['id']

    def post(self, d, token=None):
        status, r = self.call('POST', '/api/action', d, token)
        self.assertEqual(status, 200, r)
        return r

    def history(self):
        return self.call('GET', f'/api/parts/{self.part}')[1]['history']

    def latest(self, event):
        return next(e for e in self.history() if e['event'] == event)

    def undo(self, entry, token=None):
        return self.call('POST', '/api/action', {'action': 'undo', 'id': entry['id']}, token)

    def test_undo_edit_then_redo(self):
        self.post({'action': 'part', 'id': self.part, 'description': 'Wrong', 'mpn': 'X'})
        edit = self.latest('edited')
        self.assertTrue(edit['can_undo'])
        status, r = self.undo(edit)
        self.assertEqual(status, 200)
        self.assertEqual((r['part']['description'], r['part']['mpn']), ('Board', ''))
        history = self.history()
        self.assertEqual(history[0]['details']['undo_of'], edit['id'])
        self.assertEqual(history[0]['details']['changes']['description'], ['Wrong', 'Board'])
        original = history[1]
        self.assertEqual((original['undone_by'], original['can_undo']), ('agent', False))
        self.assertEqual(self.undo(original)[0], 400)  # Already undone.
        # Undoing the undo redoes the change.
        r = self.undo(history[0])[1]
        self.assertEqual(r['part']['description'], 'Wrong')

    def test_later_change_must_be_undone_first(self):
        self.post({'action': 'part', 'id': self.part, 'description': 'B'})
        first = self.latest('edited')
        self.post({'action': 'part', 'id': self.part, 'description': 'C'})
        second = self.latest('edited')
        status, r = self.undo(first)
        self.assertEqual(status, 400)
        self.assertIn('Undo the later change first', r['error'])
        self.assertEqual(self.undo(second)[1]['part']['description'], 'B')
        self.assertEqual(self.undo(first)[1]['part']['description'], 'Board')

    def test_suppliers(self):
        self.post(
            {
                'action': 'offer',
                'part_id': self.part,
                'supplier': 'LCSC',
                'sku': 'C1',
                'price': '0.10',
                'currency': 'GBP',
                'url': 'https://example.com/c1',
            }
        )
        added = self.latest('supplier_added')
        offer = self.call('GET', f'/api/parts/{self.part}')[1]['offers'][0]
        self.post({'action': 'remove_offer', 'id': offer['id']})
        self.assertEqual(self.undo(added)[0], 400)  # Already removed.
        r = self.undo(self.latest('supplier_removed'))[1]
        restored = r['part']['offers'][0]
        self.assertEqual(
            {k: restored[k] for k in ('supplier', 'sku', 'price', 'currency', 'url')},
            {
                'supplier': 'LCSC',
                'sku': 'C1',
                'price': '0.10',
                'currency': 'GBP',
                'url': 'https://example.com/c1',
            },
        )
        self.assertEqual(self.undo(self.latest('supplier_added'))[1]['part']['offers'], [])

    def test_bom_lines(self):
        bom = self.post({'action': 'assembly_bom', 'id': self.part})['id']
        line = {'action': 'line', 'bom_id': bom, 'part_id': self.admin_part, 'quantity': 2}
        self.post({**line, 'refs': 'R1,R2'})
        self.post({**line, 'quantity': 3, 'refs': 'R1-R3'})
        r = self.undo(self.latest('bom_line_changed'))[1]
        self.assertEqual(
            (r['part']['bom']['lines'][0]['quantity'], r['part']['bom']['lines'][0]['refs']),
            (2, 'R1,R2'),
        )
        with app.connect() as c:
            line_id = c.execute('SELECT id FROM lines').fetchone()[0]
        self.post({'action': 'remove_line', 'id': line_id})
        r = self.undo(self.latest('bom_line_removed'))[1]
        self.assertEqual(r['part']['bom']['lines'][0]['quantity'], 2)
        added = [e for e in self.history() if e['event'] == 'bom_line_added'][-1]
        self.post({**line, 'quantity': 5})
        self.assertEqual(self.undo(added)[0], 400)  # Its quantity has changed since.
        self.undo(self.latest('bom_line_changed'))
        self.assertEqual(self.undo(added)[1]['part']['bom']['lines'], [])

    def test_bom_cleared_by_csv_import(self):
        bom = self.post({'action': 'assembly_bom', 'id': self.part})['id']
        self.post({'action': 'line', 'bom_id': bom, 'part_id': self.admin_part, 'quantity': 4})
        self.act(self.admin, action='part', prefix_id=1, description='Other')
        csv = 'part_number,quantity\nRES-000002-00,1\n'
        d = {'kind': 'bom', 'mode': 'replace', 'part_id': self.part, 'csv': csv}
        status, preview = self.call('POST', '/api/import', d)
        self.assertEqual(status, 200, preview)
        d.update(confirm=True, preview_digest=preview['preview_digest'])
        self.assertTrue(self.call('POST', '/api/import', d)[1]['saved'])
        cleared = self.latest('bom_cleared')
        self.assertEqual(cleared['details']['lines'][0]['part'], 'RES-000000-00')
        status, r = self.undo(cleared)
        self.assertEqual(status, 400)
        self.assertIn('BOM lines added since', r['error'])
        self.undo(self.latest('bom_line_added'))
        lines = self.undo(cleared)[1]['part']['bom']['lines']
        self.assertEqual([(x['part_id'], x['quantity']) for x in lines], [(self.admin_part, 4)])

    def test_cad_mappings(self):
        m = {
            'action': 'cad_save',
            'part_id': self.part,
            'label': 'Main',
            'symbol': 'Device:R',
            'reference': 'R',
            'value': '10k',
            'is_default': True,
        }
        mapping = self.post(m)['part']['cad_mappings'][0]
        self.post({'action': 'cad_save', 'part_id': self.part, 'id': mapping['id'], 'label': 'X'})
        r = self.undo(self.latest('cad_changed'))[1]
        self.assertEqual(r['part']['cad_mappings'][0]['label'], 'Main')
        self.post({'action': 'cad_remove', 'part_id': self.part, 'id': mapping['id']})
        r = self.undo(self.latest('cad_removed'))[1]
        restored = r['part']['cad_mappings'][0]
        self.assertEqual(
            (restored['label'], restored['value'], restored['is_default']), ('Main', '10k', 1)
        )
        restored = {'action': 'cad_save', 'part_id': self.part, 'id': restored['id']}
        self.post({**restored, 'value': '22k'})
        status, r = self.undo(self.latest('cad_added'))
        self.assertEqual(status, 400)  # Changed since it was added.
        self.undo(self.latest('cad_changed'))
        self.assertEqual(self.undo(self.latest('cad_added'))[1]['part']['cad_mappings'], [])

    def test_attachments_follow_file_permissions(self):
        file_id = self.call('POST', f'/api/upload?part_id={self.part}&name=a.pdf', raw=b'A')[1][
            'id'
        ]
        added = self.latest('attachment_added')
        self.assertEqual(self.undo(added)[1]['part']['attachments'], [])
        deleted = self.latest('attachment_deleted')
        self.assertFalse(deleted['can_undo'])  # Restoring files is for administrators.
        self.assertEqual(self.undo(deleted)[0], 403)
        admin = self.act(self.admin, action='token_create', scope='api', name='t', days=0)['token']
        r = self.undo(deleted, admin)[1]
        self.assertEqual(r['part']['attachments'][0]['id'], file_id)

    def test_drafts_only_and_permissions(self):
        self.post({'action': 'part', 'id': self.part, 'description': 'B'})
        edit = self.latest('edited')
        admin = self.act(self.admin, action='token_create', scope='api', name='t', days=0)['token']
        self.act(self.admin, action='part', id=self.admin_part, description='Changed')
        admin_edit = self.call('GET', f'/api/parts/{self.admin_part}')[1]['history'][0]
        self.assertFalse(admin_edit['can_undo'])  # Not the drafter's part.
        self.assertEqual(self.undo(admin_edit)[0], 403)
        # Opening the draft to drafters (staff only) can only be undone by staff.
        self.act(self.admin, action='part', id=self.part, agent_edit=True)
        opened = self.latest('edited')
        self.assertFalse(opened['can_undo'])
        self.assertEqual(self.undo(opened)[0], 403)
        self.assertEqual(self.undo(opened, admin)[0], 200)
        self.act(self.admin, action='lifecycle', id=self.part, lifecycle='active')
        self.assertFalse(self.latest('edited')['can_undo'])
        status, r = self.undo(edit, admin)
        self.assertEqual(status, 400)
        self.assertIn('only be undone while the part is a draft', r['error'])
        self.assertEqual(self.undo(self.latest('lifecycle'), admin)[0], 400)

    def test_entries_without_details_cannot_be_undone(self):
        with app.connect() as c:
            app.history.log(c, self.part, self.admin, 'supplier_removed', supplier='Old', sku='1')
        entry = self.latest('supplier_removed')
        self.assertFalse(entry['can_undo'])
        self.assertEqual(self.undo(entry)[1]['error'], 'This change cannot be undone.')
        self.assertFalse(self.latest('created')['can_undo'])


if __name__ == '__main__':
    unittest.main()
