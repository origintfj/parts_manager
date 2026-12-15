import csv
import http.client
import io
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

import app
import exports
import parts

JLC = (Path(__file__).parent / 'cem_scripts' / 'jlcpcb.star').read_text()
POSITIONS = """Ref,Val,Package,PosX,PosY,Rot,Side
"R1","10k","R_0603_1608Metric",10.000000,-20.000000,0.000000,top
"R2","10k","R_0603_1608Metric",12.500000,-20.000000,90.000000,top
"U1","AMS1117","SOT-223-3_TabPin2",30.000000,-40.000000,270.000000,top
"D1","LED","SM1210RGB",50.000000,-60.000000,90.000000,bottom
"TP1","TestPoint","TestPoint_Pad_D1.0mm",5.000000,-5.000000,0.000000,top
"""


def gerbers():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as z:
        z.writestr('board-F_Cu.gtl', 'G04 top copper*')
        z.writestr('board-Edge_Cuts.gm1', 'G04 outline*')
    return buffer.getvalue()


class ExportTests(unittest.TestCase):
    """CEMs, supplier entries with placement corrections, and CEM exports (see docs/exports.md)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.USER = 'admin'
        app.PASSWORD = 'test-password-12345'
        app.init()
        with app.connect() as c:
            self.admin = dict(c.execute('SELECT * FROM users').fetchone())
        for code, description in [('RES', 'Resistors'), ('SIC', 'ICs'), ('LED', 'LEDs')]:
            self.act(action='prefix', code=code, description=description)
        self.act(action='prefix', code='PCA', description='Assemblies')
        self.users = {}
        for role in ('editor', 'drafter', 'viewer'):
            self.act(action='user', username=role, role=role, password='a-long-password-1')
            with app.connect() as c:
                self.users[role] = dict(
                    c.execute('SELECT * FROM users WHERE username=?', (role,)).fetchone()
                )
        self.res = self.part(1, '10k resistor', 'parts:R_0603_1608Metric', '10k')
        self.ic = self.part(2, '3.3 V regulator', 'parts:SOT-223-3_TabPin2', 'AMS1117-3.3')
        self.led = self.part(3, 'RGB LED', 'parts:SM1210RGB', '')
        self.jlc = self.act(action='cem', name='JLCPCB', notes='Assembly')['id']
        self.act(action='cem_script', cem_id=self.jlc, source=JLC)
        self.offer(self.res, 'C25804')
        self.offer(self.ic, 'C6186', rot_offset='180')
        self.offer(self.led, 'C2843785', rot_offset='90', x_offset='0.5')
        self.pca = self.act(action='part', prefix_id=4, description='Controller board')['id']
        bom = self.act(action='assembly_bom', id=self.pca)['id']
        for part, quantity, refs in [
            (self.res, 2, 'R1,R2'),
            (self.ic, 1, 'U1'),
            (self.led, 1, 'D1'),
        ]:
            self.act(action='line', bom_id=bom, part_id=part, quantity=quantity, refs=refs)
        self.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.tokens = {}
        self.position = self.upload(self.pca, 'board-pos.csv', POSITIONS.encode(), 'position')
        self.gerbers = self.upload(self.pca, 'board-gerbers.zip', gerbers(), 'gerbers')
        self.act(action='cem_link', part_id=self.pca, cem_id=self.jlc)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def act(self, user=None, **d):
        with app.connect() as c:
            return app.mutate(c, d, user or self.admin)

    def part(self, prefix, description, footprint, value):
        part = self.act(action='part', prefix_id=prefix, description=description)['id']
        self.act(
            action='cad_save',
            part_id=part,
            label='Standard',
            symbol='parts:X',
            footprint=footprint,
            value=value,
            reference='U',
            is_default=True,
        )
        return part

    def offer(self, part, sku, **d):
        return self.act(
            action='offer',
            part_id=part,
            supplier='LCSC',
            sku=sku,
            currency='USD',
            cem_id=self.jlc,
            **d,
        )['id']

    def token(self, role):
        if role not in self.tokens:
            user = self.admin if role == 'admin' else self.users[role]
            self.tokens[role] = self.act(
                user, action='token_create', scope='api', name='Test', days=0
            )['token']
        return self.tokens[role]

    def call(self, path, body=None, role='admin', raw=None, method='POST'):
        h = {'Authorization': 'Bearer ' + self.token(role)}
        if body is not None:
            raw = json.dumps(body)
            h['Content-Type'] = 'application/json'
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        conn.request(method, path, raw, h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        if r.getheader('Content-Type', '').startswith('application/json'):
            return r.status, json.loads(data)
        return r.status, data

    def upload(self, part, name, data, kind=''):
        status, r = self.call(f'/api/upload?part_id={part}&name={name}&kind={kind}', raw=data)
        self.assertEqual(status, 200, r)
        return r['id']

    def export(self, preview=False, role='admin', **extra):
        body = {'part': str(self.pca), 'cem_id': self.jlc, 'preview': preview, **extra}
        return self.call('/api/export', body, role)

    def history(self, part):
        with app.connect() as c:
            return app.history.entries(c, part_id=part)

    def test_schema_13(self):
        with app.connect() as c:
            self.assertGreaterEqual(c.execute('PRAGMA user_version').fetchone()[0], 13)
            columns = {r[1] for r in c.execute('PRAGMA table_info(offers)')}
        self.assertTrue({'cem_id', 'preferred', 'rot_offset', 'x_offset', 'y_offset'} <= columns)

    def test_databases_older_than_schema_13_are_refused(self):
        with app.connect() as c:
            c.execute('PRAGMA user_version=12')
        with self.assertRaises(SystemExit) as e:
            app.init()
        self.assertIn('upgrades only from version 13', str(e.exception))

    def test_jlc_export(self):
        status, data = self.export()
        self.assertEqual(status, 200, data)
        z = zipfile.ZipFile(io.BytesIO(data))
        names = z.namelist()
        ipn = 'PCA-000000-00'
        self.assertEqual(
            names,
            [
                f'{ipn}_BOM_JLCPCB.csv',
                f'{ipn}_CPL_JLCPCB.csv',
                f'{ipn}_gerbers.zip',
                'export-report.txt',
            ],
        )
        bom = list(csv.reader(io.StringIO(z.read(names[0]).decode())))
        self.assertEqual(bom[0], ['Comment', 'Designator', 'Footprint', 'JLCPCB Part #'])
        self.assertIn(['10k', 'R1,R2', 'R_0603_1608Metric', 'C25804'], bom)
        self.assertIn(['AMS1117-3.3', 'U1', 'SOT-223-3_TabPin2', 'C6186'], bom)
        # A blank CAD value falls back to the part number, as in the KiCad feed.
        self.assertIn(['LED-000000-00', 'D1', 'SM1210RGB', 'C2843785'], bom)
        cpl = {r[0]: r for r in csv.reader(io.StringIO(z.read(names[1]).decode()))}
        self.assertEqual(cpl['Designator'], ['Designator', 'Mid X', 'Mid Y', 'Layer', 'Rotation'])
        self.assertEqual(cpl['R2'], ['R2', '12.5000mm', '-20.0000mm', 'Top', '90'])
        self.assertEqual(cpl['U1'][4], '90')  # 270 + 180
        # Bottom: rotation mirrored (180 - 90 - 90 = 0); X offset mirrored, then turned 90°.
        self.assertEqual(cpl['D1'], ['D1', '50.0000mm', '-60.5000mm', 'Bottom', '0'])
        self.assertNotIn('TP1', cpl)  # Not in the BOM.
        self.assertEqual(z.read(names[2]), gerbers())
        report = z.read('export-report.txt').decode()
        self.assertIn('Left out of the placements, as not in the BOM', report)
        self.assertIn('TP1', report)
        logged = self.history(self.pca)[0]
        self.assertEqual(logged['event'], 'exported')
        self.assertEqual(logged['details']['cem'], 'JLCPCB')
        self.assertEqual(logged['details']['version'], 1)
        self.assertEqual(len(logged['details']['files']), 4)

    def test_preview_lists_files_and_is_not_logged(self):
        status, r = self.export(preview=True, role='viewer')
        self.assertEqual(status, 200, r)
        self.assertEqual(r['version'], 1)
        self.assertEqual(len(r['files']), 4)
        self.assertTrue(r['files'][0]['preview'].startswith('Comment,Designator'))
        self.assertIsNone(r['files'][2]['preview'])
        self.assertTrue(any('TP1' in line for line in r['report']))
        self.assertNotEqual(self.history(self.pca)[0]['event'], 'exported')
        # Anyone may export; only administrators may try an unsaved script.
        self.assertEqual(self.export(role='viewer')[0], 200)
        source = 'def export(data):\n    return {"files": [{"path": "a.txt", "text": "x"}]}\n'
        self.assertEqual(self.export(True, 'editor', source=source)[0], 403)
        status, r = self.export(True, source=source)
        self.assertEqual([f['path'] for f in r['files']], ['a.txt'])
        self.assertIsNone(r['version'])

    def test_checks_find_every_problem(self):
        bom = self.act(action='assembly_bom', id=self.pca)['id']
        self.act(action='line', bom_id=bom, part_id=self.res, quantity=3, refs='R1,R2,R9')
        self.act(action='line', bom_id=bom, part_id=self.ic, quantity=2, refs='U1')
        self.offer(self.led, 'C999')  # Two JLCPCB entries, neither preferred.
        status, r = self.export(preview=True)
        self.assertEqual(status, 400)
        problems = '\n'.join(r['problems'])
        self.assertIn('R9 (RES-000000-00) is in the BOM but not the position file.', problems)
        self.assertIn('SIC-000000-00: quantity 2 but 1 designators.', problems)
        self.assertIn(
            'LED-000000-00 has 2 JLCPCB supplier entries. Mark one as preferred.', problems
        )

    def test_position_file_must_be_marked_once(self):
        self.act(action='attachment_kind', id=self.position, kind='')
        status, r = self.export(preview=True)
        self.assertIn('(found 0)', r['error'])
        self.act(action='attachment_kind', id=self.position, kind='position')
        self.act(action='attachment_kind', id=self.gerbers, kind='position')
        self.assertIn('(found 2: board-pos.csv on PCA-000000-00', self.export(True)[1]['error'])
        self.act(action='attachment_kind', id=self.gerbers, kind='gerbers')
        bad = self.upload(self.pca, 'old.pos', b'### Footprint positions\n', '')
        self.act(action='attachment_kind', id=self.position, kind='')
        self.act(action='attachment_kind', id=bad, kind='position')
        self.assertIn('Missing: Ref, PosX', self.export(preview=True)[1]['error'])

    def test_fab_files_can_be_on_the_bare_board(self):
        """The position file and Gerbers may be on a part on the BOM instead of the assembly."""
        self.act(action='prefix', code='PCB', description='Bare boards')
        board = self.act(action='part', prefix_id=5, description='Controller PCB')['id']
        with app.connect() as c:
            bom = c.execute('SELECT id FROM boms WHERE assembly_id=?', (self.pca,)).fetchone()[0]
        self.act(action='line', bom_id=bom, part_id=board, quantity=1)
        self.upload(board, 'datasheet.pdf', b'%PDF', 'datasheet')  # Not a fab file: not offered.
        board_pos = self.upload(board, 'pcb-pos.csv', POSITIONS.encode(), 'position')
        self.act(action='delete_attachment', id=self.position)
        board_gerbers = self.upload(board, 'pcb-gerbers.zip', gerbers(), 'gerbers')
        # A Gerbers file on both the assembly and the board is refused.
        status, r = self.export(preview=True)
        self.assertEqual(status, 400)
        self.assertIn(
            'board-gerbers.zip on PCA-000000-00, pcb-gerbers.zip on PCB-000000-00', r['error']
        )
        self.act(action='delete_attachment', id=self.gerbers)
        status, data = self.export()
        self.assertEqual(status, 200, data)
        z = zipfile.ZipFile(io.BytesIO(data))
        self.assertEqual(z.read('PCA-000000-00_gerbers.zip'), gerbers())
        self.assertIn(
            'Gerbers: pcb-gerbers.zip from PCB-000000-00.', z.read('export-report.txt').decode()
        )
        cpl = list(csv.reader(io.StringIO(z.read('PCA-000000-00_CPL_JLCPCB.csv').decode())))
        self.assertEqual([row[0] for row in cpl[1:]], ['D1', 'R1', 'R2', 'U1'])
        with app.connect() as c:
            data, notes, files = exports.gather(
                c,
                app.DATA,
                c.execute('SELECT * FROM parts WHERE id=?', (self.pca,)).fetchone(),
                c.execute('SELECT * FROM cems WHERE id=?', (self.jlc,)).fetchone(),
            )
        self.assertEqual(
            [(a['name'], a['kind'], a['part']) for a in data['attachments']],
            [
                ('pcb-pos.csv', 'position', 'PCB-000000-00'),
                ('pcb-gerbers.zip', 'gerbers', 'PCB-000000-00'),
            ],
        )
        self.assertEqual(set(files), {board_pos, board_gerbers})
        # Two position files (assembly and board) are refused, naming both.
        self.upload(self.pca, 'board-pos.csv', POSITIONS.encode(), 'position')
        self.assertIn(
            '(found 2: board-pos.csv on PCA-000000-00, pcb-pos.csv on PCB-000000-00)',
            self.export(preview=True)[1]['error'],
        )

    def test_script_requires_part_numbers(self):
        with app.connect() as c:
            c.execute('DELETE FROM offers WHERE part_id=?', (self.ic,))
        status, r = self.export(preview=True)
        self.assertEqual(status, 400)
        self.assertIn('No JLCPCB part number for: SIC-000000-00', r['error'])

    def test_preferred_entry_is_used_and_unique(self):
        second = self.offer(self.led, 'C999', preferred='1')
        third = self.offer(self.led, 'C1000', preferred='1')
        with app.connect() as c:
            flags = dict(c.execute('SELECT id,preferred FROM offers WHERE part_id=?', (self.led,)))
        self.assertEqual(flags[second], 0)
        self.assertEqual(flags[third], 1)
        status, r = self.export(preview=True)
        self.assertIn('LED-000000-00', r['files'][0]['preview'])
        self.assertIn('C1000', r['files'][0]['preview'])

    def test_edit_supplier_entry_is_logged_and_undoable(self):
        with app.connect() as c:
            offer = c.execute('SELECT * FROM offers WHERE part_id=?', (self.ic,)).fetchone()
        values = {k: offer[k] for k in parts.OFFER_FIELDS}
        self.act(action='offer', part_id=self.ic, id=offer['id'], **{**values, 'rot_offset': '90'})
        entry = self.history(self.ic)[0]
        self.assertEqual(entry['event'], 'supplier_changed')
        self.assertEqual(entry['details']['changes'], {'rot_offset': [180.0, 90.0]})
        self.act(action='undo', id=entry['id'])
        with app.connect() as c:
            self.assertEqual(
                c.execute('SELECT rot_offset FROM offers WHERE id=?', (offer['id'],)).fetchone()[0],
                180.0,
            )
        for bad in ({'rot_offset': '400'}, {'x_offset': 'abc'}, {'y_offset': 'nan'}):
            with self.assertRaises(ValueError):
                self.act(action='offer', part_id=self.ic, id=offer['id'], **{**values, **bad})
        # Removing and undoing restores the corrections too.
        self.act(action='remove_offer', id=offer['id'])
        self.act(action='undo', id=self.history(self.ic)[0]['id'])
        with app.connect() as c:
            restored = c.execute('SELECT * FROM offers WHERE part_id=?', (self.ic,)).fetchone()
        self.assertEqual((restored['cem_id'], restored['rot_offset']), (self.jlc, 180.0))

    def test_only_administrators_manage_cems(self):
        for role in ('editor', 'drafter'):
            with self.assertRaises(PermissionError):
                self.act(self.users[role], action='cem', name='PCBWay')
            with self.assertRaises(PermissionError):
                self.act(self.users[role], action='cem_script', cem_id=self.jlc, source=JLC)
        with self.assertRaises(ValueError) as e:
            self.act(action='cem_script', cem_id=self.jlc, source='def export(:\n')
        self.assertIn('Parse error', str(e.exception))
        with self.assertRaises(ValueError) as e:
            self.act(action='cem_script', cem_id=self.jlc, source='x = 1\n')
        self.assertIn('export', str(e.exception))
        self.assertEqual(self.act(action='cem_script', cem_id=self.jlc, source=JLC)['version'], 2)
        status, cem = self.call(f'/api/cem?id={self.jlc}', method='GET', role='viewer')
        self.assertEqual([v['version'] for v in cem['versions']], [2, 1])
        self.assertEqual(cem['source'], JLC)

    def test_cem_links_follow_supplier_permissions(self):
        pcb = self.act(action='cem', name='PCBWay')['id']
        with self.assertRaises(PermissionError):
            self.act(self.users['viewer'], action='cem_link', part_id=self.pca, cem_id=pcb)
        self.act(self.users['editor'], action='cem_link', part_id=self.pca, cem_id=pcb)
        entry = self.history(self.pca)[0]
        self.assertEqual(entry['event'], 'cem_linked')
        self.act(action='undo', id=entry['id'])
        with app.connect() as c:
            self.assertEqual([x['name'] for x in app.cems.part_cems(c, self.pca)], ['JLCPCB'])
        # Released assemblies keep their CEM list editable, like supplier entries.
        self.act(action='part', id=self.res, description='10k resistor')
        for part in (self.res, self.ic, self.led):
            self.act(action='lifecycle', id=part, lifecycle='active')
        self.act(action='lifecycle', id=self.pca, lifecycle='active')
        self.act(self.users['editor'], action='cem_link', part_id=self.pca, cem_id=pcb)
        # A new revision keeps them, and a component's new revision keeps its supplier
        # entries with their corrections.
        new = self.act(action='revision', id=self.pca)['id']
        led = self.act(action='revision', id=self.led)['id']
        with app.connect() as c:
            self.assertEqual(len(app.cems.part_cems(c, new)), 2)
            copied = c.execute('SELECT * FROM offers WHERE part_id=?', (led,)).fetchone()
        self.assertEqual(
            (copied['sku'], copied['cem_id'], copied['rot_offset'], copied['x_offset']),
            ('C2843785', self.jlc, 90.0, 0.5),
        )
        # File types are locked on release, like the files.
        with self.assertRaises(ValueError):
            self.act(action='attachment_kind', id=self.position, kind='')

    def test_script_output_is_checked(self):
        cases = {
            '"../evil.txt"': 'Invalid file path',
            '"/etc/x"': 'Invalid file path',
            '"a\\\\b"': 'Invalid file path',
            '"C:x"': 'Invalid file path',
        }
        for path, message in cases.items():
            source = 'def export(data):\n    return {"files": [{"path": PATH, "text": "x"}]}\n'
            source = source.replace('PATH', path)
            status, r = self.export(True, source=source)
            self.assertEqual(status, 400, path)
            self.assertIn(message, r['error'])
        other = self.upload(self.res, 'datasheet.pdf', b'%PDF', 'datasheet')
        source = (
            'def export(data):\n    return {"files": [{"path": "x", "attachment": ID}]}\n'
        ).replace('ID', str(other))
        self.assertIn('not on this part', self.export(True, source=source)[1]['error'])
        source = (
            'def export(data):\n    return {"files": [{"path": "g/top.gtl", "attachment": ID, '
            '"member": "board-F_Cu.gtl"}, {"path": "nested.zip", "zip": [{"path": "a.txt", '
            '"text": "hi"}]}]}\n'
        ).replace('ID', str(self.gerbers))
        status, r = self.export(True, source=source)
        self.assertEqual([f['path'] for f in r['files']], ['g/top.gtl', 'nested.zip'])
        self.assertEqual(r['files'][0]['preview'], 'G04 top copper*')

    def test_scripts_cannot_escape_or_run_away(self):
        exports_time = exports.SCRIPT_TIME
        exports.SCRIPT_TIME = 1
        self.addCleanup(setattr, exports, 'SCRIPT_TIME', exports_time)
        cases = {
            'def export(data):\n    return open("/etc/passwd")\n': 'not found',
            'load("os", "system")\ndef export(data):\n    return 1\n': 'No imports',
            'def export(data):\n    n = 0\n    for i in range(1000000000):\n        n += 1\n'
            '    return n\n': 'was stopped',
            'def export(data):\n    return [0] * 2000000000\n': 'stopped unexpectedly',
            'def export(data):\n    fail("custom problem")\n': 'custom problem',
        }
        for source, message in cases.items():
            status, r = self.export(True, source=source)
            self.assertEqual(status, 400, source)
            self.assertIn(message, r['error'], source)


if __name__ == '__main__':
    unittest.main()
