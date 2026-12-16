"""Part, stock, supplier and BOM-line actions, plus dispatch to the other modules."""

import math
import secrets
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

import accounts
import cad
import cems
import history
import images
import lifecycle
import permissions
import structure
import undo

# Specification fields copied by duplicate and new revision.
SPEC_FIELDS = [
    'mpn',
    'manufacturer',
    'description',
    'category',
    'package',
    'parameters',
    'notes',
    'minimum',
    'exclude_from_bom',
]
# Text fields saved by the part form (minimum is validated separately).
TEXT_FIELDS = [
    'ipn',
    'mpn',
    'manufacturer',
    'description',
    'category',
    'package',
    'parameters',
    'notes',
]


def integer(v, minimum=0):
    if isinstance(v, bool) or str(v).strip() != str(int(v)) or int(v) < minimum:
        raise ValueError(f'Enter a whole number of at least {minimum}.')
    return int(v)


def clean(d, k, required=False):
    s = str(d.get(k, '')).strip()
    if len(s) > 10000 or (required and not s):
        raise ValueError('Check the ' + k + ' field.')
    return s


def begin(c):
    """Take the write lock unless the caller already opened a transaction."""
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')


def insert(c, table, values):
    columns = ','.join(values)
    placeholders = ','.join('?' for _ in values)
    return c.execute(
        f'INSERT INTO {table} ({columns}) VALUES ({placeholders})', list(values.values())
    ).lastrowid


def copy_design(c, source_id, new_id, ipn):
    """Copy the BOM (as new line records) and CAD mappings of one part to another."""
    source = c.execute('SELECT * FROM boms WHERE assembly_id=?', (source_id,)).fetchone()
    if source:
        name = 'BOM ' + ipn
        while c.execute('SELECT 1 FROM boms WHERE name=?', (name,)).fetchone():
            name += ' copy'
        bom_id = insert(c, 'boms', {'name': name, 'notes': source['notes'], 'assembly_id': new_id})
        c.execute(
            'INSERT INTO lines(bom_id,part_id,quantity,refs) '
            'SELECT ?,part_id,quantity,refs FROM lines WHERE bom_id=?',
            (bom_id, source['id']),
        )
    cad.copy(c, source_id, new_id)
    c.execute(
        'INSERT INTO part_cems(part_id,cem_id) SELECT ?,cem_id FROM part_cems WHERE part_id=?',
        (new_id, source_id),
    )


def save_part(c, d, user, origin=None):
    """Create a part, or edit a draft. `origin` is logged with a new part (e.g. its source)."""
    begin(c)
    current = None
    if d.get('id'):
        current = lifecycle.part(c, d['id'])
        if not permissions.unlocked(user, current):
            raise ValueError(
                'Released or obsolete specifications are locked. Create a new revision.'
            )
        # Fields left out of the request keep their current values.
        kept = {k: current[k] for k in [*TEXT_FIELDS, 'minimum', 'agent_edit', 'exclude_from_bom']}
        d = {**kept, **d, 'ipn': current['ipn']}
    else:
        ipn, prefix_id, number, revision = accounts.allocate(c, d)
        # A new part takes its prefix's default unless the request says otherwise.
        default = c.execute(
            'SELECT exclude_from_bom FROM part_prefixes WHERE id=?', (prefix_id,)
        ).fetchone()[0]
        d = {'exclude_from_bom': default, **d, 'ipn': ipn}
    values = {k: clean(d, k, k == 'ipn') for k in TEXT_FIELDS}
    values['minimum'] = integer(d.get('minimum', 0))
    values['exclude_from_bom'] = cad.flag(d, 'exclude_from_bom')
    values['agent_edit'] = cad.flag(d, 'agent_edit')
    if values['agent_edit'] != (current['agent_edit'] if current else 0) and (
        user and user['role'] not in permissions.STAFF
    ):
        raise PermissionError(permissions.DENIED['share'])
    if current:
        assignments = ','.join(k + '=?' for k in values)
        c.execute(f'UPDATE parts SET {assignments} WHERE id=?', [*values.values(), current['id']])
        changed = history.changes(current, values, [*values])
        if changed:
            history.log(c, current['id'], user, 'edited', changes=changed)
        return {'id': current['id']}
    values.update(prefix_id=prefix_id, part_number=number, revision=revision)
    values['created_by'] = user['id'] if user else None
    part_id = insert(c, 'parts', values)
    fields = {k: values[k] for k in [*TEXT_FIELDS[1:], 'minimum', 'exclude_from_bom'] if values[k]}
    history.log(c, part_id, user, 'created', **(origin or {}), fields=fields)
    supplier, sku = clean(d, 'supplier'), clean(d, 'sku')
    if supplier or sku:
        if not supplier:
            raise ValueError('Enter a supplier name for the stock code.')
        offer_id = insert(c, 'offers', {'part_id': part_id, 'supplier': supplier, 'sku': sku})
        history.log(
            c, part_id, user, 'supplier_added', offer_id=offer_id, supplier=supplier, sku=sku
        )
    return {'id': part_id}


