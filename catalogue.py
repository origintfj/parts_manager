"""Read queries behind the agent-friendly endpoints: /api/me, /api/prefixes, /api/parts."""

import cad
import cems
import history
import images
import permissions
import undo

PART_SELECT = """
SELECT p.*, f.code AS prefix, u.username AS created_by_name,
  COALESCE((SELECT SUM(quantity) FROM stock WHERE part_id=p.id),0) AS quantity
FROM parts p
LEFT JOIN part_prefixes f ON f.id=p.prefix_id
LEFT JOIN users u ON u.id=p.created_by
"""
SUMMARY_FIELDS = (
    'id',
    'ipn',
    'prefix',
    'revision',
    'lifecycle',
    'description',
    'manufacturer',
    'mpn',
    'category',
    'package',
    'quantity',
    'minimum',
    'created_by_name',
    'agent_edit',
    'exclude_from_bom',
)
SEARCH_FIELDS = (
    'p.ipn',
    'p.mpn',
    'p.manufacturer',
    'p.description',
    'p.category',
    'p.package',
    'p.parameters',
    'p.notes',
)
LIFECYCLE_FILTERS = {
    'all': None,
    'current': ('draft', 'active'),
    'draft': ('draft',),
    'active': ('active',),
    'obsolete': ('obsolete',),
}
MAX_LIMIT = 500


def can_do(user, part):
    """Fields describing what `user` may do to `part`, added to every part returned."""
    allowed = permissions.allowed(user, part)
    # can_change: the design (specification, CAD mappings, BOM) may be edited now.
    return {'can_change': allowed['edit'], 'allowed': allowed}


def me(user):
    return {
        'id': user['id'],
        'username': user['username'],
        'role': user['role'],
        'permissions': permissions.PERMISSIONS[user['role']],
        'authenticated_with': 'api_token' if user.get('token_id') else 'session',
    }


def prefixes(c):
    """Every prefix, with the categories a part with that prefix can have."""
    found = [
        {**dict(r), 'categories': []}
        for r in c.execute(
            'SELECT id,code,description,active,exclude_from_bom FROM part_prefixes ORDER BY code'
        )
    ]
    by_id = {p['id']: p for p in found}
    for r in c.execute('SELECT id,prefix_id,name,active FROM categories ORDER BY name'):
        by_id[r['prefix_id']]['categories'].append(
            {'id': r['id'], 'name': r['name'], 'active': r['active']}
        )
    return found


def first(qs, key, default=''):
    return qs.get(key, [default])[0].strip()


def search(c, user, qs):
    """Filter parts. Every word in `search` must appear in one of SEARCH_FIELDS."""
    where, args = [], []
    for word in first(qs, 'search').split():
        pattern = '%' + word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        where.append('(' + ' OR '.join(f"{f} LIKE ? ESCAPE '\\'" for f in SEARCH_FIELDS) + ')')
        args += [pattern] * len(SEARCH_FIELDS)
    if first(qs, 'prefix'):
        where.append('f.code=?')
        args.append(first(qs, 'prefix').upper())
    lifecycle = first(qs, 'lifecycle', 'all')
    if lifecycle not in LIFECYCLE_FILTERS:
        raise ValueError('lifecycle must be one of: ' + ', '.join(LIFECYCLE_FILTERS))
    states = LIFECYCLE_FILTERS[lifecycle]
    if states:
        where.append('p.lifecycle IN (' + ','.join('?' for _ in states) + ')')
        args += states
    if first(qs, 'mine') in ('1', 'true'):
        where.append('p.created_by=?')
        args.append(user['id'])
    limit = int(first(qs, 'limit', '100'))
    offset = int(first(qs, 'offset', '0'))
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise ValueError(f'limit must be 1–{MAX_LIMIT} and offset at least 0.')
    sql = PART_SELECT + (' WHERE ' + ' AND '.join(where) if where else '')
    total = c.execute(f'SELECT COUNT(*) FROM ({sql})', args).fetchone()[0]
    rows = c.execute(
        sql + ' ORDER BY p.ipn COLLATE NOCASE LIMIT ? OFFSET ?', [*args, limit, offset]
    )
    parts = []
    for r in rows:
        summary = {k: r[k] for k in SUMMARY_FIELDS}
        summary.update(can_do(user, r))
        parts.append(summary)
    return {'total': total, 'limit': limit, 'offset': offset, 'parts': parts}


