"""CEM exports: an assembly's BOM and placements, formatted by the CEM's own script.

The Parts Manager gathers the data (BOM lines from the database, placements from the
position file, each part's supplier entries for that CEM) and checks that the BOM and the
position file agree. The fab files (position file, Gerbers) may be attached to the
assembly or to a part on its BOM, normally the bare board. The CEM's Starlark script, run
in sandbox.py, then returns the files to produce. The Parts Manager builds them into one
zip: text the script wrote, attachments it named (copied unchanged) and nested zips.
"""

import csv
import hashlib
import io
import json
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import history

SANDBOX = Path(__file__).parent / 'sandbox.py'
SCRIPT_TIME = 15  # Seconds a script may run before it is cancelled.
TIMEOUT = 30  # Seconds before the sandbox process is killed, whatever it is doing.
MAX_ENTRIES = 500
MAX_BYTES = 100 * 1024 * 1024
MAX_POSITION_FILE = 5 * 1024 * 1024
POSITION_COLUMNS = ('Ref', 'PosX', 'PosY', 'Rot', 'Side')
# Files of these types on a BOM part (normally the bare board) are offered to the script too.
FAB_KINDS = ('gerbers', 'position')
REF_SPLIT = re.compile(r'[\s,;]+')


class ExportError(ValueError):
    """The export cannot run. `problems` lists every reason found, for the report."""

    def __init__(self, problems):
        self.problems = problems
        count = f' (and {len(problems) - 1} more)' if len(problems) > 1 else ''
        super().__init__(problems[0] + count)