def save_notes(c, d, user):
    """Change only a part's notes. Unlike the rest of the specification, staff can still do
    this after release (permission 'notes'), since notes do not change what is built."""
    begin(c)
    part = lifecycle.part(c, d['id'])
    notes = clean(d, 'notes')
    c.execute('UPDATE parts SET notes=? WHERE id=?', (notes, part['id']))
    changed = history.changes(part, {'notes': notes}, ['notes'])
    if changed:
        history.log(c, part['id'], user, 'edited', changes=changed)
    return {'id': part['id']}


def duplicate(c, d, user):
    if not user or user['role'] == 'viewer':
        raise PermissionError('Read-only account.')
    begin(c)
    source = lifecycle.part(c, integer(d['source_id'], 1))
    # Only specification fields are inherited; operational records start empty.
    values = {key: d.get(key, source[key]) for key in SPEC_FIELDS}
    prefix_id = d.get('prefix_id', source['prefix_id'])
    result = save_part(
        c,
        dict(values, action='part', prefix_id=prefix_id),
        user,
        {'duplicated_from': source['ipn']},
    )
    ipn = c.execute('SELECT ipn FROM parts WHERE id=?', (result['id'],)).fetchone()[0]
    copy_design(c, source['id'], result['id'], ipn)
    return result


def revision(c, d, user):
    begin(c)
    old = c.execute('SELECT * FROM parts WHERE id=?', (integer(d['id'], 1),)).fetchone()
    if not old:
        raise ValueError('Part not found.')
    prefix = c.execute(
        'SELECT * FROM part_prefixes WHERE id=? AND active=1', (old['prefix_id'],)
    ).fetchone()
    if not prefix:
        raise ValueError('The prefix is inactive.')
    # Revisions of deleted drafts stay reserved, so a number never means two parts.
    rev = c.execute(
        'SELECT MAX(revision)+1 FROM (SELECT revision FROM parts WHERE prefix_id=?1 '
        'AND part_number=?2 UNION ALL SELECT revision FROM retired_ipns '
        'WHERE prefix_id=?1 AND part_number=?2)',
        (old['prefix_id'], old['part_number']),
    ).fetchone()[0]
    if rev > 99:
        raise ValueError('Revision limit reached.')
    ipn = f'{prefix["code"]}-{old["part_number"]:06d}-{rev:02d}'
    values = {k: old[k] for k in SPEC_FIELDS}
    values.update(ipn=ipn, prefix_id=old['prefix_id'], part_number=old['part_number'], revision=rev)
    values['created_by'] = user['id'] if user else None
    new_id = insert(c, 'parts', values)
    history.log(c, new_id, user, 'created', revision_of=old['ipn'])
    copy_design(c, old['id'], new_id, ipn)
    # Supplier entries carry over with their CEM corrections: a new revision is usually
    # bought and placed the same way.
    columns = ','.join(OFFER_FIELDS)
    c.execute(
        f'INSERT INTO offers(part_id,{columns}) SELECT ?,{columns} FROM offers '
        'WHERE part_id=? ORDER BY id',
        (new_id, old['id']),
    )
    # Files are locked on release, so a new revision starts with the old one's files.
    # Each copy gets its own stored file (app.py writes it), so deleting one is safe.
    copies = []
    for f in c.execute(
        'SELECT name,stored FROM attachments WHERE part_id=? AND deleted IS NULL ORDER BY id',
        (old['id'],),
    ).fetchall():
        stored = secrets.token_hex(24)
        insert(c, 'attachments', {'part_id': new_id, 'name': f['name'], 'stored': stored})
        copies.append([f['stored'], stored])
    return {'id': new_id, 'copy_files': copies, 'copy_images': images.copy(c, old['id'], new_id)}


