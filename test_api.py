import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

import app


class ApiTokenTests(unittest.TestCase):
    """The token-based HTTP API that scripts and AI agents use (see docs/api.md)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.admin = dict(c.execute('SELECT * FROM users').fetchone())
        self.act(self.admin, action='prefix', code='RES', description='Resistors')
        self.act(
            self.admin,
            action='user',
            username='agent',
            role='drafter',
            password='a-long-password-1',
        )
        with app.connect() as c:
            self.agent = dict(c.execute("SELECT * FROM users WHERE username='agent'").fetchone())
        self.token = self.act(self.agent, action='token_create', scope='api', name='Agent', days=0)[
            'token'
        ]
        self.admin_part = self.act(
            self.admin, action='part', prefix_id=1, description='10k resistor', mpn='RC0603-10K'
        )['id']
        self.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def act(self, user, **d):
        with app.connect() as c:
            return app.mutate(c, d, user)

    def call(self, method, path, body=None, token=None, headers=None, raw=None):
        h = {'Authorization': 'Bearer ' + (token or self.token), **(headers or {})}
        if body is not None:
            raw = json.dumps(body)
            h['Content-Type'] = 'application/json'
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        conn.request(method, path, raw, h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, data

    def test_me_and_prefixes(self):
        status, me = self.call('GET', '/api/me')
        self.assertEqual(status, 200)
        self.assertEqual(me['username'], 'agent')
        self.assertEqual(me['role'], 'drafter')
        self.assertEqual(me['permissions']['change_parts'], 'own_or_open_drafts')
        self.assertFalse(me['permissions']['adjust_stock'])
        self.assertFalse(me['permissions']['change_lifecycle'])
        self.assertEqual(me['authenticated_with'], 'api_token')
        self.assertEqual(self.call('GET', '/api/prefixes')[1][0]['code'], 'RES')

    def test_create_part_without_browser_headers_returns_full_part(self):
        status, r = self.call(
            'POST', '/api/action', {'action': 'part', 'prefix_id': 1, 'description': 'Agent part'}
        )
        self.assertEqual(status, 200)
        part = r['part']
        self.assertEqual(part['ipn'], 'RES-000001-00')
        self.assertEqual(part['lifecycle'], 'draft')
        self.assertEqual(part['created_by_name'], 'agent')
        self.assertTrue(part['can_change'])
        # Follow-up actions also return the updated part.
        status, r = self.call(
            'POST',
            '/api/action',
            {
                'action': 'offer',
                'part_id': part['id'],
                'supplier': 'LCSC',
                'sku': 'C1',
                'currency': 'GBP',
            },
        )
        self.assertEqual(r['part']['offers'][0]['sku'], 'C1')
        status, r = self.call(
            'POST', '/api/action', {'action': 'remove_offer', 'id': r['part']['offers'][0]['id']}
        )
        self.assertEqual(r['part']['offers'], [])

    def test_partial_updates_keep_other_fields(self):
        part = self.call(
            'POST',
            '/api/action',
            {'action': 'part', 'prefix_id': 1, 'description': 'Old', 'mpn': 'X1', 'minimum': 5},
        )[1]['part']
        r = self.call(
            'POST', '/api/action', {'action': 'part', 'id': part['id'], 'description': 'New'}
        )[1]
        self.assertEqual(
            (r['part']['description'], r['part']['mpn'], r['part']['minimum']), ('New', 'X1', 5)
        )
        m = {
            'action': 'cad_save',
            'part_id': part['id'],
            'label': 'Main',
            'symbol': 'Device:R',
            'reference': 'R',
            'value': '10k',
        }
        mapping = self.call('POST', '/api/action', m)[1]['part']['cad_mappings'][0]
        r = self.call(
            'POST',
            '/api/action',
            {'action': 'cad_save', 'part_id': part['id'], 'id': mapping['id'], 'value': '22k'},
        )[1]
        updated = r['part']['cad_mappings'][0]
        self.assertEqual(
            (updated['value'], updated['symbol'], updated['reference']), ('22k', 'Device:R', 'R')
        )

    def test_search_and_detail_by_part_number(self):
        self.call('POST', '/api/action', {'action': 'part', 'prefix_id': 1, 'description': 'Mine'})
        status, found = self.call('GET', '/api/parts?search=rc0603%2010k')
        self.assertEqual((status, found['total']), (200, 1))
        self.assertEqual(found['parts'][0]['ipn'], 'RES-000000-00')
        self.assertFalse(found['parts'][0]['can_change'])
        self.assertEqual(self.call('GET', '/api/parts?mine=1')[1]['total'], 1)
        self.assertEqual(self.call('GET', '/api/parts?lifecycle=active')[1]['total'], 0)
        self.assertEqual(self.call('GET', '/api/parts?prefix=res&limit=1')[1]['total'], 2)
        self.assertEqual(len(self.call('GET', '/api/parts?limit=1')[1]['parts']), 1)
        self.assertEqual(self.call('GET', '/api/parts?lifecycle=nope')[0], 400)
        status, part = self.call('GET', '/api/parts/res-000000-00')
        self.assertEqual((status, part['id']), (200, self.admin_part))
        for key in (
            'stock',
            'offers',
            'attachments',
            'bom',
            'cad_mappings',
            'used_in',
            'revisions',
        ):
            self.assertIn(key, part)
        self.assertEqual(
            self.call('GET', f'/api/parts/{self.admin_part}')[1]['ipn'], 'RES-000000-00'
        )
        self.assertEqual(self.call('GET', '/api/parts/RES-999999-00')[0], 400)

    def test_role_rules_apply_to_tokens(self):
        status, r = self.call(
            'POST', '/api/action', {'action': 'part', 'id': self.admin_part, 'description': 'x'}
        )
        self.assertEqual(status, 403)
        self.assertIn('only change their own drafts', r['error'])
        mine = self.call(
            'POST', '/api/action', {'action': 'part', 'prefix_id': 1, 'description': 'Mine'}
        )[1]
        status, r = self.call(
            'POST', '/api/action', {'action': 'lifecycle', 'id': mine['id'], 'lifecycle': 'active'}
        )
        self.assertEqual(status, 403)

    def test_bom_workflow_and_upload_by_part_number(self):
        parent = self.call(
            'POST', '/api/action', {'action': 'part', 'prefix_id': 1, 'description': 'Board'}
        )[1]
        bom = self.call('POST', '/api/action', {'action': 'assembly_bom', 'id': parent['id']})[1]
        status, r = self.call(
            'POST',
            '/api/action',
            {
                'action': 'line',
                'bom_id': bom['id'],
                'part_id': self.admin_part,
                'quantity': 4,
                'refs': 'R1-R4',
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(r['part']['bom']['lines'][0]['ipn'], 'RES-000000-00')
        ipn = parent['part']['ipn']
        status, r = self.call('POST', f'/api/upload?part_id={ipn}&name=spec.pdf', raw=b'%PDF')
        self.assertEqual(status, 200)
        download = r['part']['attachments'][0]['download_url']
        self.assertEqual(self.call('GET', download), (200, b'%PDF'))
        used = self.call('GET', '/api/parts/RES-000000-00')[1]['used_in']
        self.assertEqual(used[0]['ipn'], ipn)

    def test_token_cannot_manage_tokens_or_password(self):
        for d in (
            {'action': 'token_create', 'scope': 'api', 'name': 'x'},
            {
                'action': 'password',
                'current_password': 'a-long-password-1',
                'password': 'another-pass-123',
            },
        ):
            self.assertEqual(self.call('POST', '/api/action', d)[0], 403)

    def test_invalid_revoked_disabled_and_wrong_scope_tokens(self):
        self.assertEqual(self.call('GET', '/api/me')[0], 200)
        self.assertEqual(self.call('GET', '/api/me', token='nope')[0], 401)
        kicad = self.act(self.agent, action='token_create', name='KiCad', days=0)['token']
        self.assertEqual(self.call('GET', '/api/me', token=kicad)[0], 401)
        status, _ = self.call(
            'GET', '/kicad-api/v1/categories.json', headers={'Authorization': 'Token ' + self.token}
        )
        self.assertEqual(status, 401)
        with app.connect() as c:
            c.execute('UPDATE users SET active=0 WHERE id=?', (self.agent['id'],))
        self.assertEqual(self.call('GET', '/api/me')[0], 401)
        with app.connect() as c:
            c.execute('UPDATE users SET active=1 WHERE id=?', (self.agent['id'],))
            token_id = c.execute("SELECT id FROM api_tokens WHERE scope='api'").fetchone()[0]
            self.assertIsNotNone(
                c.execute('SELECT last_used FROM api_tokens WHERE id=?', (token_id,)).fetchone()[0]
            )
        self.act(self.agent, action='token_revoke', id=token_id)
        self.assertEqual(self.call('GET', '/api/me')[0], 401)

    def test_token_lists_are_separate(self):
        self.act(self.agent, action='token_create', name='KiCad', days=0)
        with app.connect() as c:
            import cad

            self.assertEqual([t['name'] for t in cad.tokens(c, self.agent)], ['KiCad'])
            self.assertEqual([t['name'] for t in cad.tokens(c, self.agent, 'api')], ['Agent'])


if __name__ == '__main__':
    unittest.main()
