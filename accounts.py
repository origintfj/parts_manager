"""User accounts and controlled part numbering. No predefined prefix mappings."""

import hashlib
import hmac
import os
import re
import secrets

import permissions


def password_policy():
    try:
        minimum = int(os.environ.get('PASSWORD_MIN_LENGTH', '12'))
    except ValueError:
        raise ValueError('PASSWORD_MIN_LENGTH must be an integer from 0 to 1024.') from None
    if not 0 <= minimum <= 1024:
        raise ValueError('PASSWORD_MIN_LENGTH must be from 0 to 1024.')
    raw = os.environ.get('ALLOW_EMPTY_PASSWORDS', 'false').lower().strip()
    if raw not in ('true', 'false'):
        raise ValueError('ALLOW_EMPTY_PASSWORDS must be true or false.')
    return {'minimum_length': minimum, 'allow_empty': raw == 'true'}


def password_hash(password):
    policy = password_policy()
    if not isinstance(password, str) or len(password) > 1024:
        raise ValueError('Password must be a string of at most 1024 characters.')
    if password == '':
        if not policy['allow_empty']:
            raise ValueError('Empty passwords are disabled by the installation policy.')
    elif len(password) < policy['minimum_length']:
        raise ValueError(
            f'Nonblank passwords must contain at least {policy["minimum_length"]} characters.'
        )
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()
    return f'pbkdf2_sha256$600000${salt}${digest}'


def verify(password, encoded):
    try:
        alg, count, salt, digest = encoded.split('$')
        if alg != 'pbkdf2_sha256' or len(password) > 1024:
            return False
        actual = hashlib.pbkdf2_hmac(
            'sha256', password.encode(), bytes.fromhex(salt), int(count)
        ).hex()
        return hmac.compare_digest(actual, digest)
    except (ValueError, TypeError):
        return False


# superadmin: everything, including parts in any lifecycle state; admin: everything
# else; editor: all parts; drafter: create parts and change only their own, never
# release or obsolete; viewer: read only.
THEMES = ('system', 'light', 'dark')
ROLES = ('superadmin', 'admin', 'editor', 'drafter', 'viewer')


def make_superadmin(c, username):
    """Make an existing account a super administrator, from the command line.

    The first super administrator can only be made this way (with access to the
    server); after that, super administrators can make others in the web app.
    """
    cur = c.execute("UPDATE users SET role='superadmin' WHERE username=? AND active=1", (username,))
    if not cur.rowcount:
        raise ValueError(f'No active account called {username}.')


def valid_username(value):
    value = str(value).strip()
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', value):
        raise ValueError('Username must be 1–64 letters, digits, dots, underscores or hyphens.')
    return value


def requested_password(d):
    clear = d.get('clear_password') in (True, '1', 'on')
    if clear:
        if d.get('password'):
            raise ValueError('Leave the new password field empty when clearing a password.')
        return ''
    return d.get('password')


def category_row(c, id):
    row = c.execute('SELECT * FROM categories WHERE id=?', (int(id),)).fetchone()
    if not row:
        raise ValueError('Category not found.')
    return row


def category_used(c, category):
    return c.execute(
        'SELECT 1 FROM parts WHERE prefix_id=? AND category=? COLLATE NOCASE',
        (category['prefix_id'], category['name']),
    ).fetchone()


def save_category(c, d):
    """Add a category to a prefix, or change one (with `id`). Like a prefix, a category in
    use cannot be renamed or moved to another prefix, only deactivated."""
    name = str(d.get('name', '')).strip()
    if not name or len(name) > 100:
        raise ValueError('Enter a category name of up to 100 characters.')
    prefix_id = int(d.get('prefix_id', 0))
    if not c.execute('SELECT 1 FROM part_prefixes WHERE id=?', (prefix_id,)).fetchone():
        raise ValueError('Prefix not found.')
    active = 1 if str(d.get('active', '1')) == '1' else 0
    if d.get('id'):
        old = category_row(c, d['id'])
        if (name != old['name'] or prefix_id != old['prefix_id']) and category_used(c, old):
            raise ValueError('A category in use cannot be renamed or moved. Deactivate it instead.')
        c.execute(
            'UPDATE categories SET prefix_id=?,name=?,active=? WHERE id=?',
            (prefix_id, name, active, old['id']),
        )
    else:
        c.execute(
            'INSERT INTO categories(prefix_id,name,active) VALUES (?,?,?)',
            (prefix_id, name, active),
        )


def check_category(c, prefix_id, name, current=None):
    """The category to store on a part: blank, its current one, or an active category of
    its prefix (spelt as the category is). ValueError otherwise."""
    name = name.strip()
    if not name or name == current:
        return name
    row = c.execute(
        'SELECT name FROM categories WHERE prefix_id=? AND name=? AND active=1', (prefix_id, name)
    ).fetchone()
    if not row:
        code = c.execute('SELECT code FROM part_prefixes WHERE id=?', (prefix_id,)).fetchone()
        raise ValueError(
            f'"{name}" is not a category of {code[0] if code else "this prefix"}. '
            'An administrator adds categories under Part prefixes.'
        )
    return row['name']