def adjust_stock(c, d, user):
    part = integer(d['part_id'], 1)
    location = clean(d, 'location', True)
    delta = integer(d['delta'], -1000000000)
    if not delta:
        raise ValueError('Adjustment cannot be zero.')
    reason = clean(d, 'reason', True)
    begin(c)
    old = c.execute(
        'SELECT quantity FROM stock WHERE part_id=? AND location=?', (part, location)
    ).fetchone()
    new = (old['quantity'] if old else 0) + delta
    if new < 0:
        raise ValueError('This would make stock negative at that location.')
    c.execute(
        'INSERT INTO stock VALUES (?,?,?) '
        'ON CONFLICT(part_id,location) DO UPDATE SET quantity=excluded.quantity',
        (part, location, new),
    )
    insert(
        c,
        'movements',
        {
            'part_id': part,
            'location': location,
            'delta': delta,
            'reason': reason,
            'user_id': user['id'] if user else None,
        },
    )
    return {'ok': True}


# Supplier entry fields, as logged and restored by undo.
OFFER_FIELDS = undo.OFFER_FIELDS
# Placement corrections on a supplier entry linked to a CEM: (largest magnitude, unit).
OFFSET_LIMITS = {'rot_offset': (360, 'degrees'), 'x_offset': (100, 'mm'), 'y_offset': (100, 'mm')}


def offset(d, key):
    limit, unit = OFFSET_LIMITS[key]
    raw = str(d.get(key, '') or '0').strip()
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f'Enter a number for {key.replace("_", " ")}.') from None
    if not math.isfinite(value) or abs(value) > limit:
        raise ValueError(
            f'{key.replace("_", " ").capitalize()} must be from -{limit} to {limit} {unit}.'
        )
    return value


def save_offer(c, d, user):
    """Add a supplier entry, or change one (with `id`). Entries linked to a CEM also carry
    that CEM's placement corrections; one of several for the same CEM can be preferred."""
    url = clean(d, 'url')
    if url and urlparse(url).scheme not in ('http', 'https'):
        raise ValueError('Use an http or https supplier URL.')
    price = clean(d, 'price')
    if price:
        try:
            value = Decimal(price)
        except InvalidOperation:
            raise ValueError('Enter a valid price.') from None
        if not value.is_finite() or value < 0:
            raise ValueError('Price must be nonnegative.')
    offer = {
        'part_id': integer(d['part_id'], 1),
        'supplier': clean(d, 'supplier', True),
        'sku': clean(d, 'sku'),
        'price': price,
        'currency': clean(d, 'currency', True),
        'url': url,
        'cem_id': integer(d['cem_id'], 1) if str(d.get('cem_id') or '').strip() else None,
        'preferred': cad.flag(d, 'preferred'),
        'notes': clean(d, 'notes'),
    }
    for key in OFFSET_LIMITS:
        offer[key] = offset(d, key) if offer['cem_id'] else 0.0
    if not offer['cem_id']:
        offer['preferred'] = 0
    begin(c)
    lifecycle.part(c, offer['part_id'])
    if offer['cem_id']:
        cems.cem_row(c, offer['cem_id'])
    old = None
    if d.get('id'):
        old = c.execute(
            'SELECT * FROM offers WHERE id=? AND part_id=?', (integer(d['id'], 1), offer['part_id'])
        ).fetchone()
        if not old:
            raise ValueError('Supplier entry not found.')
    if offer['preferred']:
        # Only one preferred entry per CEM.
        for other in c.execute(
            'SELECT * FROM offers WHERE part_id=? AND cem_id=? AND preferred=1 AND id!=?',
            (offer['part_id'], offer['cem_id'], old['id'] if old else 0),
        ).fetchall():
            c.execute('UPDATE offers SET preferred=0 WHERE id=?', (other['id'],))
            history.log(
                c,
                offer['part_id'],
                user,
                'supplier_changed',
                offer_id=other['id'],
                supplier=other['supplier'],
                sku=other['sku'],
                changes={'preferred': [1, 0]},
            )
    part_id = offer.pop('part_id')
    if old:
        assignments = ','.join(k + '=?' for k in offer)
        c.execute(f'UPDATE offers SET {assignments} WHERE id=?', [*offer.values(), old['id']])
        changed = history.changes(old, offer, OFFER_FIELDS)
        if changed:
            history.log(
                c,
                part_id,
                user,
                'supplier_changed',
                offer_id=old['id'],
                supplier=offer['supplier'],
                sku=offer['sku'],
                changes=changed,
            )
        return {'ok': True, 'id': old['id']}
    offer_id = insert(c, 'offers', {'part_id': part_id, **offer})
    history.log(c, part_id, user, 'supplier_added', offer_id=offer_id, **offer)
    return {'ok': True, 'id': offer_id}


