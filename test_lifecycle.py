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
