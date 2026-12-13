"""Revision-scoped CAD mappings, and tokens: read-only KiCad tokens and personal API tokens.

Both kinds live in api_tokens, told apart by scope. A KiCad token only works on
/kicad-api/; an API token (scope 'api') acts as its user, with that user's role,
on /api/ and only through `Authorization: Bearer <token>`.
"""

import hashlib
import re
import secrets
import time
from urllib.parse import urlparse

import history
import lifecycle
import permissions

COLUMNS = (
    'label',
    'symbol',
    'footprint',
    'value',
    'datasheet',
    'reference',
    'is_default',
    'enabled',
    'exclude_from_sim',
)
# What a mapping on a released part may still change: display and convenience fields that
# alter neither the board nor the netlist. Symbol, footprint, label (part of the KiCad symbol
# name in existing schematics) and reference stay locked with the revision.
RELEASED_EDITABLE = ('value', 'datasheet', 'is_default', 'enabled', 'exclude_from_sim')


def migrate(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS cad_mappings (
      id INTEGER PRIMARY KEY AUTOINCREMENT, part_id INTEGER NOT NULL REFERENCES parts(id),
      label TEXT NOT NULL, symbol TEXT NOT NULL, footprint TEXT NOT NULL DEFAULT '',
      value TEXT NOT NULL DEFAULT '', datasheet TEXT NOT NULL DEFAULT '', reference TEXT NOT NULL DEFAULT 'U',
      is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0,1)),
      enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)), UNIQUE(part_id,label));
    CREATE UNIQUE INDEX IF NOT EXISTS cad_default ON cad_mappings(part_id) WHERE is_default=1;
    CREATE TABLE IF NOT EXISTS api_tokens (
      id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
      name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, include_drafts INTEGER NOT NULL DEFAULT 0,
      created INTEGER NOT NULL, expires INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
    """)
    # Preserve the previous API behaviour for existing mappings, including released ones.
    # New mappings explicitly default to inclusion in simulation in action().
    if 'exclude_from_sim' not in {r[1] for r in c.execute('PRAGMA table_info(cad_mappings)')}:
        c.execute(
            'ALTER TABLE cad_mappings ADD COLUMN exclude_from_sim INTEGER NOT NULL DEFAULT 1 CHECK(exclude_from_sim IN (0,1))'
        )
    if c.execute('PRAGMA user_version').fetchone()[0] < 7:
        c.execute('PRAGMA user_version=7')


def migrate_scopes(c):
    """Schema 9: API tokens alongside KiCad tokens, and when each token was last used."""
    if c.execute('PRAGMA user_version').fetchone()[0] >= 9:
        return
    c.execute(
        "ALTER TABLE api_tokens ADD COLUMN scope TEXT NOT NULL DEFAULT 'kicad' "
        "CHECK(scope IN ('kicad','api'))"
    )
    c.execute('ALTER TABLE api_tokens ADD COLUMN last_used INTEGER')
    c.execute('PRAGMA user_version=9')
    c.commit()


TOKEN_SCOPES = ('kicad', 'api')


def mappings(c, part_id):
    return [
        dict(r)
        for r in c.execute(
            'SELECT * FROM cad_mappings WHERE part_id=? ORDER BY is_default DESC,label,id',
            (part_id,),
        )
    ]


def copy(c, old_id, new_id):
    cols = ','.join(COLUMNS)
    c.execute(
        'INSERT INTO cad_mappings(part_id,'
        + cols
        + ') SELECT ?,'
        + cols
        + ' FROM cad_mappings WHERE part_id=?',
        (new_id, old_id),
    )


def text(d, key, required=False):
    value = d.get(key, '')
    if not isinstance(value, str):
        raise ValueError('Invalid ' + key + '.')
    value = value.strip()
    if len(value) > 1000 or any(ord(ch) < 32 for ch in value) or (required and not value):
        raise ValueError('Check ' + key + '.')
    return value


def flag(d, key, default=False):
    value = d.get(key, default)
    if value not in (True, False, 0, 1, '0', '1'):
        raise ValueError('Invalid ' + key + '.')
    return int(value in (True, 1, '1'))


def action(c, d, user):
    action = d['action']
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    if action == 'token_create':
        name = text(d, 'name', True)
        days = int(d.get('days', 365))
        if str(days) != str(d.get('days', 365)) or not 0 <= days <= 3650:
            raise ValueError('Token lifetime must be 0–3650 days; 0 means never expires.')
        scope = d.get('scope', 'kicad')
        if scope not in TOKEN_SCOPES:
            raise ValueError('Token scope must be kicad or api.')
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        cur = c.execute(
            'INSERT INTO api_tokens(user_id,name,token_hash,include_drafts,created,expires,scope) '
            'VALUES (?,?,?,?,?,?,?)',
            (
                user['id'],
                name,
                hashlib.sha256(token.encode()).hexdigest(),
                flag(d, 'include_drafts') if scope == 'kicad' else 0,
                now,
                0 if days == 0 else now + days * 86400,
                scope,
            ),
        )
        return {'id': cur.lastrowid, 'token': token}
    if action == 'token_revoke':
        cur = c.execute(
            'UPDATE api_tokens SET revoked=1 WHERE id=? AND user_id=?', (int(d['id']), user['id'])
        )
        if not cur.rowcount:
            raise ValueError('Token not found.')
        return {'ok': True}
    if user['role'] == 'viewer':
        raise PermissionError('Read-only account.')
    part = lifecycle.part(c, int(d['part_id']))
    released = not permissions.unlocked(user, part)
    if released and not (
        action == 'cad_save' and d.get('id') and permissions.allowed(user, part)['cad_details']
    ):
        raise ValueError('CAD mappings are locked. Create a new revision to change them.')
    mapping_id = int(d['id']) if d.get('id') else None
    if (
        mapping_id
        and not c.execute(
            'SELECT 1 FROM cad_mappings WHERE id=? AND part_id=?', (mapping_id, part['id'])
        ).fetchone()
    ):
        raise ValueError('CAD mapping not found.')
    if action == 'cad_remove':
        if not mapping_id:
            raise ValueError('Select a CAD mapping.')
        removed = c.execute('SELECT * FROM cad_mappings WHERE id=?', (mapping_id,)).fetchone()
        c.execute('DELETE FROM cad_mappings WHERE id=?', (mapping_id,))
        history.log(c, part['id'], user, 'cad_removed', **{k: removed[k] for k in COLUMNS})
        return {'ok': True}
    current = None
    if mapping_id:
        # Fields left out of the request keep their current values.
        current = c.execute('SELECT * FROM cad_mappings WHERE id=?', (mapping_id,)).fetchone()
        d = {**{key: current[key] for key in COLUMNS}, **d}
    values = {key: text(d, key, key in ('label', 'symbol', 'reference')) for key in COLUMNS[:6]}
    for key in ('symbol', 'footprint'):
        if values[key] and not re.fullmatch(r'[^:\s]+:[^:\s]+', values[key]):
            raise ValueError(key + ' must use Library:Item format.')
    if not re.fullmatch(r'[A-Za-z]+', values['reference']):
        raise ValueError('Use a reference prefix such as R, C or U (without a number).')
    if values['datasheet'] and urlparse(values['datasheet']).scheme not in ('http', 'https'):
        raise ValueError('Use an http or https datasheet URL.')
    values['exclude_from_sim'] = flag(d, 'exclude_from_sim')
    values.update(is_default=flag(d, 'is_default'), enabled=flag(d, 'enabled', True))
    if released and any(
        values[key] != current[key] for key in COLUMNS if key not in RELEASED_EDITABLE
    ):
        raise ValueError(
            'On a released part only the value, datasheet, simulation, preferred and enabled '
            'settings of a CAD mapping can change. Create a new revision to change its name, '
            'symbol, footprint or reference.'
        )
    if values['is_default'] and not values['enabled']:
        raise ValueError('A default mapping must be enabled.')
    if values['is_default']:
        c.execute('UPDATE cad_mappings SET is_default=0 WHERE part_id=?', (part['id'],))
    args = [values[key] for key in COLUMNS]
    if mapping_id:
        c.execute(
            'UPDATE cad_mappings SET ' + ','.join(key + '=?' for key in COLUMNS) + ' WHERE id=?',
            args + [mapping_id],
        )
        changed = history.changes(current, values, COLUMNS)
        if changed:
            history.log(c, part['id'], user, 'cad_changed', label=current['label'], changes=changed)
    else:
        mapping_id = c.execute(
            'INSERT INTO cad_mappings(part_id,'
            + ','.join(COLUMNS)
            + ') VALUES ('
            + ','.join('?' for _ in range(len(COLUMNS) + 1))
            + ')',
            [part['id']] + args,
        ).lastrowid
        history.log(c, part['id'], user, 'cad_added', **values)
    return {'id': mapping_id}


def tokens(c, user, scope='kicad'):
    return [
        dict(r)
        for r in c.execute(
            'SELECT id,name,scope,include_drafts,created,expires,revoked,last_used '
            'FROM api_tokens WHERE user_id=? AND scope=? ORDER BY id DESC',
            (user['id'], scope),
        )
    ]


LIVE_TOKEN = """SELECT t.*, t.id AS token_id FROM api_tokens t JOIN users u ON u.id=t.user_id
    WHERE t.token_hash=? AND t.scope=? AND t.revoked=0 AND (t.expires=0 OR t.expires>?)
    AND u.active=1"""


def authenticate(c, header):
    """KiCad token from `Authorization: Token <token>`, or None."""
    if not header.startswith('Token ') or len(header) > 256:
        return None
    digest = hashlib.sha256(header[6:].encode()).hexdigest()
    return c.execute(LIVE_TOKEN, (digest, 'kicad', int(time.time()))).fetchone()


def authenticate_api(c, header):
    """The user behind `Authorization: Bearer <api token>`, or None."""
    if not header.startswith('Bearer ') or len(header) > 256:
        return None
    digest = hashlib.sha256(header[7:].encode()).hexdigest()
    now = int(time.time())
    token = c.execute(LIVE_TOKEN, (digest, 'api', now)).fetchone()
    if not token:
        return None
    c.execute('UPDATE api_tokens SET last_used=? WHERE id=?', (now, token['id']))
    user = dict(c.execute('SELECT * FROM users WHERE id=?', (token['user_id'],)).fetchone())
    return {**user, 'token_id': token['id']}


SELECT = """SELECT m.*,p.ipn,p.description,p.manufacturer,p.mpn,p.lifecycle,p.prefix_id,p.parameters,
          p.exclude_from_bom
          FROM cad_mappings m JOIN parts p ON p.id=m.part_id"""


def payload(r):
    fields = {
        key: {'value': value, 'visible': 'False'}
        for key, value in {
            'footprint': r['footprint'],
            'datasheet': r['datasheet'],
            'reference': r['reference'],
            'description': r['description'],
            'Internal Part Number': r['ipn'],
            'Manufacturer': r['manufacturer'],
            'Manufacturer Part Number': r['mpn'],
            'Lifecycle': r['lifecycle'],
            'CAD Mapping': r['label'],
        }.items()
    }
    # KiCad applies these when a symbol's field visibilities are reset from the library,
    # so the reference designator must be shown as well as the value.
    fields['reference']['visible'] = 'True'
    fields['value'] = {'value': r['value'] or r['ipn'], 'visible': 'True'}
    return {
        'id': str(r['id']),
        'name': r['ipn'] + ' / ' + r['label'],
        'symbolIdStr': r['symbol'],
        'description': r['description'],
        'keywords': ' '.join((r['ipn'], r['mpn'], r['manufacturer'], r['parameters'])),
        'exclude_from_bom': 'True' if r['exclude_from_bom'] else 'False',
        'exclude_from_board': 'False',
        'exclude_from_sim': 'True' if r['exclude_from_sim'] else 'False',
        'fields': fields,
    }


def response(c, path, token):
    # Stable mapping IDs identify the exact revision; obsolete items remain resolvable
    # for existing designs but disappear from the chooser. Draft access is explicit.
    if path in ('/kicad-api/v1/', '/kicad-api/v1'):
        return 200, {'categories': '', 'parts': ''}
    states = ('active', 'draft') if token['include_drafts'] else ('active',)
    browse = 'm.enabled=1 AND p.lifecycle IN (' + ','.join('?' for _ in states) + ')'
    if path == '/kicad-api/v1/categories.json':
        result = c.execute(
            "SELECT DISTINCT COALESCE(CAST(p.prefix_id AS TEXT),'unassigned') AS id, COALESCE(f.code,'Unassigned') AS name,COALESCE(f.description,'Legacy parts without a prefix') AS description FROM cad_mappings m JOIN parts p ON p.id=m.part_id LEFT JOIN part_prefixes f ON f.id=p.prefix_id WHERE "
            + browse
            + ' ORDER BY name',
            states,
        )
        return 200, [dict(r) for r in result]
    match = re.fullmatch(r'/kicad-api/v1/parts/category/(unassigned|[0-9]+)\.json', path)
    if match:
        cid = match[1]
        result = c.execute(
            SELECT
            + ' WHERE '
            + browse
            + " AND COALESCE(CAST(p.prefix_id AS TEXT),'unassigned')=? ORDER BY p.ipn,m.is_default DESC,m.label",
            (*states, cid),
        )
        return 200, [payload(r) for r in result]
    match = re.fullmatch(r'/kicad-api/v1/parts/([0-9]+)\.json', path)
    if match:
        r = c.execute(SELECT + ' WHERE m.id=? AND m.enabled=1', (match[1],)).fetchone()
        if r and (r['lifecycle'] != 'draft' or token['include_drafts']):
            return 200, payload(r)
    return 404, {'error': 'Not found.'}