def remove_offer(c, d, user):
    begin(c)
    offer = c.execute('SELECT * FROM offers WHERE id=?', (integer(d['id'], 1),)).fetchone()
    if not offer:
        raise ValueError('Supplier entry not found.')
    c.execute('DELETE FROM offers WHERE id=?', (offer['id'],))
    fields = {k: offer[k] for k in OFFER_FIELDS}
    history.log(c, offer['part_id'], user, 'supplier_removed', **fields)
    return {'ok': True}


def save_line(c, d, user):
    begin(c)
    parent = lifecycle.owner(c, d['bom_id'], user)
    child = lifecycle.part(c, d['part_id'])
    existing = c.execute(
        'SELECT 1 FROM lines WHERE bom_id=? AND part_id=?', (d['bom_id'], child['id'])
    ).fetchone()
    if child['lifecycle'] == 'obsolete' and not existing:
        raise ValueError('Obsolete parts cannot be added to new BOM lines.')
    if lifecycle.cycle(c, parent['id'], child['id']):
        raise ValueError('Circular assembly BOMs are not allowed.')
    line = {'quantity': integer(d['quantity'], 1), 'refs': clean(d, 'refs')}
    old = c.execute(
        'SELECT quantity,refs FROM lines WHERE bom_id=? AND part_id=?',
        (integer(d['bom_id'], 1), child['id']),
    ).fetchone()
    c.execute(
        'INSERT INTO lines(bom_id,part_id,quantity,refs) VALUES (?,?,?,?) '
        'ON CONFLICT(bom_id,part_id) DO UPDATE SET quantity=excluded.quantity,refs=excluded.refs',
        (integer(d['bom_id'], 1), child['id'], line['quantity'], line['refs']),
    )
    if not old:
        history.log(c, parent['id'], user, 'bom_line_added', part=child['ipn'], **line)
    elif history.changes(old, line, line):
        changed = history.changes(old, line, line)
        history.log(c, parent['id'], user, 'bom_line_changed', part=child['ipn'], changes=changed)
    return {'ok': True}


def remove_line(c, d, user):
    begin(c)
    line_id = integer(d['id'], 1)
    line = c.execute(
        'SELECT l.bom_id,l.quantity,l.refs,p.ipn FROM lines l JOIN parts p ON p.id=l.part_id '
        'WHERE l.id=?',
        (line_id,),
    ).fetchone()
    if not line:
        raise ValueError('BOM line not found.')
    parent = lifecycle.owner(c, line['bom_id'], user)
    c.execute('DELETE FROM lines WHERE id=?', (line_id,))
    history.log(
        c,
        parent['id'],
        user,
        'bom_line_removed',
        part=line['ipn'],
        quantity=line['quantity'],
        refs=line['refs'],
    )
    return {'ok': True}


def delete_part(c, d, user):
    """Delete a draft (or, for a super administrator, any part) that is not used in a BOM
    and has no stock records. Its part number is never reused."""
    begin(c)
    part = lifecycle.part(c, integer(d['id'], 1))
    if not permissions.unlocked(user, part):
        raise ValueError('Only drafts can be deleted. Mark released parts obsolete instead.')
    used = [
        r[0]
        for r in c.execute(
            'SELECT DISTINCT COALESCE(p.ipn,b.name) FROM lines l JOIN boms b ON b.id=l.bom_id '
            'LEFT JOIN parts p ON p.id=b.assembly_id WHERE l.part_id=?',
            (part['id'],),
        )
    ]
    if used:
        raise ValueError(
            f'{part["ipn"]} is used in: ' + ', '.join(used) + '. Remove it from those BOMs first.'
        )
    if c.execute(
        'SELECT 1 FROM stock WHERE part_id=?1 UNION SELECT 1 FROM movements WHERE part_id=?1',
        (part['id'],),
    ).fetchone():
        raise ValueError(f'{part["ipn"]} has stock records, so it cannot be deleted.')
    files = c.execute(
        'SELECT name,stored FROM attachments WHERE part_id=?', (part['id'],)
    ).fetchall()
    image_files = [
        r[0] for r in c.execute('SELECT stored FROM images WHERE part_id=?', (part['id'],))
    ]
    fields = {k: part[k] for k in [*TEXT_FIELDS[1:], 'minimum', 'exclude_from_bom'] if part[k]}
    history.log(
        c, part['id'], user, 'deleted', fields=fields, attachments=[f['name'] for f in files]
    )
    c.execute(
        'INSERT INTO retired_ipns(ipn,prefix_id,part_number,revision) VALUES (?,?,?,?)',
        (part['ipn'], part['prefix_id'], part['part_number'], part['revision']),
    )
    c.execute('DELETE FROM boms WHERE assembly_id=?', (part['id'],))  # Lines cascade.
    for table in (
        'cad_mappings',
        'offers',
        'attachments',
        'images',
        'lifecycle_events',
        'part_cems',
    ):
        c.execute(f'DELETE FROM {table} WHERE part_id=?', (part['id'],))
    c.execute('DELETE FROM parts WHERE id=?', (part['id'],))
    # app.py removes these files once the deletion is committed.
    return {
        'ok': True,
        'deleted': part['ipn'],
        'files': [f['stored'] for f in files],
        'image_files': image_files,
    }


