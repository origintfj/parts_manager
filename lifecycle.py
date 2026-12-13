"""Revision lifecycle and assembly-owned BOMs. Numbers are never recycled."""

import history
import permissions


def migrate(c):
    if c.execute('PRAGMA user_version').fetchone()[0] >= 3:
        return
    # Rebuild only tables whose old CHECK constraints excluded zero. Preserve IDs
    # and every column; foreign keys are checked before committing the upgrade.
    c.execute('PRAGMA foreign_keys=OFF')
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    try:
        for name in ('part_prefixes', 'parts'):
            sql = c.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone()[0]
            sql = sql.replace('CREATE TABLE ' + name, 'CREATE TABLE ' + name + '_new', 1).replace(
                'BETWEEN 1 AND', 'BETWEEN 0 AND'
            )
            if name == 'part_prefixes':
                sql = sql.replace('DEFAULT 1 CHECK(next_number', 'DEFAULT 0 CHECK(next_number')
            c.execute(sql)
            columns = ','.join(r[1] for r in c.execute('PRAGMA table_info(' + name + ')'))
            c.execute(f'INSERT INTO {name}_new ({columns}) SELECT {columns} FROM {name}')
            c.execute('DROP TABLE ' + name)
            c.execute(f'ALTER TABLE {name}_new RENAME TO {name}')
        c.execute(
            'CREATE UNIQUE INDEX parts_number_revision ON parts(prefix_id,part_number,revision)'
        )
        c.execute(
            "ALTER TABLE parts ADD COLUMN lifecycle TEXT NOT NULL DEFAULT 'draft' CHECK(lifecycle IN ('draft','active','obsolete'))"
        )
        # Existing records remain usable. New records default to draft.
        c.execute("UPDATE parts SET lifecycle='active'")
        c.execute(
            'ALTER TABLE part_prefixes ADD COLUMN can_have_bom INTEGER NOT NULL DEFAULT 0 CHECK(can_have_bom IN (0,1))'
        )
        c.execute('ALTER TABLE boms ADD COLUMN assembly_id INTEGER REFERENCES parts(id)')
        c.execute('CREATE UNIQUE INDEX bom_assembly ON boms(assembly_id)')
        c.execute(
            'CREATE TABLE lifecycle_events(id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL REFERENCES parts(id), old_state TEXT NOT NULL,new_state TEXT NOT NULL,user_id INTEGER REFERENCES users(id),created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)'
        )
        if c.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Migration foreign-key check failed.')
        c.execute('PRAGMA user_version=3')
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.execute('PRAGMA foreign_keys=ON')


def part(c, id):
    row = c.execute('SELECT * FROM parts WHERE id=?', (int(id),)).fetchone()
    if not row:
        raise ValueError('Part not found.')
    return row


def owner(c, id, user=None):
    b = c.execute('SELECT * FROM boms WHERE id=?', (int(id),)).fetchone()
    if not b or b['assembly_id'] is None:
        raise ValueError('Assign this legacy BOM to an assembly before editing it.')
    p = part(c, b['assembly_id'])
    if not permissions.unlocked(user, p):
        raise ValueError('Only draft assembly BOMs can be edited. Create a new revision.')
    return p


def cycle(c, parent, child):
    # Edges reference exact part revisions; recursive UNION terminates even if
    # an imported legacy structure already contains a loop.
    return (
        parent == child
        or c.execute(
            """WITH RECURSIVE reach(id) AS (
      SELECT ? UNION SELECT l.part_id FROM reach r JOIN boms b ON b.assembly_id=r.id JOIN lines l ON l.bom_id=b.id
    ) SELECT 1 FROM reach WHERE id=?""",
            (child, parent),
        ).fetchone()
        is not None
    )


def action(c, d, user):
    a = d['action']
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    if a == 'lifecycle':
        p = part(c, d['id'])
        target = d.get('lifecycle')
        allowed = {'draft': ('active', 'obsolete'), 'active': ('obsolete',), 'obsolete': ()}
        if user and user['role'] == permissions.SUPER:
            # Super administrators may also move a part back, e.g. to Draft to rework it.
            allowed = {s: tuple(x for x in allowed if x != s) for s in allowed}
        if target not in allowed[p['lifecycle']]:
            raise ValueError(
                'Allowed transitions are Draft → Active → Obsolete, or Draft → Obsolete. Create a revision to resume an obsolete part.'
            )
        if target == 'active':
            bom = c.execute('SELECT id FROM boms WHERE assembly_id=?', (p['id'],)).fetchone()
            if (
                bom
                and c.execute(
                    "SELECT 1 FROM lines l JOIN parts p ON p.id=l.part_id WHERE l.bom_id=? AND p.lifecycle!='active'",
                    (bom[0],),
                ).fetchone()
            ):
                raise ValueError('Release requires all direct BOM parts to be active.')
        c.execute('UPDATE parts SET lifecycle=? WHERE id=?', (target, p['id']))
        c.execute(
            'INSERT INTO lifecycle_events(part_id,old_state,new_state,user_id) VALUES (?,?,?,?)',
            (p['id'], p['lifecycle'], target, user['id'] if user else None),
        )
        history.log(c, p['id'], user, 'lifecycle', changes={'lifecycle': [p['lifecycle'], target]})
        return {'ok': True}
    if a == 'assembly_bom':
        p = part(c, d['id'])
        if not permissions.unlocked(user, p):
            raise ValueError('Create a draft revision to create or assign a BOM.')
        existing = c.execute('SELECT id FROM boms WHERE assembly_id=?', (p['id'],)).fetchone()
        if existing:
            return {'id': existing[0]}
        if d.get('legacy_id'):
            b = c.execute(
                'SELECT * FROM boms WHERE id=? AND assembly_id IS NULL', (int(d['legacy_id']),)
            ).fetchone()
            if not b:
                raise ValueError('Legacy BOM not available.')
            for line in c.execute('SELECT part_id FROM lines WHERE bom_id=?', (b['id'],)):
                if cycle(c, p['id'], line[0]):
                    raise ValueError('Assignment would create a circular BOM.')
            c.execute('UPDATE boms SET assembly_id=? WHERE id=?', (p['id'], b['id']))
            history.log(c, p['id'], user, 'bom_assigned', bom=b['name'])
            return {'id': b['id']}
        name = 'BOM ' + p['ipn']
        suffix = 0
        while c.execute('SELECT 1 FROM boms WHERE name=?', (name,)).fetchone():
            suffix += 1
            name = 'BOM ' + p['ipn'] + ' ' + str(suffix)
        cur = c.execute('INSERT INTO boms(name,assembly_id) VALUES (?,?)', (name, p['id']))
        history.log(c, p['id'], user, 'bom_created', bom=name)
        return {'id': cur.lastrowid}
    raise ValueError('Unknown lifecycle action.')
