"""Per-part change log, plus the schema 10 upgrade that introduced it.

Entries keep the part number as text and have no foreign key to parts, so the
history of a deleted draft survives it. Stock adjustments are not logged here:
they have their own history in the movements table.
"""

import json


def log(c, part_id, user, event, **details):
    ipn = c.execute('SELECT ipn FROM parts WHERE id=?', (part_id,)).fetchone()[0]
    c.execute(
        'INSERT INTO part_history(part_id,ipn,user_id,event,details) VALUES (?,?,?,?,?)',
        (part_id, ipn, user['id'] if user else None, event, json.dumps(details)),
    )


def changes(old, new, keys):
    """{key: [old, new]} for each of `keys` whose value differs."""
    return {k: [old[k], new[k]] for k in keys if old[k] != new[k]}


def entries(c, part_id=None, ipn=None, limit=100, offset=0):
    """Newest first. Filter by part id, or by part number (which includes deleted drafts)."""
    where, args = [], []
    if part_id is not None:
        # Part ids of deleted drafts can be reused; part numbers never are.
        where.append('h.part_id=? AND h.ipn=(SELECT ipn FROM parts WHERE id=?)')
        args += [part_id, part_id]
    if ipn:
        where.append('h.ipn=? COLLATE NOCASE')
        args.append(ipn)
    sql = (
        'SELECT h.id,h.part_id,h.ipn,h.event,h.details,h.created,u.username '
        'FROM part_history h LEFT JOIN users u ON u.id=h.user_id'
        + (' WHERE ' + ' AND '.join(where) if where else '')
        + ' ORDER BY h.id DESC LIMIT ? OFFSET ?'
    )
    return [
        {**dict(r), 'details': json.loads(r['details'])}
        for r in c.execute(sql, [*args, limit, offset])
    ]