FILES_LOCKED = 'Files on released parts are locked. Create a new revision to change them.'


def attachment(c, d, user):
    row = c.execute(
        'SELECT a.*,p.lifecycle FROM attachments a JOIN parts p ON p.id=a.part_id WHERE a.id=?',
        (integer(d['id'], 1),),
    ).fetchone()
    if not row:
        raise ValueError('File not found.')
    if not permissions.unlocked(user, row):
        raise ValueError(FILES_LOCKED)
    return row


def delete_attachment(c, d, user):
    """Hide a file from its part. The file stays on disk so an administrator can restore it."""
    begin(c)
    row = attachment(c, d, user)
    if row['deleted']:
        raise ValueError('This file is already deleted.')
    c.execute(
        "UPDATE attachments SET deleted=strftime('%Y-%m-%dT%H:%M:%SZ','now'),deleted_by=? "
        'WHERE id=?',
        (user['id'] if user else None, row['id']),
    )
    history.log(c, row['part_id'], user, 'attachment_deleted', id=row['id'], name=row['name'])
    return {'ok': True}


def attachment_kind(c, d, user):
    """Say what a file is (for example the position file that CEM exports read)."""
    begin(c)
    row = attachment(c, d, user)
    kind = str(d.get('kind', '')).strip()
    if kind not in cems.ATTACHMENT_KINDS:
        raise ValueError('Unknown file type.')
    if kind != row['kind']:
        c.execute('UPDATE attachments SET kind=? WHERE id=?', (kind, row['id']))
        history.log(
            c,
            row['part_id'],
            user,
            'attachment_kind',
            id=row['id'],
            name=row['name'],
            changes={'kind': [row['kind'], kind]},
        )
    return {'ok': True}


def restore_attachment(c, d, user):
    begin(c)
    row = attachment(c, d, user)
    if not row['deleted']:
        raise ValueError('This file is not deleted.')
    c.execute('UPDATE attachments SET deleted=NULL,deleted_by=NULL WHERE id=?', (row['id'],))
    history.log(c, row['part_id'], user, 'attachment_restored', id=row['id'], name=row['name'])
    return {'ok': True}


def image_action(handler):
    def run(c, d, user):
        begin(c)
        return handler(c, d, user)

    return run


ACTIONS = {
    'part': save_part,
    'notes': save_notes,
    'duplicate': duplicate,
    'revision': revision,
    'stock': adjust_stock,
    'offer': save_offer,
    'remove_offer': remove_offer,
    'line': save_line,
    'remove_line': remove_line,
    'delete_part': delete_part,
    'delete_attachment': delete_attachment,
    'restore_attachment': restore_attachment,
    'attachment_kind': attachment_kind,
    'image_delete': image_action(images.delete),
    'image_main': image_action(images.make_main),
    'cem': cems.admin_action,
    'cem_script': cems.admin_action,
    'cem_link': cems.link_action,
    'cem_unlink': cems.link_action,
    'undo': lambda c, d, user: undo.undo(c, d, user, mutate),
    'lifecycle': lifecycle.action,
    'assembly_bom': lifecycle.action,
    'settings': structure.configure,
    'user': accounts.action,
    'prefix': accounts.action,
    'remove_prefix': accounts.action,
    'password': accounts.action,
    'theme': accounts.action,
    'cad_save': cad.action,
    'cad_remove': cad.action,
    'token_create': cad.action,
    'token_revoke': cad.action,
}


def scalar(c, sql, arg):
    row = c.execute(sql, (int(arg),)).fetchone()
    return row[0] if row else None


