import tempfile
import unittest
from pathlib import Path

import app
import csv_imports
import structure


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.user = dict(c.execute('SELECT * FROM users').fetchone())
        self.act(action='prefix', code='TST', description='Test')

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, **d):
        with app.connect() as c:
            return app.mutate(c, d, self.user)

    def run_import(self, d):
        with app.connect() as c:
            return csv_imports.run(c, d, self.user, app.mutate)

    def test_parts_preview_atomicity_and_stale(self):
        d = {
            'kind': 'parts',
            'csv': 'prefix,description,manufacturer,manufacturer_pn\nTST,First,Maker,XYZ\nTST,Second,Maker,XYZ\n',
        }
        preview = self.run_import(d)
        self.assertFalse(preview['errors'])
        self.assertTrue(preview['warnings'])
        with app.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM parts').fetchone()[0], 0)
        result = self.run_import(
            {**d, 'confirm': True, 'preview_digest': preview['preview_digest']}
        )
        self.assertTrue(result['saved'])
        with self.assertRaises(ValueError):
            self.run_import({**d, 'confirm': True, 'preview_digest': preview['preview_digest']})
        bad = {'kind': 'parts', 'csv': 'prefix,description\nTST,Okay\nBAD,Oops\n'}
        p = self.run_import(bad)
        self.assertEqual(p['errors'][0]['row'], 3)
        with self.assertRaises(ValueError):
            self.run_import({**bad, 'confirm': True, 'preview_digest': p['preview_digest']})
        with app.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM parts').fetchone()[0], 2)
            self.assertEqual(c.execute('SELECT next_number FROM part_prefixes').fetchone()[0], 2)

    def test_bom_merge_replace_cycle_and_release(self):
        parent = self.act(action='part', prefix_id=1)['id']
        child = self.act(action='part', prefix_id=1)['id']
        other = self.act(action='part', prefix_id=1)['id']
        bom = self.act(action='assembly_bom', id=parent)['id']
        self.act(action='line', bom_id=bom, part_id=other, quantity=1)
        d = {
            'kind': 'bom',
            'part_id': parent,
            'mode': 'merge',
            'csv': 'part_number,quantity,references\nTST-000001-00,2,"R1,R2"\n',
        }
        preview = self.run_import(d)
        self.assertEqual(len(preview['preview']), 2)
        self.run_import({**d, 'confirm': True, 'preview_digest': preview['preview_digest']})
        d['mode'] = 'replace'
        p = self.run_import(d)
        self.assertEqual(len(p['preview']), 1)
        self.run_import({**d, 'confirm': True, 'preview_digest': p['preview_digest']})
        cyclic = {**d, 'part_id': child, 'csv': 'part_number,quantity\nTST-000000-00,1\n'}
        self.assertTrue(self.run_import(cyclic)['errors'])
        self.act(action='lifecycle', id=child, lifecycle='active')
        self.act(action='lifecycle', id=parent, lifecycle='active')
        with self.assertRaises(ValueError):
            self.run_import(d)

    def test_bom_import_skips_parts_excluded_from_bom(self):
        parent = self.act(action='part', prefix_id=1)['id']
        self.act(action='part', prefix_id=1)
        self.act(action='part', prefix_id=1, exclude_from_bom=1)
        d = {
            'kind': 'bom',
            'part_id': parent,
            'mode': 'merge',
            'csv': 'part_number,quantity,references\nTST-000001-00,1,R1\nTST-000002-00,4,H1-H4\n',
        }
        preview = self.run_import(d)
        self.assertEqual(preview['errors'], [])
        self.assertEqual([x['ipn'] for x in preview['preview']], ['TST-000001-00'])
        self.assertIn('Row 3: TST-000002-00 is marked Exclude from BOM', preview['warnings'][0])
        self.assertTrue(
            self.run_import({**d, 'confirm': True, 'preview_digest': preview['preview_digest']})[
                'saved'
            ]
        )
        with app.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM lines').fetchone()[0], 1)

    def test_terminal_empty_bom_and_templates(self):
        p = self.act(action='part', prefix_id=1)['id']
        self.act(action='assembly_bom', id=p)
        self.act(action='lifecycle', id=p, lifecycle='active')
        with app.connect() as c:
            self.assertEqual(structure.explode(c, p, 3)['flat'][0]['required'], '3')
        for kind in ('parts', 'bom'):
            self.assertTrue(csv_imports.parse(kind, csv_imports.template(kind)))
        with self.assertRaises(ValueError):
            csv_imports.parse('parts', 'prefix,prefix,description\nTST,TST,x')


if __name__ == '__main__':
    unittest.main()