def find(c, key):
    """Part id for a part number (case-insensitive) or a numeric id; ValueError if unknown."""
    row = c.execute('SELECT id FROM parts WHERE ipn=? COLLATE NOCASE', (key,)).fetchone()
    if not row and key.isdigit():
        row = c.execute('SELECT id FROM parts WHERE id=?', (int(key),)).fetchone()
    if not row:
        raise ValueError(f'Part not found: {key}')
    return row[0]


def detail(c, user, part_id):
    """Everything about one part revision, in one response."""
    r = c.execute(PART_SELECT + ' WHERE p.id=?', (part_id,)).fetchone()
    if not r:
        raise ValueError('Part not found.')
    part = {**dict(r), **can_do(user, r)}

    def rows(sql, *args):
        return [dict(x) for x in c.execute(sql, args)]

    part['stock'] = rows(
        'SELECT location,quantity FROM stock WHERE part_id=? ORDER BY location', part_id
    )
    part['offers'] = rows(
        'SELECT o.id,o.supplier,o.sku,o.price,o.currency,o.url,o.cem_id,m.name AS cem,o.preferred,'
        'o.rot_offset,o.x_offset,o.y_offset,o.notes FROM offers o '
        'LEFT JOIN cems m ON m.id=o.cem_id WHERE o.part_id=? ORDER BY o.id',
        part_id,
    )
    part['cems'] = cems.part_cems(c, part_id)
    part['attachments'] = [
        {**a, 'download_url': f'/attachment/{a["id"]}'}
        for a in rows(
            'SELECT id,name,kind FROM attachments WHERE part_id=? AND deleted IS NULL ORDER BY id',
            part_id,
        )
    ]
    part['images'] = images.listing(c, part_id)
    if permissions.is_admin(user):
        part['deleted_attachments'] = deleted_attachments(c, part_id)
    bom = c.execute('SELECT id FROM boms WHERE assembly_id=?', (part_id,)).fetchone()
    part['bom'] = (
        {
            'id': bom[0],
            'lines': rows(
                'SELECT l.id AS line_id, l.part_id, p.ipn, p.description, p.lifecycle, '
                'l.quantity, l.refs FROM lines l JOIN parts p ON p.id=l.part_id '
                'WHERE l.bom_id=? ORDER BY p.ipn',
                bom[0],
            ),
        }
        if bom
        else None
    )
    part['cad_mappings'] = cad.mappings(c, part_id)
    part['used_in'] = rows(
        'SELECT p.id AS part_id, p.ipn, p.lifecycle, l.quantity, l.refs FROM lines l '
        'JOIN boms b ON b.id=l.bom_id JOIN parts p ON p.id=b.assembly_id '
        'WHERE l.part_id=? ORDER BY p.ipn',
        part_id,
    )
    part['revisions'] = rows(
        'SELECT id,ipn,revision,lifecycle FROM parts WHERE prefix_id=? AND part_number=? '
        'ORDER BY revision',
        r['prefix_id'],
        r['part_number'],
    )
    part['recent_movements'] = rows(
        'SELECT m.created,m.location,m.delta,m.reason,u.username FROM movements m '
        'LEFT JOIN users u ON u.id=m.user_id WHERE m.part_id=? ORDER BY m.id DESC LIMIT 20',
        part_id,
    )
    part['history'] = undo.mark(user, r, history.entries(c, part_id=part_id, limit=50))
    return part


def deleted_attachments(c, part_id):
    """Soft-deleted files of a part, for administrators to restore."""
    return [
        dict(r)
        for r in c.execute(
            'SELECT a.id,a.name,a.deleted,u.username AS deleted_by_name FROM attachments a '
            'LEFT JOIN users u ON u.id=a.deleted_by WHERE a.part_id=? AND a.deleted IS NOT NULL '
            'ORDER BY a.deleted DESC',
            (part_id,),
        )
    ]