# For each action on an existing part: how to find that part from the request.
PART_TARGETS = {
    'part': lambda c, d: d['id'],
    'notes': lambda c, d: d['id'],
    'duplicate': lambda c, d: d['source_id'],
    'revision': lambda c, d: d['id'],
    'stock': lambda c, d: d['part_id'],
    'offer': lambda c, d: d['part_id'],
    'remove_offer': lambda c, d: scalar(c, 'SELECT part_id FROM offers WHERE id=?', d['id']),
    'assembly_bom': lambda c, d: d['id'],
    'line': lambda c, d: scalar(c, 'SELECT assembly_id FROM boms WHERE id=?', d['bom_id']),
    'remove_line': lambda c, d: scalar(
        c, 'SELECT b.assembly_id FROM lines l JOIN boms b ON b.id=l.bom_id WHERE l.id=?', d['id']
    ),
    'cad_save': lambda c, d: d['part_id'],
    'cad_remove': lambda c, d: d['part_id'],
    'lifecycle': lambda c, d: d['id'],
    'delete_part': lambda c, d: d['id'],
    'delete_attachment': lambda c, d: scalar(
        c, 'SELECT part_id FROM attachments WHERE id=?', d['id']
    ),
    'restore_attachment': lambda c, d: scalar(
        c, 'SELECT part_id FROM attachments WHERE id=?', d['id']
    ),
    'attachment_kind': lambda c, d: scalar(
        c, 'SELECT part_id FROM attachments WHERE id=?', d['id']
    ),
    'image_delete': lambda c, d: scalar(c, 'SELECT part_id FROM images WHERE id=?', d['id']),
    'image_main': lambda c, d: scalar(c, 'SELECT part_id FROM images WHERE id=?', d['id']),
    'cem_link': lambda c, d: d['part_id'],
    'cem_unlink': lambda c, d: d['part_id'],
    'undo': lambda c, d: scalar(c, 'SELECT part_id FROM part_history WHERE id=?', d['id']),
}
# The permission (see permissions.allowed) each action needs on the part it targets.
ACTION_PERMISSIONS = {
    'part': 'edit',
    'notes': 'notes',
    'duplicate': 'revise',
    'revision': 'revise',
    'stock': 'stock',
    'offer': 'suppliers',
    'remove_offer': 'suppliers',
    'assembly_bom': 'edit',
    'line': 'edit',
    'remove_line': 'edit',
    'cad_save': 'edit',
    'cad_remove': 'edit',
    'lifecycle': 'lifecycle',
    'delete_part': 'delete',
    'delete_attachment': 'delete_attachments',
    'restore_attachment': 'restore_attachments',
    'attachment_kind': 'attach',
    'image_delete': 'images',
    'image_main': 'images',
    'cem_link': 'suppliers',
    'cem_unlink': 'suppliers',
}
# Actions about the drafter's own account, allowed as for every role.
DRAFTER_SELF_SERVICE = ('password', 'theme', 'token_create', 'token_revoke')
# Actions whose handler checks its own permission (administrators only).
ADMIN_ACTIONS = ('cem', 'cem_script')


CREATING_ACTIONS = ('part', 'duplicate', 'revision')


def affected_part(c, d, result=None):
    """The id of the part an action changed or created, or None. Never raises.

    Called before the action (to find e.g. the part of an offer about to be removed)
    and after it with its result (for parts the action created).
    """
    action = d.get('action')
    if result and action in CREATING_ACTIONS and isinstance(result.get('id'), int):
        return result['id']
    try:
        target = PART_TARGETS.get(action)
        return int(target(c, d)) if target else None
    except (ValueError, KeyError, TypeError):
        return None


def check_permission(c, d, user):
    action = d['action']
    if action == 'part' and not d.get('id'):
        return  # Creating a part; viewers are refused before this.
    if action == 'undo':
        return  # The opposite action is checked when undo applies it.
    permission = ACTION_PERMISSIONS.get(action)
    if permission:
        permissions.require(c, user, PART_TARGETS[action](c, d), permission)
    elif user['role'] == 'drafter' and action not in (*DRAFTER_SELF_SERVICE, *ADMIN_ACTIONS):
        raise PermissionError('Drafters cannot do this. Ask an editor or administrator.')


def mutate(c, d, user=None):
    """Apply one action from the web UI or CSV import. Raises on invalid input."""
    handler = ACTIONS.get(d.get('action'))
    if not handler:
        raise ValueError('Unknown action.')
    if user:
        check_permission(c, d, user)
    return handler(c, d, user)
