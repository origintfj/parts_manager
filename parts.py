"""Part, stock, supplier and BOM-line actions, plus dispatch to the other modules."""

from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

import accounts
import cad
import lifecycle
import structure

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


def save_part(c, d, user):
    begin(c)
    if d.get('id'):
        if lifecycle.part(c, d['id'])['lifecycle'] != 'draft':
            raise ValueError(
                'Released or obsolete specifications are locked. Create a new revision.'
            )
        current = c.execute('SELECT * FROM parts WHERE id=?', (d['id'],)).fetchone()
        if not current:
            raise ValueError('Part not found.')
        # Fields left out of the request keep their current values.
        kept = {k: current[k] for k in [*TEXT_FIELDS, 'minimum']}
        d = {**kept, **d, 'ipn': current['ipn']}
    else:
        ipn, prefix_id, number, revision = accounts.allocate(c, d)
        d = {**d, 'ipn': ipn}
    values = {k: clean(d, k, k == 'ipn') for k in TEXT_FIELDS}
    values['minimum'] = integer(d.get('minimum', 0))
    if d.get('id'):
        if not c.execute('SELECT 1 FROM parts WHERE id=?', (d['id'],)).fetchone():
            raise ValueError('Part not found.')
        assignments = ','.join(k + '=?' for k in values)
        c.execute(f'UPDATE parts SET {assignments} WHERE id=?', [*values.values(), d['id']])
        return {'id': d['id']}
    values.update(prefix_id=prefix_id, part_number=number, revision=revision)
    values['created_by'] = user['id'] if user else None
    part_id = insert(c, 'parts', values)
    supplier, sku = clean(d, 'supplier'), clean(d, 'sku')
    if supplier or sku:
        if not supplier:
            raise ValueError('Enter a supplier name for the stock code.')
        insert(c, 'offers', {'part_id': part_id, 'supplier': supplier, 'sku': sku})
    return {'id': part_id}


def duplicate(c, d, user):
    if not user or user['role'] == 'viewer':
        raise PermissionError('Read-only account.')
    begin(c)
    source = lifecycle.part(c, integer(d['source_id'], 1))
    # Only specification fields are inherited; operational records start empty.
    values = {key: d.get(key, source[key]) for key in SPEC_FIELDS}
    prefix_id = d.get('prefix_id', source['prefix_id'])
    result = save_part(c, dict(values, action='part', prefix_id=prefix_id), user)
    ipn = c.execute('SELECT ipn FROM parts WHERE id=?', (result['id'],)).fetchone()[0]
    copy_design(c, source['id'], result['id'], ipn)
    return result


def revision(c, d, user):
    begin(c)
    old = c.execute('SELECT * FROM parts WHERE id=?', (integer(d['id'], 1),)).fetchone()
    if not old or old['prefix_id'] is None:
        raise ValueError('Only numbered parts can have new revisions.')
    prefix = c.execute(
        'SELECT * FROM part_prefixes WHERE id=? AND active=1', (old['prefix_id'],)
    ).fetchone()
    if not prefix:
        raise ValueError('The prefix is inactive.')
    rev = c.execute(
        'SELECT MAX(revision)+1 FROM parts WHERE prefix_id=? AND part_number=?',
        (old['prefix_id'], old['part_number']),
    ).fetchone()[0]
    if rev > 99:
        raise ValueError('Revision limit reached.')
    ipn = f'{prefix["code"]}-{old["part_number"]:06d}-{rev:02d}'
    values = {k: old[k] for k in SPEC_FIELDS}
    values.update(ipn=ipn, prefix_id=old['prefix_id'], part_number=old['part_number'], revision=rev)
    values['created_by'] = user['id'] if user else None
    new_id = insert(c, 'parts', values)
    copy_design(c, old['id'], new_id, ipn)
    return {'id': new_id}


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


def add_offer(c, d, user):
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
    insert(
        c,
        'offers',
        {
            'part_id': integer(d['part_id'], 1),
            'supplier': clean(d, 'supplier', True),
            'sku': clean(d, 'sku'),
            'price': price,
            'currency': clean(d, 'currency', True),
            'url': url,
        },
    )
    return {'ok': True}


def remove_offer(c, d, user):
    c.execute('DELETE FROM offers WHERE id=?', (integer(d['id'], 1),))
    return {'ok': True}


def legacy_bom(c, d, user):
    raise ValueError('Create a BOM from an assembly part instead.')


def save_line(c, d, user):
    begin(c)
    parent = lifecycle.owner(c, d['bom_id'])
    child = lifecycle.part(c, d['part_id'])
    existing = c.execute(
        'SELECT 1 FROM lines WHERE bom_id=? AND part_id=?', (d['bom_id'], child['id'])
    ).fetchone()
    if child['lifecycle'] == 'obsolete' and not existing:
        raise ValueError('Obsolete parts cannot be added to new BOM lines.')
    if lifecycle.cycle(c, parent['id'], child['id']):
        raise ValueError('Circular assembly BOMs are not allowed.')
    c.execute(
        'INSERT INTO lines(bom_id,part_id,quantity,refs) VALUES (?,?,?,?) '
        'ON CONFLICT(bom_id,part_id) DO UPDATE SET quantity=excluded.quantity,refs=excluded.refs',
        (
            integer(d['bom_id'], 1),
            integer(d['part_id'], 1),
            integer(d['quantity'], 1),
            clean(d, 'refs'),
        ),
    )
    return {'ok': True}


def remove_line(c, d, user):
    begin(c)
    line_id = integer(d['id'], 1)
    line = c.execute('SELECT bom_id FROM lines WHERE id=?', (line_id,)).fetchone()
    if not line:
        raise ValueError('BOM line not found.')
    lifecycle.owner(c, line[0])
    c.execute('DELETE FROM lines WHERE id=?', (line_id,))
    return {'ok': True}


ACTIONS = {
    'part': save_part,
    'duplicate': duplicate,
    'revision': revision,
    'stock': adjust_stock,
    'offer': add_offer,
    'remove_offer': remove_offer,
    'bom': legacy_bom,
    'line': save_line,
    'remove_line': remove_line,
    'lifecycle': lifecycle.action,
    'assembly_bom': lifecycle.action,
    'settings': structure.configure,
    'user': accounts.action,
    'prefix': accounts.action,
    'remove_prefix': accounts.action,
    'password': accounts.action,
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
}
# Actions about the drafter's own account, allowed as for every role.
DRAFTER_SELF_SERVICE = ('password', 'token_create', 'token_revoke')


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


def require_own_part(c, user, part_id):
    """Drafters may only change parts they created. Other roles are not restricted here."""
    if not user or user['role'] != 'drafter':
        return
    creator = part_id is not None and scalar(c, 'SELECT created_by FROM parts WHERE id=?', part_id)
    if creator != user['id']:
        raise PermissionError('Drafters can only change parts they created.')


def check_drafter(c, d, user):
    action = d['action']
    if action in DRAFTER_SELF_SERVICE or (action == 'part' and not d.get('id')):
        return
    if action == 'lifecycle':
        raise PermissionError('Only editors and administrators can release or obsolete parts.')
    target = PART_TARGETS.get(action)
    if not target:
        raise PermissionError('Drafters cannot do this. Ask an editor or administrator.')
    require_own_part(c, user, target(c, d))


def mutate(c, d, user=None):
    """Apply one action from the web UI or CSV import. Raises on invalid input."""
    handler = ACTIONS.get(d.get('action'))
    if not handler:
        raise ValueError('Unknown action.')
    if user and user['role'] == 'drafter':
        check_drafter(c, d, user)
    return handler(c, d, user)
