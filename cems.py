"""Contract electronic manufacturers (CEMs): who assembles boards, and how each wants its files.

Administrators add CEMs and upload each one's export script (Starlark, see exports.py),
kept as numbered versions. An assembly part lists the CEMs it may be built by; a supplier
entry linked to a CEM carries that CEM's part number and placement corrections.
"""

import exports
import history
import permissions

# Attachment types. Checked here rather than in the schema, so adding one needs no upgrade.
ATTACHMENT_KINDS = (
    '',
    'datasheet',
    'schematic',
    'gerbers',
    'position',
    'drawing',
    'model',
    'fabrication',
)
MAX_SCRIPT = 200 * 1024


def listing(c):
    """Every CEM with its current script version, for /api/state."""
    return [
        dict(r)
        for r in c.execute(
            'SELECT m.id,m.name,m.notes,m.active,MAX(s.version) AS version FROM cems m '
            'LEFT JOIN cem_scripts s ON s.cem_id=m.id GROUP BY m.id ORDER BY m.name COLLATE NOCASE'
        )
    ]


def detail(c, cem_id):
    """One CEM with its script versions (newest first) and the current script's source."""
    cem = c.execute('SELECT * FROM cems WHERE id=?', (int(cem_id),)).fetchone()
    if not cem:
        raise ValueError('CEM not found.')
    versions = [
        dict(r)
        for r in c.execute(
            'SELECT s.id,s.version,s.created,u.username FROM cem_scripts s '
            'LEFT JOIN users u ON u.id=s.user_id WHERE s.cem_id=? ORDER BY s.version DESC',
            (cem['id'],),
        )
    ]
    return {**dict(cem), 'versions': versions, 'source': script(c, cem['id'])['source']}


def script(c, cem_id, version=None):
    """The current (or a given) script version of a CEM: {id, version, source}, or empty."""
    sql = 'SELECT id,version,source FROM cem_scripts WHERE cem_id=?'
    args = [cem_id]
    if version is not None:
        sql += ' AND version=?'
        args.append(int(version))
    row = c.execute(sql + ' ORDER BY version DESC LIMIT 1', args).fetchone()
    if version is not None and not row:
        raise ValueError(f'Script version {version} not found.')
    return dict(row) if row else {'id': None, 'version': None, 'source': ''}


def part_cems(c, part_id):
    return [
        dict(r)
        for r in c.execute(
            'SELECT m.id,m.name,m.active FROM part_cems p JOIN cems m ON m.id=p.cem_id '
            'WHERE p.part_id=? ORDER BY m.name COLLATE NOCASE',
            (part_id,),
        )
    ]


def cem_row(c, cem_id):
    row = c.execute('SELECT * FROM cems WHERE id=?', (int(cem_id),)).fetchone()
    if not row:
        raise ValueError('CEM not found.')
    return row


def admin_action(c, d, user):
    """Add or edit a CEM, or upload a new version of its export script. Administrators only."""
    if not permissions.is_admin(user):
        raise PermissionError('Administrator access required.')
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    if d['action'] == 'cem':
        name = str(d.get('name', '')).strip()
        notes = str(d.get('notes', '')).strip()
        active = 1 if str(d.get('active', '1')) == '1' else 0
        if not name or len(name) > 100:
            raise ValueError('Enter a CEM name of up to 100 characters.')
        if len(notes) > 10000:
            raise ValueError('Notes must be at most 10,000 characters.')
        if d.get('id'):
            cem = cem_row(c, d['id'])
            c.execute(
                'UPDATE cems SET name=?,notes=?,active=? WHERE id=?',
                (name, notes, active, cem['id']),
            )
            return {'ok': True, 'id': cem['id']}
        cem_id = c.execute(
            'INSERT INTO cems(name,notes,active) VALUES (?,?,?)', (name, notes, active)
        ).lastrowid
        return {'ok': True, 'id': cem_id}
    # cem_script
    cem = cem_row(c, d['cem_id'])
    source = d.get('source')
    if not isinstance(source, str) or not source.strip():
        raise ValueError('Paste or load the script first.')
    if len(source.encode()) > MAX_SCRIPT:
        raise ValueError('Scripts must be at most 200 KB.')
    exports.check_script(source)
    version = c.execute(
        'SELECT COALESCE(MAX(version),0)+1 FROM cem_scripts WHERE cem_id=?', (cem['id'],)
    ).fetchone()[0]
    c.execute(
        'INSERT INTO cem_scripts(cem_id,version,source,user_id) VALUES (?,?,?,?)',
        (cem['id'], version, source, user['id'] if user else None),
    )
    return {'ok': True, 'id': cem['id'], 'version': version}


def link_action(c, d, user):
    """Add a CEM to, or remove it from, the CEMs an assembly may be built by."""
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    part_id = int(d['part_id'])
    cem = cem_row(c, d['cem_id'])
    linked = c.execute(
        'SELECT 1 FROM part_cems WHERE part_id=? AND cem_id=?', (part_id, cem['id'])
    ).fetchone()
    if d['action'] == 'cem_link':
        if linked:
            raise ValueError(f'{cem["name"]} is already listed for this part.')
        if not cem['active']:
            raise ValueError(f'{cem["name"]} is inactive.')
        c.execute('INSERT INTO part_cems(part_id,cem_id) VALUES (?,?)', (part_id, cem['id']))
        history.log(c, part_id, user, 'cem_linked', cem=cem['name'], cem_id=cem['id'])
    else:
        if not linked:
            raise ValueError(f'{cem["name"]} is not listed for this part.')
        c.execute('DELETE FROM part_cems WHERE part_id=? AND cem_id=?', (part_id, cem['id']))
        history.log(c, part_id, user, 'cem_unlinked', cem=cem['name'], cem_id=cem['id'])
    return {'ok': True}