def action(c, d, user):
    act = d.get('action')
    if act == 'password':
        row = c.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()
        if not verify(str(d.get('current_password', '')), row[0]):
            raise ValueError('Current password is incorrect.')
        if not d.get('password') and d.get('clear_password') not in (True, '1', 'on'):
            raise ValueError('Enter a new password or explicitly select Use an empty password.')
        c.execute(
            'UPDATE users SET password_hash=? WHERE id=?',
            (password_hash(requested_password(d)), user['id']),
        )
        return {'ok': True}
    if act == 'theme':
        if d.get('theme') not in THEMES:
            raise ValueError('Theme must be system, light or dark.')
        c.execute('UPDATE users SET theme=? WHERE id=?', (d['theme'], user['id']))
        return {'ok': True, 'theme': d['theme']}
    if not permissions.is_admin(user):
        raise PermissionError('Administrator access required.')
    if act == 'user':
        name = valid_username(d.get('username', ''))
        role = d.get('role')
        active = 1 if str(d.get('active', '1')) == '1' else 0
        if role not in ROLES:
            raise ValueError('Invalid role.')
        c.execute('BEGIN IMMEDIATE')
        old = None
        if d.get('id'):
            old = c.execute('SELECT * FROM users WHERE id=?', (int(d['id']),)).fetchone()
            if not old:
                raise ValueError('User not found.')
        if permissions.SUPER in (role, old and old['role']) and user['role'] != permissions.SUPER:
            raise PermissionError(
                'Only a super administrator can add, change or remove super administrators.'
            )
        if old:
            id = old['id']
            if id == user['id'] and (not active or role != user['role']):
                raise ValueError('You cannot disable or demote your own account.')
            admins = ','.join(f"'{r}'" for r in permissions.ADMINS)
            if (
                old['role'] in permissions.ADMINS
                and old['active']
                and (not active or role not in permissions.ADMINS)
                and c.execute(
                    f'SELECT COUNT(*) FROM users WHERE active=1 AND role IN ({admins})'
                ).fetchone()[0]
                <= 1
            ):
                raise ValueError('At least one active administrator is required.')
            c.execute(
                'UPDATE users SET username=?,role=?,active=? WHERE id=?', (name, role, active, id)
            )
            if d.get('password') or d.get('clear_password') in (True, '1', 'on'):
                c.execute(
                    'UPDATE users SET password_hash=? WHERE id=?',
                    (password_hash(requested_password(d)), id),
                )
        else:
            c.execute(
                'INSERT INTO users(username,password_hash,role,active) VALUES (?,?,?,?)',
                (
                    name,
                    password_hash(
                        requested_password(d) if requested_password(d) is not None else ''
                    ),
                    role,
                    active,
                ),
            )
    elif act == 'prefix':
        code = str(d.get('code', '')).strip().upper()
        description = str(d.get('description', '')).strip()
        active = 1 if str(d.get('active', '1')) == '1' else 0
        exclude = 1 if str(d.get('exclude_from_bom', '0')) in ('1', 'True', 'true') else 0
        if not re.fullmatch('[A-Z]{3}', code):
            raise ValueError('Prefix must be exactly three letters.')
        if not description or len(description) > 500:
            raise ValueError('Enter a description of up to 500 characters.')
        if d.get('id'):
            id = int(d['id'])
            old = c.execute('SELECT * FROM part_prefixes WHERE id=?', (id,)).fetchone()
            if not old:
                raise ValueError('Prefix not found.')
            if (
                code != old['code']
                and c.execute('SELECT 1 FROM parts WHERE prefix_id=?', (id,)).fetchone()
            ):
                raise ValueError('An allocated prefix cannot be renamed.')
            c.execute(
                'UPDATE part_prefixes SET code=?,description=?,active=?,exclude_from_bom=? '
                'WHERE id=?',
                (code, description, active, exclude, id),
            )
        else:
            c.execute(
                'INSERT INTO part_prefixes(code,description,active,exclude_from_bom,next_number) '
                'VALUES (?,?,?,?,0)',
                (code, description, active, exclude),
            )
    elif act == 'remove_prefix':
        id = int(d['id'])
        if c.execute('SELECT 1 FROM parts WHERE prefix_id=?', (id,)).fetchone():
            raise ValueError('This prefix is in use. Deactivate it instead.')
        c.execute('DELETE FROM categories WHERE prefix_id=?', (id,))
        c.execute('DELETE FROM part_prefixes WHERE id=?', (id,))
    elif act == 'category':
        save_category(c, d)
    elif act == 'remove_category':
        old = category_row(c, d['id'])
        if category_used(c, old):
            raise ValueError('This category is in use. Deactivate it instead.')
        c.execute('DELETE FROM categories WHERE id=?', (old['id'],))
    else:
        raise ValueError('Unknown action.')
    return {'ok': True}


def allocate(c, d):
    """Called inside a write transaction; the counter cannot race another request."""
    prefix = c.execute(
        'SELECT * FROM part_prefixes WHERE id=? AND active=1', (int(d.get('prefix_id', 0)),)
    ).fetchone()
    if not prefix:
        raise ValueError('Select an active prefix. An administrator must create one first.')
    number = prefix['next_number']
    # Skip numbers already used, for example by a deleted draft (retired_ipns) of a deleted
    # prefix that had the same code.
    while number <= 999999:
        ipn = f'{prefix["code"]}-{number:06d}-00'
        pattern = f'{prefix["code"]}-{number:06d}-%'
        if not c.execute(
            'SELECT 1 FROM parts WHERE ipn LIKE ?1 UNION SELECT 1 FROM retired_ipns '
            'WHERE ipn LIKE ?1',
            (pattern,),
        ).fetchone():
            break
        number += 1
    if number > 999999:
        raise ValueError('This prefix has exhausted its number range.')
    c.execute('UPDATE part_prefixes SET next_number=? WHERE id=?', (number + 1, prefix['id']))
    return ipn, prefix['id'], number, 0