def sandbox(mode, source, data=None):
    """Run a script in sandbox.py and return its result; ExportError if it fails."""
    request = json.dumps({'mode': mode, 'source': source, 'data': data, 'time': SCRIPT_TIME})
    try:
        done = subprocess.run(
            [sys.executable, '-I', str(SANDBOX)],
            input=request.encode(),
            capture_output=True,
            timeout=TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ExportError([f'The script did not finish within {TIMEOUT} seconds.']) from None
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        reply = None
    if done.returncode or not isinstance(reply, dict):
        raise ExportError(['The script stopped unexpectedly. It may have used too much memory.'])
    if 'error' in reply:
        raise ExportError(['Script error: ' + reply['error']])
    return reply['result']


def check_script(source):
    """Raise ValueError unless `source` is valid Starlark that defines export(data)."""
    try:
        sandbox('check', source)
    except ExportError as e:
        raise ValueError(e.problems[0]) from None


def number(value, ref, column):
    try:
        result = float(value)
    except ValueError:
        raise ValueError(f'{ref}: {column} is not a number ({value!r}).') from None
    if result != result or result in (float('inf'), float('-inf')):
        raise ValueError(f'{ref}: {column} is not a finite number.')
    return result


def placements(data):
    """Rows of a KiCad position file (CSV, mm): [{ref, value, package, x, y, rotation, side}]."""
    if len(data) > MAX_POSITION_FILE:
        raise ValueError('The position file is larger than 5 MB.')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError('The position file is not UTF-8 text.') from None
    reader = csv.DictReader(io.StringIO(text, newline=''))
    missing = [c for c in POSITION_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(
            'The position file must be KiCad’s CSV format (in mm), with columns '
            + ', '.join(POSITION_COLUMNS)
            + '. Missing: '
            + ', '.join(missing)
            + '.'
        )
    rows = []
    for row in reader:
        ref = (row['Ref'] or '').strip()
        if not ref:
            continue
        side = (row['Side'] or '').strip().lower()
        if side not in ('top', 'bottom'):
            raise ValueError(f'{ref}: Side must be top or bottom, not {row["Side"]!r}.')
        rows.append(
            {
                'ref': ref,
                'value': (row.get('Val') or '').strip(),
                'package': (row.get('Package') or '').strip(),
                'x': number(row['PosX'], ref, 'PosX'),
                'y': number(row['PosY'], ref, 'PosY'),
                'rotation': number(row['Rot'], ref, 'Rot'),
                'side': side,
            }
        )
    return rows


def zip_members(path):
    """File names inside a zip attachment, or [] if it is not a readable zip."""
    try:
        with zipfile.ZipFile(path) as z:
            return [i.filename for i in z.infolist() if not i.is_dir()][:MAX_ENTRIES]
    except (zipfile.BadZipFile, OSError):
        return []


def fab_files(c, part, lines):
    """The assembly's files, then the fab files (FAB_KINDS) of the parts on its BOM."""
    files = [
        {**dict(f), 'part': part['ipn']}
        for f in c.execute(
            'SELECT id,name,kind,stored FROM attachments WHERE part_id=? AND deleted IS NULL '
            'ORDER BY id',
            (part['id'],),
        )
    ]
    for line in lines:
        files += [
            {**dict(f), 'part': line['ipn']}
            for f in c.execute(
                'SELECT id,name,kind,stored FROM attachments WHERE part_id=? AND deleted IS NULL '
                f'AND kind IN ({",".join("?" * len(FAB_KINDS))}) ORDER BY id',
                (line['part_id'], *FAB_KINDS),
            )
        ]
    return files


def gather(c, data_dir, part, cem):
    """Everything the script receives, after checking the BOM against the position file.

    Raises ExportError listing every problem found. Also returns notes for the report
    (placements left out because they are not in the BOM, BOM lines with no designators)
    and the files the script may copy, by id.
    """
    problems, notes = [], []
    bom = c.execute('SELECT id FROM boms WHERE assembly_id=?', (part['id'],)).fetchone()
    lines = []
    if bom:
        lines = c.execute(
            'SELECT l.part_id,l.quantity,l.refs,p.ipn,p.description,p.manufacturer,p.mpn,'
            'p.package,p.exclude_from_bom,m.value AS cad_value,m.footprint FROM lines l '
            'JOIN parts p ON p.id=l.part_id LEFT JOIN cad_mappings m ON m.part_id=p.id '
            'AND m.id=(SELECT id FROM cad_mappings WHERE part_id=p.id '
            'ORDER BY is_default DESC,enabled DESC,id LIMIT 1) '
            'WHERE l.bom_id=? ORDER BY p.ipn',
            (bom['id'],),
        ).fetchall()
    if not lines:
        problems.append(f'{part["ipn"]} has no BOM lines. Import or add its BOM first.')
    files = fab_files(c, part, lines)
    positions = [f for f in files if f['kind'] == 'position']
    rows = []
    if len(positions) != 1:
        found = ', '.join(f'{f["name"]} on {f["part"]}' for f in positions)
        problems.append(
            f'Mark exactly one position file, on {part["ipn"]} or on its bare board '
            f'(found {len(positions)}{": " + found if found else ""}).'
        )
    else:
        try:
            rows = placements((data_dir / 'attachments' / positions[0]['stored']).read_bytes())
        except ValueError as e:
            problems.append(f'{positions[0]["name"]}: {e}')
    placed = {}
    for row in rows:
        if row['ref'] in placed:
            problems.append(f'{row["ref"]} appears more than once in the position file.')
        placed[row['ref']] = row
    script_lines, in_bom = [], {}
    for line in lines:
        refs = [r for r in REF_SPLIT.split(line['refs'] or '') if r]
        if refs and len(refs) != line['quantity']:
            problems.append(
                f'{line["ipn"]}: quantity {line["quantity"]} but {len(refs)} designators.'
            )
        if not refs:
            notes.append(
                f'{line["ipn"]} × {line["quantity"]} has no designators, so is not placed.'
            )
        for ref in refs:
            if ref in in_bom:
                problems.append(f'{ref} is on two BOM lines ({in_bom[ref]} and {line["ipn"]}).')
            in_bom[ref] = line['ipn']
            if rows and ref not in placed:
                problems.append(f'{ref} ({line["ipn"]}) is in the BOM but not the position file.')
        offers = [
            dict(o)
            for o in c.execute(
                'SELECT supplier,sku,price,currency,url,preferred,rot_offset,x_offset,y_offset,'
                'notes FROM offers WHERE part_id=? AND cem_id=? ORDER BY preferred DESC,id',
                (line['part_id'], cem['id']),
            )
        ]
        preferred = [o for o in offers if o['preferred']]
        if len(offers) > 1 and not preferred:
            problems.append(
                f'{line["ipn"]} has {len(offers)} {cem["name"]} supplier entries. '
                'Mark one as preferred.'
            )
        footprint = line['footprint'] or ''
        script_lines.append(
            {
                'ipn': line['ipn'],
                'description': line['description'],
                'manufacturer': line['manufacturer'],
                'mpn': line['mpn'],
                'package': line['package'],
                'value': line['cad_value'] or line['ipn'],
                'footprint': footprint.split(':', 1)[-1],
                'quantity': line['quantity'],
                'refs': refs,
                'cem_part': offers[0] if len(offers) == 1 or preferred else None,
                'cem_parts': offers,
            }
        )
    left_out = sorted(set(placed) - set(in_bom), key=natural)
    if left_out:
        notes.append(
            'Left out of the placements, as not in the BOM (for example not fitted): '
            + ', '.join(left_out)
        )
    if problems:
        raise ExportError(problems)
    attachments = [
        {
            'id': f['id'],
            'name': f['name'],
            'kind': f['kind'],
            'part': f['part'],
            'members': zip_members(data_dir / 'attachments' / f['stored'])
            if f['name'].lower().endswith('.zip')
            else [],
        }
        for f in files
    ]
    data = {
        'assembly': {
            'ipn': part['ipn'],
            'description': part['description'],
            'revision': part['revision'],
            'lifecycle': part['lifecycle'],
        },
        'cem': {'name': cem['name']},
        'lines': script_lines,
        'placements': [
            {**placed[ref], 'ipn': in_bom[ref]}
            for ref in sorted(placed, key=natural)
            if ref in in_bom
        ],
        'attachments': attachments,
        # The checks' own notes, for a script that writes a report file.
        'notes': notes,
    }
    return data, notes, {f['id']: f for f in files}


def natural(ref):
    """Sort key putting R2 before R10."""
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', ref)]


def safe_path(path):
    if not isinstance(path, str) or not 0 < len(path) <= 200:
        raise ValueError('Each file needs a path of 1–200 characters.')
    parts = path.split('/')
    if (
        path.startswith('/')
        or '\\' in path
        or any(p in ('', '.', '..') for p in parts)
        or any(ord(ch) < 32 for ch in path)
        or ':' in path
    ):
        raise ValueError(f'Invalid file path from the script: {path!r}')
    return path


def build(entries, attachments, data_dir, budget, depth=0):
    """The files a script asked for, as [(path, bytes)]. `budget` counts entries and bytes."""
    if not isinstance(entries, list):
        raise ValueError('The script must return "files" as a list.')
    if depth > 2:
        raise ValueError('Zips can be nested at most two deep.')
    out, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('Each file must be a dict with a "path".')
        path = safe_path(entry.get('path'))
        if path.lower() in seen:
            raise ValueError(f'The script returned {path} twice.')
        seen.add(path.lower())
        kinds = [k for k in ('text', 'attachment', 'zip') if k in entry]
        if len(kinds) != 1:
            raise ValueError(f'{path}: give exactly one of "text", "attachment" or "zip".')
        if kinds[0] == 'text':
            if not isinstance(entry['text'], str):
                raise ValueError(f'{path}: "text" must be a string.')
            content = entry['text'].encode()
        elif kinds[0] == 'zip':
            inner = build(entry['zip'], attachments, data_dir, budget, depth + 1)
            content = zip_bytes(inner)
        else:
            source = attachments.get(entry['attachment'])
            if not source:
                raise ValueError(
                    f'{path}: attachment {entry["attachment"]!r} is not on this part, '
                    'nor a fab file of a part on its BOM.'
                )
            stored = data_dir / 'attachments' / source['stored']
            if 'member' in entry:
                try:
                    with zipfile.ZipFile(stored) as z:
                        content = z.read(entry['member'])
                except (KeyError, zipfile.BadZipFile, TypeError):
                    raise ValueError(
                        f'{path}: {entry["member"]!r} is not in {source["name"]}.'
                    ) from None
            else:
                content = stored.read_bytes()
        budget['entries'] += 1
        budget['bytes'] += len(content)
        if budget['entries'] > MAX_ENTRIES or budget['bytes'] > MAX_BYTES:
            raise ValueError(f'Exports are limited to {MAX_ENTRIES} files and 100 MB.')
        out.append((path, content))
    return out


def zip_bytes(files):
    buffer = io.BytesIO()
    stamp = time.gmtime()[:6]
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as z:
        for path, content in files:
            z.writestr(zipfile.ZipInfo(path, stamp), content, zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def prepare(c, data_dir, part_id, cem_id, source=None):
    """Run a CEM's export for an assembly. `source` tests an unsaved script instead.

    Returns {name, files: [(path, bytes)], report, version}; raises ExportError.
    """
    part = c.execute('SELECT * FROM parts WHERE id=?', (int(part_id),)).fetchone()
    cem = c.execute('SELECT * FROM cems WHERE id=?', (int(cem_id),)).fetchone()
    if not part or not cem:
        raise ValueError('Part or CEM not found.')
    version = None
    if source is None:
        row = c.execute(
            'SELECT version,source FROM cem_scripts WHERE cem_id=? ORDER BY version DESC LIMIT 1',
            (cem['id'],),
        ).fetchone()
        if not row:
            raise ExportError([f'{cem["name"]} has no export script yet. Ask an administrator.'])
        version, source = row['version'], row['source']
    data, notes, attachments = gather(c, data_dir, part, cem)
    result = sandbox('run', source, data)
    if not isinstance(result, dict) or 'files' not in result:
        raise ExportError(['The script must return a dict with "files".'])
    report = result.get('report', [])
    if not isinstance(report, list) or not all(isinstance(r, str) for r in report):
        raise ExportError(['The script’s "report" must be a list of strings.'])
    try:
        files = build(result['files'], attachments, data_dir, {'entries': 0, 'bytes': 0})
    except ValueError as e:
        raise ExportError([str(e)]) from None
    if not files:
        raise ExportError(['The script returned no files.'])
    name = re.sub(r'[^A-Za-z0-9._-]+', '_', f'{part["ipn"]}_{cem["name"]}') + '.zip'
    return {'name': name, 'files': files, 'report': notes + report, 'version': version}


def log(c, part_id, user, cem_id, export):
    """Record a download in the part's change history: CEM, script version and files."""
    cem = c.execute('SELECT name FROM cems WHERE id=?', (int(cem_id),)).fetchone()
    history.log(
        c,
        part_id,
        user,
        'exported',
        cem=cem['name'],
        version=export['version'],
        files=[
            {'path': p, 'size': len(b), 'sha256': hashlib.sha256(b).hexdigest()}
            for p, b in export['files']
        ],
    )
