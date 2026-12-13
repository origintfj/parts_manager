import hashlib
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

import app
import cad
import permissions
import sessions


class CadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.user = dict(c.execute('SELECT * FROM users').fetchone())
            c.execute(
                "INSERT INTO users(username,password_hash,role) VALUES ('reader',?,'viewer')",
                (self.user['password_hash'],),
            )
            self.reader = dict(c.execute("SELECT * FROM users WHERE username='reader'").fetchone())
        self.act(action='prefix', code='RES', description='Resistors')
        self.part = self.act(
            action='part',
            prefix_id=1,
            mpn='MPN123',
            manufacturer='Example',
            description='10k resistor',
        )['id']

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, user=None, **d):
        with app.connect() as c:
            return app.mutate(c, d, user or self.user)

    def mapping(self, **changes):
        data = dict(
            action='cad_save',
            part_id=self.part,
            label='Standard',
            symbol='Device:R',
            footprint='Resistor_SMD:R_0603_1608Metric',
            value='10k',
            reference='R',
            is_default=True,
        )
        return self.act(**{**data, **changes})

    def test_revision_lock_defaults_and_stable_ids(self):
        first = self.mapping()['id']
        second = self.mapping(label='Alternative')['id']
        with app.connect() as c:
            rows = cad.mappings(c, self.part)
            self.assertEqual([r['id'] for r in rows], [second, first])
            self.assertEqual(sum(r['is_default'] for r in rows), 1)
        with self.assertRaises(ValueError):
            self.mapping(label='Bad', symbol='R')
        with self.assertRaises(ValueError):
            self.mapping(label='Bad', enabled=False)
        with self.assertRaises(PermissionError):
            self.act(user=self.reader, action='cad_remove', part_id=self.part, id=first)
        self.act(action='lifecycle', id=self.part, lifecycle='active')
        with self.assertRaises(ValueError):
            self.mapping(id=first, symbol='Device:R_Small')
        with self.assertRaises(ValueError):
            self.act(action='cad_remove', part_id=self.part, id=first)
        new = self.act(action='revision', id=self.part)['id']
        with app.connect() as c:
            old = cad.mappings(c, self.part)
            copied = cad.mappings(c, new)
            self.assertEqual(
                [[r[k] for k in cad.COLUMNS] for r in old],
                [[r[k] for k in cad.COLUMNS] for r in copied],
            )
            self.assertTrue(set(r['id'] for r in old).isdisjoint(r['id'] for r in copied))
        self.mapping(id=copied[0]['id'], part_id=new, label='Alternative', value='20k')
        with app.connect() as c:
            self.assertEqual(cad.mappings(c, self.part)[0]['value'], '10k')
        self.act(action='cad_remove', part_id=new, id=copied[0]['id'])
        newer = self.mapping(part_id=new, label='New')['id']
        self.assertGreater(newer, max(r['id'] for r in copied))
        app.init()
        with app.connect() as c:
            self.assertGreaterEqual(c.execute('PRAGMA user_version').fetchone()[0], 7)

    def test_released_mappings_keep_design_fields_locked(self):
        mid = self.mapping(exclude_from_sim=True, datasheet='https://example.com/a.pdf')['id']
        with app.connect() as c:
            c.execute(
                "INSERT INTO users(username,password_hash,role) VALUES ('drafter',?,'drafter')",
                (self.user['password_hash'],),
            )
            drafter = dict(c.execute("SELECT * FROM users WHERE username='drafter'").fetchone())
        self.act(action='lifecycle', id=self.part, lifecycle='active')
        # Staff may change display and convenience fields; fields left out keep their values.
        self.act(
            action='cad_save',
            part_id=self.part,
            id=mid,
            value='10k 1%',
            datasheet='https://example.com/b.pdf',
            exclude_from_sim=False,
            is_default=True,
        )
        with app.connect() as c:
            row = cad.mappings(c, self.part)[0]
            self.assertEqual(
                (row['value'], row['datasheet'], row['exclude_from_sim'], row['symbol']),
                ('10k 1%', 'https://example.com/b.pdf', 0, 'Device:R'),
            )
            entry = c.execute(
                "SELECT details FROM part_history WHERE part_id=? AND event='cad_changed' "
                'ORDER BY id DESC',
                (self.part,),
            ).fetchone()
            self.assertIn('exclude_from_sim', json.loads(entry['details'])['changes'])
        for locked in (
            dict(symbol='Device:R_Small'),
            dict(footprint='Resistor_SMD:R_0402_1005Metric'),
            dict(label='Renamed'),
            dict(reference='RN'),
        ):
            with self.assertRaises(ValueError):
                self.act(action='cad_save', part_id=self.part, id=mid, **locked)
        # No new or removed mappings, and only staff may change released mappings.
        with self.assertRaises(ValueError):
            self.mapping(label='Alternative')
        with self.assertRaises(ValueError):
            self.act(action='cad_remove', part_id=self.part, id=mid)
        with self.assertRaises((ValueError, PermissionError)):
            self.act(user=drafter, action='cad_save', part_id=self.part, id=mid, value='x')
        with self.assertRaises(PermissionError):
            self.act(user=self.reader, action='cad_save', part_id=self.part, id=mid, value='x')
        with app.connect() as c:
            part = c.execute('SELECT * FROM parts WHERE id=?', (self.part,)).fetchone()
            self.assertTrue(permissions.allowed(self.user, part)['cad_details'])
            self.assertFalse(permissions.allowed(drafter, part)['cad_details'])
            self.assertEqual(cad.mappings(c, self.part)[0]['value'], '10k 1%')

    def test_tokens_and_lifecycle_filtering(self):
        mid = self.mapping()['id']
        plain = self.act(action='token_create', name='Production', days=1)
        drafts = self.act(
            user=self.reader, action='token_create', name='Drafts', include_drafts=True
        )
        with app.connect() as c:
            token = cad.authenticate(c, 'Token ' + plain['token'])
            dt = cad.authenticate(c, 'Token ' + drafts['token'])
            self.assertEqual(
                token['token_hash'], hashlib.sha256(plain['token'].encode()).hexdigest()
            )
            self.assertNotIn('token_hash', cad.tokens(c, self.user)[0])
            self.assertEqual(cad.response(c, '/kicad-api/v1/categories.json', token), (200, []))
            self.assertEqual(cad.response(c, f'/kicad-api/v1/parts/{mid}.json', token)[0], 404)
            status, parts = cad.response(c, '/kicad-api/v1/parts/category/1.json', dt)
            self.assertEqual(len(parts), 1)
            self.assertEqual(parts[0]['fields']['Internal Part Number']['value'], 'RES-000000-00')
            self.assertEqual(parts[0]['symbolIdStr'], 'Device:R')
            self.assertEqual(parts[0]['fields']['value']['value'], '10k')
            self.assertEqual(cad.response(c, '/kicad-api/v1/categories.json', dt)[1][0]['id'], '1')
        self.act(action='lifecycle', id=self.part, lifecycle='active')
        with app.connect() as c:
            self.assertEqual(
                len(cad.response(c, '/kicad-api/v1/parts/category/1.json', token)[1]), 1
            )
        self.act(action='lifecycle', id=self.part, lifecycle='obsolete')
        with app.connect() as c:
            self.assertEqual(cad.response(c, '/kicad-api/v1/parts/category/1.json', token)[1], [])
            self.assertEqual(cad.response(c, f'/kicad-api/v1/parts/{mid}.json', token)[0], 200)
            c.execute('UPDATE users SET active=0 WHERE id=?', (self.reader['id'],))
            self.assertIsNone(cad.authenticate(c, 'Token ' + drafts['token']))
        with self.assertRaises(ValueError):
            self.act(user=self.reader, action='token_revoke', id=plain['id'])
        self.act(action='token_revoke', id=plain['id'])
        with app.connect() as c:
            self.assertIsNone(cad.authenticate(c, 'Token ' + plain['token']))
        exp = self.act(action='token_create', name='Expiry')['token']
        with app.connect() as c:
            c.execute('UPDATE api_tokens SET expires=?', (int(time.time()) - 1,))
            self.assertIsNone(cad.authenticate(c, 'Token ' + exp))

    def test_exclude_from_bom_defaults_from_prefix(self):
        self.act(action='prefix', code='MEC', description='Mechanical', exclude_from_bom='1')
        with app.connect() as c:
            prefixes = {p['code']: p['exclude_from_bom'] for p in app.catalogue.prefixes(c)}
        self.assertEqual(prefixes, {'MEC': 1, 'RES': 0})
        hole = self.act(action='part', prefix_id=2, description='Mounting hole')['id']
        included = self.act(action='part', prefix_id=2, description='Bracket', exclude_from_bom=0)
        mid = self.mapping(part_id=hole)['id']
        with app.connect() as c:
            flags = dict(c.execute('SELECT id,exclude_from_bom FROM parts').fetchall())
            row = c.execute(cad.SELECT + ' WHERE m.id=?', (mid,)).fetchone()
            self.assertEqual(cad.payload(row)['exclude_from_bom'], 'True')
        self.assertEqual((flags[self.part], flags[hole], flags[included['id']]), (0, 1, 0))
        # Changing it is an ordinary, logged edit, and copies keep it.
        self.act(action='part', id=self.part, exclude_from_bom='1')
        new = self.act(action='revision', id=self.part)['id']
        copy = self.act(action='duplicate', source_id=self.part)['id']
        with app.connect() as c:
            edit = app.history.entries(c, self.part)[0]
            self.assertEqual(edit['details']['changes'], {'exclude_from_bom': [0, 1]})
            for part in (new, copy):
                self.assertEqual(app.lifecycle.part(c, part)['exclude_from_bom'], 1)
        self.act(action='prefix', id=2, code='MEC', description='Mechanical', exclude_from_bom='0')
        later = self.act(action='part', prefix_id=2, description='Standoff')['id']
        with app.connect() as c:
            self.assertEqual(app.lifecycle.part(c, later)['exclude_from_bom'], 0)

    def test_exclude_from_bom_upgrade_includes_existing_parts(self):
        with app.connect() as c:
            for table in ('parts', 'part_prefixes'):
                c.execute(f'ALTER TABLE {table} DROP COLUMN exclude_from_bom')
            c.execute('PRAGMA user_version=10')
        app.init()
        with app.connect() as c:
            self.assertGreaterEqual(c.execute('PRAGMA user_version').fetchone()[0], 11)
            for table in ('parts', 'part_prefixes'):
                rows = c.execute(f'SELECT exclude_from_bom FROM {table}').fetchall()
                self.assertEqual([r[0] for r in rows], [0])

    def test_reference_and_value_are_the_visible_fields(self):
        mid = self.mapping()['id']
        with app.connect() as c:
            row = c.execute(cad.SELECT + ' WHERE m.id=?', (mid,)).fetchone()
            fields = cad.payload(row)['fields']
        shown = {k for k, f in fields.items() if f['visible'] == 'True'}
        self.assertEqual(shown, {'reference', 'value'})

    def test_simulation_option_and_permanent_tokens(self):
        mid = self.mapping()['id']
        with app.connect() as c:
            row = c.execute(cad.SELECT + ' WHERE m.id=?', (mid,)).fetchone()
            self.assertEqual(cad.payload(row)['exclude_from_sim'], 'False')
        self.mapping(id=mid, exclude_from_sim=True)
        new = self.act(action='revision', id=self.part)['id']
        with app.connect() as c:
            self.assertEqual(cad.mappings(c, new)[0]['exclude_from_sim'], 1)
            row = c.execute(cad.SELECT + ' WHERE m.id=?', (mid,)).fetchone()
            self.assertEqual(cad.payload(row)['exclude_from_sim'], 'True')
        permanent = self.act(action='token_create', name='Permanent', days='0')
        with app.connect() as c:
            token = cad.authenticate(c, 'Token ' + permanent['token'])
            self.assertEqual(token['expires'], 0)
        for days in (-1, 3651, '1.5'):
            with self.assertRaises(ValueError):
                self.act(action='token_create', name='Invalid', days=days)
        self.act(action='token_revoke', id=permanent['id'])
        with app.connect() as c:
            self.assertIsNone(cad.authenticate(c, 'Token ' + permanent['token']))

    def test_http_auth_isolation_and_viewer_access(self):
        self.mapping()
        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def req(path, body=None, headers=None):
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
            connection.request(
                'POST' if body is not None else 'GET',
                path,
                json.dumps(body) if body is not None else None,
                headers or {},
            )
            r = connection.getresponse()
            result = (r.status, r.read())
            connection.close()
            return result

        try:
            with app.connect() as c:
                cookie = sessions.cookie(
                    sessions.login(c, 'reader', 'test-password-12345', '')
                ).split(';')[0]
            browser = {'Cookie': cookie, 'Content-Type': 'application/json', 'X-Parts-Request': '1'}
            status, body = req(
                '/api/action',
                {'action': 'token_create', 'name': 'Reader', 'include_drafts': True},
                browser,
            )
            self.assertEqual(status, 200)
            token = json.loads(body)['token']
            auth = {'Authorization': 'Token ' + token}
            self.assertEqual(req('/kicad-api/v1/', headers=auth)[0], 200)
            self.assertEqual(req('/kicad-api/v1/', headers=browser)[0], 401)
            self.assertEqual(
                req('/kicad-api/v1/', headers={'Authorization': 'Token wrong'})[0], 401
            )
            self.assertEqual(req('/api/state', headers=auth)[0], 401)
            self.assertEqual(req('/api/action', {'action': 'part'}, auth)[0], 401)
            self.assertEqual(req('/kicad-api/v1/', {}, auth)[0], 405)
            self.assertEqual(
                req(
                    '/api/action', {'action': 'cad_remove', 'part_id': self.part, 'id': 1}, browser
                )[0],
                403,
            )
            self.assertEqual(req('/api/cad?part_id=1', headers=browser)[0], 200)
            self.assertEqual(req('/api/tokens', headers=browser)[0], 200)
            self.assertEqual(req('/kicad-api/v1/parts/category/1.json', headers=auth)[0], 200)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == '__main__':
    unittest.main()
