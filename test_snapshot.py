import io
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

import app
import test_api


class SnapshotTests(unittest.TestCase):
    """Administrators download the whole data folder as a zip to restore from (app.write_snapshot).

    Reuses the API test setup: an admin, a drafter called agent whose token self.call
    uses by default, and an admin draft RES-000000-00.
    """

    setUp = test_api.ApiTokenTests.setUp
    tearDown = test_api.ApiTokenTests.tearDown
    act = test_api.ApiTokenTests.act
    call = test_api.ApiTokenTests.call

    def test_only_administrators_download(self):
        status, r = self.call('GET', '/snapshot.zip')
        self.assertEqual((status, r['error']), (403, 'Administrator access required.'))

    def test_snapshot_restores_the_data_folder(self):
        token = self.act(self.admin, action='token_create', scope='api', name='Backup', days=0)
        self.token = token['token']
        status, r = self.call(
            'POST', f'/api/upload?part_id={self.admin_part}&name=a.pdf', raw=b'PDF'
        )
        self.assertEqual(status, 200, r)
        status, data = self.call('GET', '/snapshot.zip')
        self.assertEqual(status, 200, data)
        with tempfile.TemporaryDirectory() as tmp:
            zipfile.ZipFile(io.BytesIO(data)).extractall(tmp)
            restored = Path(tmp) / 'data'
            self.assertEqual(
                sorted(p.name for p in restored.iterdir()),
                ['attachments', 'branding', 'images', 'parts.sqlite3'],
            )
            # The live database is in WAL mode; the copy holds every change on its own.
            with sqlite3.connect(restored / 'parts.sqlite3') as c:
                self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
                stored = c.execute('SELECT stored FROM attachments').fetchone()[0]
            self.assertEqual((restored / 'attachments' / stored).read_bytes(), b'PDF')
            # Started on the restored folder, the app sees the same parts.
            app.DATA = restored
            app.init()
            with app.connect() as c:
                self.assertEqual(
                    c.execute('SELECT description FROM parts').fetchone()[0], '10k resistor'
                )
            app.DATA = Path(self.tmp.name)


if __name__ == '__main__':
    unittest.main()
