import tempfile
import unittest
from pathlib import Path

import app


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.user = dict(c.execute('SELECT * FROM users').fetchone())
        self.act(action='prefix', code='PCA', description='Assemblies', can_have_bom=1)
        self.act(action='prefix', code='RES', description='Resistors')

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, **d):
        with app.connect() as c:
            return app.mutate(c, d, self.user)

    def test_release_revision_obsolete(self):
        a = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        r = self.act(action='part', prefix_id=2)['id']
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT ipn FROM parts WHERE id=?', (a,)).fetchone()[0], 'PCA-000000-00'
            )
        b = self.act(action='assembly_bom', id=a)['id']
        self.act(action='line', bom_id=b, part_id=r, quantity=2)
        with self.assertRaises(ValueError):
            self.act(action='lifecycle', id=a, lifecycle='active')
        self.act(action='lifecycle', id=r, lifecycle='active')
        self.act(action='lifecycle', id=a, lifecycle='active')
        with self.assertRaises(ValueError):
            self.act(action='line', bom_id=b, part_id=r, quantity=3)
        with self.assertRaises(ValueError):
            self.act(action='part', id=a, description='change')
        new = self.act(action='revision', id=a)['id']
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT lifecycle FROM parts WHERE id=?', (new,)).fetchone()[0], 'draft'
            )
            b2 = c.execute('SELECT id FROM boms WHERE assembly_id=?', (new,)).fetchone()[0]
            self.assertEqual(
                c.execute('SELECT quantity FROM lines WHERE bom_id=?', (b2,)).fetchone()[0], 2
            )
        self.act(action='line', bom_id=b2, part_id=r, quantity=5)
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT quantity FROM lines WHERE bom_id=?', (b,)).fetchone()[0], 2
            )
        self.act(action='lifecycle', id=a, lifecycle='obsolete')
        with self.assertRaises(ValueError):
            self.act(action='lifecycle', id=a, lifecycle='draft')
        nextpart = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT ipn FROM parts WHERE id=?', (nextpart,)).fetchone()[0],
                'PCA-000001-00',
            )
        app.init()  # migration is idempotent

    def test_revisions_have_independent_lifecycles(self):
        """Releasing a new revision leaves older ones usable until each is made obsolete."""

        def lifecycle(part_id):
            with app.connect() as c:
                return c.execute('SELECT lifecycle FROM parts WHERE id=?', (part_id,)).fetchone()[0]

        def kicad_ipns():
            with app.connect() as c:
                listed = app.cad.response(
                    c, '/kicad-api/v1/parts/category/2.json', {'include_drafts': 0}
                )
            return [p['fields']['Internal Part Number']['value'] for p in listed[1]]

        r0 = self.act(action='part', prefix_id=2, description='10k')['id']
        self.act(action='cad_save', part_id=r0, label='Main', symbol='Device:R', reference='R')
        self.act(action='lifecycle', id=r0, lifecycle='active')
        r1 = self.act(action='revision', id=r0)['id']
        self.assertEqual((lifecycle(r0), lifecycle(r1)), ('active', 'draft'))
        self.act(action='lifecycle', id=r1, lifecycle='active')
        self.assertEqual((lifecycle(r0), lifecycle(r1)), ('active', 'active'))
        self.assertEqual(kicad_ipns(), ['RES-000000-00', 'RES-000000-01'])
        # The older revision is still fully usable: new BOM lines, stock, release of assemblies.
        board = self.act(action='part', prefix_id=1)['id']
        bom = self.act(action='assembly_bom', id=board)['id']
        self.act(action='line', bom_id=bom, part_id=r0, quantity=2)
        self.act(action='stock', part_id=r0, location='Shelf', delta=10, reason='Delivery')
        self.act(action='lifecycle', id=board, lifecycle='active')
        # Obsoleting it affects only that revision.
        self.act(action='lifecycle', id=r0, lifecycle='obsolete')
        self.assertEqual((lifecycle(r0), lifecycle(r1)), ('obsolete', 'active'))
        self.assertEqual(lifecycle(board), 'active')  # Existing assemblies keep their BOM.
        self.assertEqual(kicad_ipns(), ['RES-000000-01'])
        other = self.act(action='part', prefix_id=1)['id']
        other_bom = self.act(action='assembly_bom', id=other)['id']
        with self.assertRaisesRegex(ValueError, 'Obsolete parts cannot be added'):
            self.act(action='line', bom_id=other_bom, part_id=r0, quantity=1)
        # A new revision of the assembly copies the obsolete line, but cannot be released
        # until it uses the current revision instead.
        board2 = self.act(action='revision', id=board)['id']
        bom2 = self.act(action='assembly_bom', id=board2)['id']
        with self.assertRaisesRegex(ValueError, 'all direct BOM parts to be active'):
            self.act(action='lifecycle', id=board2, lifecycle='active')
        with app.connect() as c:
            line = c.execute('SELECT id FROM lines WHERE bom_id=?', (bom2,)).fetchone()[0]
        self.act(action='remove_line', id=line)
        self.act(action='line', bom_id=bom2, part_id=r1, quantity=2)
        self.act(action='lifecycle', id=board2, lifecycle='active')
        self.assertEqual((lifecycle(board), lifecycle(board2)), ('active', 'active'))
        # Remaining stock of the obsolete revision can still be used up.
        self.act(action='stock', part_id=r0, location='Shelf', delta=-10, reason='Used')

    def test_cycle_and_legacy_assignment(self):
        a = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        b = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        ba = self.act(action='assembly_bom', id=a)['id']
        bb = self.act(action='assembly_bom', id=b)['id']
        self.act(action='line', bom_id=ba, part_id=b, quantity=1)
        with self.assertRaises(ValueError):
            self.act(action='line', bom_id=bb, part_id=a, quantity=1)
        with self.assertRaises(ValueError):
            self.act(action='line', bom_id=bb, part_id=b, quantity=1)
        other = self.act(action='part', prefix_id=1, part_type='assembly')['id']
        with app.connect() as c:
            legacy = c.execute("INSERT INTO boms(name) VALUES ('Legacy')").lastrowid
            c.execute('INSERT INTO lines(bom_id,part_id,quantity) VALUES (?,?,1)', (legacy, b))
        self.act(action='assembly_bom', id=other, legacy_id=legacy)
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT assembly_id FROM boms WHERE id=?', (legacy,)).fetchone()[0], other
            )


if __name__ == '__main__':
    unittest.main()
