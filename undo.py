"""Undo one change-log entry on a draft by applying the opposite action.

The opposite action goes through mutate() like any other change, so it needs the
same permission as making that change by hand, and it is logged as an ordinary
entry marked undo_of. An entry can only be undone while the part still looks the
way that change left it; otherwise a later change touched the same thing and must
be undone first. Undoing an undo redoes the change.
"""

import json

import cad
import permissions

# Supplier entry fields (parts.OFFER_FIELDS; parts imports this module).
OFFER_FIELDS = (
    'supplier',
    'sku',
    'price',
    'currency',
    'url',
    'cem_id',
    'preferred',
    'rot_offset',
    'x_offset',
    'y_offset',
    'notes',
)
LATER = 'This has been changed again since. Undo the later change first.'
# The permission (see permissions.allowed) needed to undo each kind of change.
PERMISSION = {
    'edited': 'edit',
    'supplier_added': 'suppliers',
    'supplier_removed': 'suppliers',
    'supplier_changed': 'suppliers',
    'cem_linked': 'suppliers',
    'cem_unlinked': 'suppliers',
    'bom_line_added': 'edit',
    'bom_line_changed': 'edit',
    'bom_line_removed': 'edit',
    'bom_cleared': 'edit',
    'cad_added': 'edit',
    'cad_changed': 'edit',
    'cad_removed': 'edit',
    'attachment_added': 'delete_attachments',
    'attachment_deleted': 'restore_attachments',
    'attachment_restored': 'delete_attachments',
    'attachment_kind': 'attach',
}
# Details an entry needs before it can be undone. Entries logged before undo
# existed may lack them.
REQUIRED = {
    'supplier_added': 'offer_id',
    'supplier_removed': 'cem_id',
    'bom_cleared': 'lines',
    'cad_removed': 'symbol',
    'attachment_added': 'id',
    'attachment_deleted': 'id',
    'attachment_restored': 'id',
}


def undoable(event, details):
    return event in PERMISSION and (event not in REQUIRED or REQUIRED[event] in details)


def mark(user, part, entries):
    """Add can_undo and undone_by to change-log entries, for the part details view."""
    undone = {e['details']['undo_of']: e['username'] for e in entries if 'undo_of' in e['details']}
    allowed = permissions.allowed(user, part) if part else {}
    for e in entries:
        needed = PERMISSION.get(e['event'])
        if 'agent_edit' in e['details'].get('changes', {}):
            needed = 'share'
        e['undone_by'] = undone.get(e['id'])
        e['can_undo'] = bool(
            part
            and permissions.unlocked(user, part)
            and undoable(e['event'], e['details'])
            and allowed.get(needed)
            and e['id'] not in undone
        )
    return entries


def bom_line(c, part, ipn):
    return c.execute(
        'SELECT l.*,b.id AS bom FROM lines l JOIN boms b ON b.id=l.bom_id '
        'JOIN parts p ON p.id=l.part_id WHERE b.assembly_id=? AND p.ipn=?',
        (part['id'], ipn),
    ).fetchone()


def add_line(c, part, line):
    bom = c.execute('SELECT id FROM boms WHERE assembly_id=?', (part['id'],)).fetchone()
    child = c.execute('SELECT id FROM parts WHERE ipn=?', (line['part'],)).fetchone()
    if not bom:
        raise ValueError(LATER)
    if not child:
        raise ValueError(f'{line["part"]} no longer exists, so its BOM line cannot be restored.')
    return {
        'action': 'line',
        'bom_id': bom['id'],
        'part_id': child['id'],
        'quantity': line['quantity'],
        'refs': line['refs'],
    }


def mapping(c, part, label):
    return c.execute(
        'SELECT * FROM cad_mappings WHERE part_id=? AND label=?', (part['id'], label)
    ).fetchone()


def unchanged(row, changes):
    """True if `row` still holds the new value of every change."""
    return row is not None and all(row[k] == new for k, (old, new) in changes.items())


