"""Per-part change log, plus the schema 10 upgrade that introduced it.

Entries keep the part number as text and have no foreign key to parts, so the
history of a deleted draft survives it. Stock adjustments are not logged here:
they have their own history in the movements table.
"""

import json


def migrate(c):
    """Schema 10: change log, soft-deleted attachments, reserved part numbers, agent_edit."""
    if c.execute('PRAGMA user_version').fetchone()[0] >= 10:
        return
    statements = [
        'ALTER TABLE parts ADD COLUMN agent_edit INTEGER NOT NULL DEFAULT 0 '
        'CHECK(agent_edit IN (0,1))',
        'ALTER TABLE attachments ADD COLUMN deleted TEXT',
        'ALTER TABLE attachments ADD COLUMN deleted_by INTEGER REFERENCES users(id)',
        """CREATE TABLE part_history (
          id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL, ipn TEXT NOT NULL,
          user_id INTEGER REFERENCES users(id), event TEXT NOT NULL,
          details TEXT NOT NULL DEFAULT '{}',
          created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')))""",
        'CREATE INDEX part_history_part ON part_history(part_id)',
        'CREATE INDEX part_history_ipn ON part_history(ipn COLLATE NOCASE)',
        # Part numbers of deleted drafts. They are never allocated again.
        """CREATE TABLE retired_ipns (
          ipn TEXT PRIMARY KEY, prefix_id INTEGER, part_number INTEGER, revision INTEGER,
          deleted TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')))""",
        'PRAGMA user_version=10',
    ]
    # One transaction, so a failed upgrade leaves the database as it was.
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    try:
        for sql in statements:
            c.execute(sql)
        c.commit()
    except Exception:
        c.rollback()
        raise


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
