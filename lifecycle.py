"""Revision lifecycle and assembly-owned BOMs. Numbers are never recycled."""

import history
import permissions


def part(c, id):
    row = c.execute('SELECT * FROM parts WHERE id=?', (int(id),)).fetchone()
    if not row:
        raise ValueError('Part not found.')
    return row


def owner(c, id, user=None):
    b = c.execute('SELECT * FROM boms WHERE id=?', (int(id),)).fetchone()
    if not b:
        raise ValueError('BOM not found.')
    p = part(c, b['assembly_id'])
    if not permissions.unlocked(user, p):
        raise ValueError('Only draft assembly BOMs can be edited. Create a new revision.')
    return p


def cycle(c, parent, child):
    # Edges reference exact part revisions; recursive UNION terminates even if
    # the structure already contains a loop.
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
            raise ValueError('Create a draft revision to create a BOM.')
        existing = c.execute('SELECT id FROM boms WHERE assembly_id=?', (p['id'],)).fetchone()
        if existing:
            return {'id': existing[0]}
        name = 'BOM ' + p['ipn']
        suffix = 0
        while c.execute('SELECT 1 FROM boms WHERE name=?', (name,)).fetchone():
            suffix += 1
            name = 'BOM ' + p['ipn'] + ' ' + str(suffix)
        cur = c.execute('INSERT INTO boms(name,assembly_id) VALUES (?,?)', (name, p['id']))
        history.log(c, p['id'], user, 'bom_created', bom=name)
        return {'id': cur.lastrowid}
    raise ValueError('Unknown lifecycle action.')