def opposite(c, event, d, part):
    """The actions that reverse one entry, after checking nothing has changed it since."""
    if event == 'edited':
        if not unchanged(part, d['changes']):
            raise ValueError(LATER)
        return [{'action': 'part', 'id': part['id'], **{k: v[0] for k, v in d['changes'].items()}}]
    if event == 'supplier_added':
        if not c.execute(
            'SELECT 1 FROM offers WHERE id=? AND part_id=?', (d['offer_id'], part['id'])
        ).fetchone():
            raise ValueError(LATER)
        return [{'action': 'remove_offer', 'id': d['offer_id']}]
    if event == 'supplier_removed':
        return [{'action': 'offer', 'part_id': part['id'], **{k: d[k] for k in OFFER_FIELDS}}]
    if event == 'supplier_changed':
        row = c.execute(
            'SELECT * FROM offers WHERE id=? AND part_id=?', (d['offer_id'], part['id'])
        ).fetchone()
        if not unchanged(row, d['changes']):
            raise ValueError(LATER)
        values = {k: row[k] for k in OFFER_FIELDS}
        values.update({k: v[0] for k, v in d['changes'].items()})
        return [{'action': 'offer', 'part_id': part['id'], 'id': row['id'], **values}]
    if event in ('cem_linked', 'cem_unlinked'):
        linked = c.execute(
            'SELECT 1 FROM part_cems WHERE part_id=? AND cem_id=?', (part['id'], d['cem_id'])
        ).fetchone()
        if bool(linked) != (event == 'cem_linked'):
            raise ValueError(LATER)
        action = 'cem_unlink' if event == 'cem_linked' else 'cem_link'
        return [{'action': action, 'part_id': part['id'], 'cem_id': d['cem_id']}]
    if event == 'attachment_kind':
        row = c.execute(
            'SELECT * FROM attachments WHERE id=? AND part_id=?', (d['id'], part['id'])
        ).fetchone()
        if not unchanged(row, d['changes']):
            raise ValueError(LATER)
        return [{'action': 'attachment_kind', 'id': d['id'], 'kind': d['changes']['kind'][0]}]
    if event == 'bom_line_added':
        line = bom_line(c, part, d['part'])
        if not line or (line['quantity'], line['refs']) != (d['quantity'], d['refs']):
            raise ValueError(LATER)
        return [{'action': 'remove_line', 'id': line['id']}]
    if event == 'bom_line_changed':
        line = bom_line(c, part, d['part'])
        if not unchanged(line, d['changes']):
            raise ValueError(LATER)
        values = {'quantity': line['quantity'], 'refs': line['refs']}
        values.update({k: v[0] for k, v in d['changes'].items()})
        return [{'action': 'line', 'bom_id': line['bom'], 'part_id': line['part_id'], **values}]
    if event == 'bom_line_removed':
        if bom_line(c, part, d['part']):
            raise ValueError(LATER)
        return [add_line(c, part, d)]
    if event == 'bom_cleared':
        if c.execute(
            'SELECT 1 FROM lines l JOIN boms b ON b.id=l.bom_id WHERE b.assembly_id=?',
            (part['id'],),
        ).fetchone():
            raise ValueError('Remove or undo the BOM lines added since, then undo this.')
        return [add_line(c, part, line) for line in d['lines']]
    if event == 'cad_added':
        row = mapping(c, part, d['label'])
        if not row or any(row[k] != d[k] for k in cad.COLUMNS):
            raise ValueError(LATER)
        return [{'action': 'cad_remove', 'part_id': part['id'], 'id': row['id']}]
    if event == 'cad_changed':
        row = mapping(c, part, d['changes'].get('label', [None, d['label']])[1])
        if not unchanged(row, d['changes']):
            raise ValueError(LATER)
        old = {k: v[0] for k, v in d['changes'].items()}
        return [{'action': 'cad_save', 'part_id': part['id'], 'id': row['id'], **old}]
    if event == 'cad_removed':
        if mapping(c, part, d['label']):
            raise ValueError(LATER)
        return [{'action': 'cad_save', 'part_id': part['id'], **{k: d[k] for k in cad.COLUMNS}}]
    # Attachments: deleting is reversible, so each event has a simple opposite.
    row = c.execute(
        'SELECT deleted FROM attachments WHERE id=? AND part_id=?', (d['id'], part['id'])
    ).fetchone()
    deleted = event == 'attachment_deleted'
    if not row or bool(row['deleted']) != deleted:
        raise ValueError(LATER)
    return [{'action': 'restore_attachment' if deleted else 'delete_attachment', 'id': d['id']}]


def undo(c, d, user, mutate):
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    entry = c.execute('SELECT * FROM part_history WHERE id=?', (int(d['id']),)).fetchone()
    if not entry:
        raise ValueError('Change not found.')
    part = c.execute('SELECT * FROM parts WHERE id=?', (entry['part_id'],)).fetchone()
    if not part or part['ipn'] != entry['ipn']:
        raise ValueError('This part has been deleted.')
    if not permissions.unlocked(user, part):
        raise ValueError('Changes can only be undone while the part is a draft.')
    details = json.loads(entry['details'])
    if not undoable(entry['event'], details):
        raise ValueError('This change cannot be undone.')
    last = c.execute('SELECT COALESCE(MAX(id),0) FROM part_history').fetchone()[0]
    for action in opposite(c, entry['event'], details, part):
        mutate(c, action, user)
    c.execute(
        "UPDATE part_history SET details=json_set(details,'$.undo_of',?) WHERE id>?",
        (entry['id'], last),
    )
    return {'ok': True}
