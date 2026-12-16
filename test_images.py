import http.client
import unittest

import app
import test_api

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 32
JPEG = b'\xff\xd8\xff' + b'0' * 32


class ImageTests(unittest.TestCase):
    """Preview images on parts, and viewing files in the browser.

    Reuses the API test setup: an admin, a drafter called agent with an API
    token (self.call uses it), and an admin draft RES-000000-00.
    """

    setUp = test_api.ApiTokenTests.setUp
    tearDown = test_api.ApiTokenTests.tearDown
    act = test_api.ApiTokenTests.act
    call = test_api.ApiTokenTests.call

    def admin_token(self):
        return self.act(self.admin, action='token_create', scope='api', name='t', days=0)['token']

    def add(self, part, name, data, token=None):
        return self.call('POST', f'/api/image?part_id={part}&name={name}', raw=data, token=token)

    def get(self, path, token):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        conn.request('GET', path, headers={'Authorization': 'Bearer ' + token})
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r, data

    def stored(self):
        return sorted(f.name for f in (app.DATA / 'images').iterdir())

    def test_main_image_and_permissions(self):
        admin = self.admin_token()
        status, r = self.add(self.admin_part, 'top.png', PNG)
        self.assertEqual(status, 403)  # The agent did not create this draft.
        status, r = self.add(self.admin_part, 'notes.txt', b'hello', admin)
        self.assertEqual((status, r['error']), (400, 'Choose a PNG, JPEG or WebP image.'))
        self.add(self.admin_part, 'top.png', PNG, admin)
        bottom = self.add(self.admin_part, 'bottom.jpg', JPEG, admin)[1]
        listing = [(i['name'], i['main']) for i in bottom['part']['images']]
        self.assertEqual(listing, [('top.png', 1), ('bottom.jpg', 0)])
        r, data = self.get(f'/image/{bottom["id"]}', admin)
        self.assertEqual((r.status, r.getheader('Content-Type'), data), (200, 'image/jpeg', JPEG))

        r = self.call('POST', '/api/action', {'action': 'image_main', 'id': bottom['id']}, admin)[1]
        self.assertEqual([i['name'] for i in r['part']['images']], ['bottom.jpg', 'top.png'])
        r = self.call('POST', '/api/action', {'action': 'image_delete', 'id': bottom['id']}, admin)
        self.assertEqual([(i['name'], i['main']) for i in r[1]['part']['images']], [('top.png', 1)])
        self.assertEqual(len(self.stored()), 1)
        events = [e['event'] for e in r[1]['part']['history']][::-1]
        self.assertEqual(events[-4:], ['image_added', 'image_added', 'image_main', 'image_deleted'])

    def test_images_stay_editable_after_release_and_follow_revisions(self):
        part = self.call('POST', '/api/action', {'action': 'part', 'prefix_id': 1})[1]['id']
        self.assertEqual(self.add(part, 'top.png', PNG)[0], 200)  # The agent's own draft.
        self.act(self.admin, action='lifecycle', id=part, lifecycle='active')
        self.assertEqual(self.add(part, 'late.png', PNG)[0], 403)  # Drafters: drafts only.
        admin = self.admin_token()
        self.assertEqual(self.add(part, 'photo.jpg', JPEG, admin)[0], 200)

        revision = self.call('POST', '/api/action', {'action': 'revision', 'id': part}, admin)
        new = revision[1]['part']
        self.assertEqual(
            [(i['name'], i['main']) for i in new['images']], [('top.png', 1), ('photo.jpg', 0)]
        )
        self.assertEqual(len(self.stored()), 4)
        self.call('POST', '/api/action', {'action': 'delete_part', 'id': new['id']}, admin)
        self.assertEqual(len(self.stored()), 2)

    def test_notes_stay_editable_after_release(self):
        part = self.call('POST', '/api/action', {'action': 'part', 'prefix_id': 1})[1]['id']
        notes = {'action': 'notes', 'id': part, 'notes': 'Fit before the lid.'}
        self.assertEqual(self.call('POST', '/api/action', notes)[0], 200)  # The agent's own draft.
        self.act(self.admin, action='lifecycle', id=part, lifecycle='active')
        self.assertEqual(self.call('POST', '/api/action', notes)[0], 403)  # Drafters: drafts only.
        admin = self.admin_token()
        r = self.call('POST', '/api/action', {**notes, 'notes': 'Torque to 0.5 Nm.'}, admin)[1]
        self.assertEqual(r['part']['notes'], 'Torque to 0.5 Nm.')
        self.assertTrue(r['part']['allowed']['notes'])
        self.assertEqual(
            r['part']['history'][0]['details']['changes'],
            {'notes': ['Fit before the lid.', 'Torque to 0.5 Nm.']},
        )
        # The rest of the specification stays locked.
        spec = {'action': 'part', 'id': part, 'description': 'Changed'}
        self.assertEqual(self.call('POST', '/api/action', spec, admin)[0], 400)

    def test_viewable_files_open_in_the_browser(self):
        upload = f'/api/upload?part_id={self.admin_part}&name=%s'
        admin = self.admin_token()
        pdf = self.call('POST', upload % 'spec.pdf', raw=b'%PDF-1.7 x', token=admin)[1]['id']
        fake = self.call('POST', upload % 'evil.pdf', raw=b'<script>x</script>', token=admin)[1][
            'id'
        ]
        r, _ = self.get(f'/attachment/{pdf}/view', admin)
        self.assertEqual(r.getheader('Content-Type'), 'application/pdf')
        self.assertTrue(r.getheader('Content-Disposition').startswith('inline;'))
        r, _ = self.get(f'/attachment/{pdf}', admin)
        self.assertTrue(r.getheader('Content-Disposition').startswith('attachment;'))
        r, _ = self.get(f'/attachment/{fake}/view', admin)
        self.assertEqual(r.getheader('Content-Type'), 'application/octet-stream')
        self.assertTrue(r.getheader('Content-Disposition').startswith('attachment;'))
        self.assertEqual(self.get(f'/attachment/{pdf}/other', admin)[0].status, 404)

    def test_schema_14_upgrade_adds_images(self):
        with app.connect() as c:
            c.execute('DROP TABLE images')
            c.execute('DROP TABLE categories')
            c.execute('PRAGMA user_version=14')
        app.init()
        with app.connect() as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 17)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM images').fetchone()[0], 0)

    def test_schema_15_upgrade_allows_new_file_types(self):
        upload = f'/api/upload?part_id={self.admin_part}&name=board.step&kind=%s'
        admin = self.admin_token()
        file_id = self.call('POST', upload % 'drawing', raw=b'ISO-10303-21;', token=admin)[1]['id']
        with app.connect() as c:
            # The schema 15 table, whose CHECK did not allow the 3D model types.
            c.execute('ALTER TABLE attachments RENAME TO attachments_old')
            c.execute(
                'CREATE TABLE attachments (id INTEGER PRIMARY KEY, '
                'part_id INTEGER REFERENCES parts(id), name TEXT NOT NULL, '
                'stored TEXT UNIQUE NOT NULL, deleted TEXT, '
                'deleted_by INTEGER REFERENCES users(id), kind TEXT NOT NULL DEFAULT '
                "'' CHECK(kind IN ('','datasheet','schematic','gerbers','position','drawing')))"
            )
            c.execute('INSERT INTO attachments SELECT * FROM attachments_old')
            c.execute('DROP TABLE attachments_old')
            c.execute('DROP TABLE categories')
            c.execute('PRAGMA user_version=15')
        app.init()
        with app.connect() as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 17)
        for kind in ('model', 'fabrication'):
            action = {'action': 'attachment_kind', 'id': file_id, 'kind': kind}
            self.assertEqual(self.call('POST', '/api/action', action, admin)[0], 200)
        self.assertEqual(self.call('POST', upload % 'model', raw=b'x', token=admin)[0], 200)
        self.assertEqual(self.call('POST', upload % 'video', raw=b'x', token=admin)[0], 400)


if __name__ == '__main__':
    unittest.main()
