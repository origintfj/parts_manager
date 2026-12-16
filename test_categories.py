import contextlib
import io
import os
import sqlite3
import sys
import unittest
from pathlib import Path

import app
import test_api

sys.path.insert(0, str(Path(__file__).parent / 'scripts'))
import categories  # noqa: E402  (scripts/categories.py)


class CategoryTests(unittest.TestCase):
    """Categories belong to prefixes, are managed by administrators, and are chosen from
    that list (locked like the rest of the specification on release).

    Reuses the API test setup: an admin, a drafter called agent with an API token, a RES
    prefix and an admin draft RES-000000-00.
    """

    setUp = test_api.ApiTokenTests.setUp
    tearDown = test_api.ApiTokenTests.tearDown
    act = test_api.ApiTokenTests.act
    call = test_api.ApiTokenTests.call

    def category(self, **d):
        return self.act(self.admin, action='category', **d)

    def part(self, part_id):
        with app.connect() as c:
            return dict(c.execute('SELECT * FROM parts WHERE id=?', (part_id,)).fetchone())

    def test_administrators_manage_each_prefixes_categories(self):
        self.act(self.admin, action='prefix', code='CAP', description='Capacitors')
        self.category(prefix_id=1, name='Chip resistor')
        self.category(prefix_id=2, name='Chip resistor')  # The same name on another prefix.
        with self.assertRaises(sqlite3.IntegrityError):
            self.category(prefix_id=1, name='chip RESISTOR')
        with self.assertRaises(PermissionError):
            self.act(self.agent, action='category', prefix_id=1, name='Array')
        listing = self.call('GET', '/api/prefixes')[1]
        self.assertEqual([c['name'] for c in listing[1]['categories']], ['Chip resistor'])

        # Unused: can be renamed and deleted. In use: only deactivated.
        self.category(id=1, prefix_id=1, name='Thick film')
        self.act(self.admin, action='part', id=self.admin_part, category='Thick film')
        for change in ({'name': 'Thin film'}, {'prefix_id': 2}):
            with self.assertRaisesRegex(ValueError, 'cannot be renamed'):
                self.category(**{'id': 1, 'prefix_id': 1, 'name': 'Thick film', **change})
        with self.assertRaisesRegex(ValueError, 'Deactivate it'):
            self.act(self.admin, action='remove_category', id=1)
        self.category(id=1, prefix_id=1, name='Thick film', active=0)
        self.act(self.admin, action='remove_category', id=2)

    def test_parts_choose_from_their_prefixes_categories(self):
        self.act(self.admin, action='prefix', code='CAP', description='Capacitors')
        self.category(prefix_id=1, name='Chip resistor')
        self.category(prefix_id=2, name='Ceramic')
        edit = {'action': 'part', 'id': self.admin_part}
        with self.assertRaisesRegex(ValueError, 'not a category of RES'):
            self.act(self.admin, **edit, category='Ceramic')
        self.act(self.admin, **edit, category='chip resistor')
        self.assertEqual(self.part(self.admin_part)['category'], 'Chip resistor')

        # A deactivated category stays on the parts that have it, but no other part gets it.
        self.category(id=1, prefix_id=1, name='Chip resistor', active=0)
        self.act(self.admin, **edit, description='Still chip')
        other = self.act(self.admin, action='part', prefix_id=1)['id']
        with self.assertRaises(ValueError):
            self.act(self.admin, action='part', id=other, category='Chip resistor')

        # A duplicate under another prefix leaves the category behind.
        copy = self.act(self.admin, action='duplicate', source_id=self.admin_part, prefix_id=2)
        self.assertEqual(self.part(copy['id'])['category'], '')

    def test_released_categories_are_locked_except_for_super_administrators(self):
        self.category(prefix_id=1, name='Chip resistor')
        self.act(self.admin, action='lifecycle', id=self.admin_part, lifecycle='active')
        edit = {'action': 'part', 'id': self.admin_part, 'category': 'Chip resistor'}
        with self.assertRaisesRegex(ValueError, 'locked'):
            self.act(self.admin, **edit)
        with app.connect() as c:
            app.accounts.make_superadmin(c, 'admin')
            self.admin = dict(c.execute("SELECT * FROM users WHERE username='admin'").fetchone())
        self.act(self.admin, **edit)
        self.assertEqual(self.part(self.admin_part)['category'], 'Chip resistor')

    def test_schema_16_upgrade_keeps_existing_categories(self):
        with app.connect() as c:
            c.execute("UPDATE parts SET category='Legacy' WHERE id=?", (self.admin_part,))
            c.execute('DROP TABLE categories')
            c.execute('PRAGMA user_version=16')
        app.init()
        with app.connect() as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 17)
            rows = c.execute('SELECT prefix_id,name,active FROM categories').fetchall()
        self.assertEqual([tuple(r) for r in rows], [(1, 'Legacy', 1)])

    def test_script_seeds_suggests_and_applies(self):
        with app.connect() as c:
            app.accounts.make_superadmin(c, 'admin')
            self.admin = dict(c.execute("SELECT * FROM users WHERE username='admin'").fetchone())
        token = self.act(self.admin, action='token_create', scope='api', name='t', days=0)['token']
        self.act(self.admin, action='lifecycle', id=self.admin_part, lifecycle='active')
        os.environ['PARTS_URL'] = f'http://127.0.0.1:{self.server.server_port}'
        os.environ['PARTS_TOKEN'] = token
        self.addCleanup(os.environ.pop, 'PARTS_URL')
        self.addCleanup(os.environ.pop, 'PARTS_TOKEN')

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            categories.seed(False)
        self.assertIn('Would add category RES · Chip resistor', out.getvalue())
        self.assertEqual(self.call('GET', '/api/prefixes')[1][0]['categories'], [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            categories.suggest()
        self.assertIn('RES-000000-00,active,10k resistor,,Chip resistor', out.getvalue())
        path = Path(app.DATA) / 'categories.csv'
        path.write_text(out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            categories.apply_file(path, False)
        self.assertEqual(self.part(self.admin_part)['category'], '')  # A dry run.
        with contextlib.redirect_stdout(io.StringIO()):
            categories.apply_file(path, True)
        self.assertEqual(self.part(self.admin_part)['category'], 'Chip resistor')


if __name__ == '__main__':
    unittest.main()
