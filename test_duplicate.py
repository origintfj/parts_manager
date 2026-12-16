import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import cad


class DuplicateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.user = dict(c.execute('SELECT * FROM users').fetchone())
        self.act(action='prefix', code='RES', description='Resistors')
        self.act(action='category', prefix_id=1, name='Passives')
        self.source = self.act(
            action='part',
            prefix_id=1,
            description='10k resistor',
            mpn='Original',
            manufacturer='Example',
            minimum=10,
            category='Passives',
            package='0603',
            parameters='10k',
            notes='Notes',
        )['id']

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, **d):
        with app.connect() as c:
            return app.mutate(c, d, self.user)

    def test_copy_is_independent_and_operational_records_empty(self):
        child = self.act(action='part', prefix_id=1)['id']
        bid = self.act(action='assembly_bom', id=self.source)['id']
        self.act(action='line', bom_id=bid, part_id=child, quantity=2, refs='R1,R2')
        self.act(
            action='cad_save',
            part_id=self.source,
            label='Standard',
            symbol='Device:R',
            reference='R',
            value='10k',
            exclude_from_sim=True,
        )
        self.act(action='stock', part_id=self.source, location='Drawer', delta=5, reason='Initial')
        self.act(action='offer', part_id=self.source, supplier='Example', sku='123', currency='GBP')
        with app.connect() as c:
            c.execute(
                'INSERT INTO attachments(part_id,name,stored) VALUES (?,?,?)',
                (self.source, 'test.txt', 'placeholder'),
            )
        for lifecycle in ('draft', 'active', 'obsolete'):
            if lifecycle == 'active':
                self.act(action='lifecycle', id=child, lifecycle='active')
                self.act(action='lifecycle', id=self.source, lifecycle='active')
            elif lifecycle == 'obsolete':
                self.act(action='lifecycle', id=self.source, lifecycle='obsolete')
            new = self.act(
                action='duplicate',
                source_id=self.source,
                description='20k resistor',
                mpn='Different',
            )['id']
            with app.connect() as c:
                p = dict(c.execute('SELECT * FROM parts WHERE id=?', (new,)).fetchone())
                original = dict(
                    c.execute('SELECT * FROM parts WHERE id=?', (self.source,)).fetchone()
                )
                self.assertNotEqual(p['part_number'], original['part_number'])
                self.assertEqual(p['revision'], 0)
                self.assertEqual(p['lifecycle'], 'draft')
                self.assertEqual(p['description'], '20k resistor')
                self.assertEqual(p['mpn'], 'Different')
                self.assertEqual(p['minimum'], 10)
                for table in ('stock', 'movements', 'offers', 'attachments', 'lifecycle_events'):
                    self.assertEqual(
                        c.execute(
                            'SELECT COUNT(*) FROM ' + table + ' WHERE part_id=?', (new,)
                        ).fetchone()[0],
                        0,
                    )
                newbom = c.execute('SELECT id FROM boms WHERE assembly_id=?', (new,)).fetchone()[0]
                self.assertEqual(
                    tuple(
                        c.execute(
                            'SELECT part_id,quantity,refs FROM lines WHERE bom_id=?', (newbom,)
                        ).fetchone()
                    ),
                    (child, 2, 'R1,R2'),
                )
                copied = cad.mappings(c, new)[0]
                old = cad.mappings(c, self.source)[0]
                self.assertNotEqual(copied['id'], old['id'])
                self.assertEqual(copied['exclude_from_sim'], 1)
                self.assertEqual([copied[k] for k in cad.COLUMNS], [old[k] for k in cad.COLUMNS])
            self.act(action='line', bom_id=newbom, part_id=child, quantity=7)
            self.act(
                action='cad_save',
                part_id=new,
                id=copied['id'],
                label='Standard',
                symbol='Device:R',
                reference='R',
                value='20k',
            )
            with app.connect() as c:
                self.assertEqual(
                    c.execute('SELECT quantity FROM lines WHERE bom_id=?', (bid,)).fetchone()[0], 2
                )
                self.assertEqual(cad.mappings(c, self.source)[0]['value'], '10k')

    def test_permissions_prefix_and_atomic_rollback(self):
        with app.connect() as c:
            with self.assertRaises(PermissionError):
                app.mutate(
                    c,
                    dict(action='duplicate', source_id=self.source),
                    dict(self.user, role='viewer'),
                )
        with patch('app.cad.copy', side_effect=ValueError('Copy failed')):
            with self.assertRaises(ValueError):
                self.act(action='duplicate', source_id=self.source)
        with app.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM parts').fetchone()[0], 1)
            self.assertEqual(c.execute('SELECT next_number FROM part_prefixes').fetchone()[0], 1)
        self.act(action='prefix', code='CAP', description='Capacitors')
        with app.connect() as c:
            c.execute('UPDATE part_prefixes SET active=0 WHERE id=1')
        with self.assertRaises(ValueError):
            self.act(action='duplicate', source_id=self.source)
        new = self.act(action='duplicate', source_id=self.source, prefix_id=2)['id']
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT ipn FROM parts WHERE id=?', (new,)).fetchone()[0], 'CAP-000000-00'
            )


if __name__ == '__main__':
    unittest.main()
