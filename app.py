"""Parts Manager: a small, dependency-free LAN application.

Configuration comes from environment variables (see docs/installation.md):
DATA_DIR, PORT, APP_USER, APP_PASSWORD, PASSWORD_MIN_LENGTH,
ALLOW_EMPTY_PASSWORDS and SESSION_COOKIE_SECURE.
"""

import csv
import io
import json
import os
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import accounts
import cad
import catalogue
import cems
import csv_imports
import exports
import history
import images
import permissions
import schema
import sessions
import structure
import undo
from parts import FILES_LOCKED, affected_part, mutate

DATA = Path(os.environ.get('DATA_DIR', './data'))
STATIC = Path(__file__).parent / 'static'
USER = os.environ.get('APP_USER', 'admin')
PASSWORD = os.environ.get('APP_PASSWORD', '')
MAX_BODY = 51 * 1024 * 1024
MAX_UPLOAD = 50 * 1024 * 1024
MAX_LOGIN_BODY = 8192

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)
HTML = 'text/html; charset=utf-8'
JS = 'application/javascript'
CSS = 'text/css'
CSV = 'text/csv; charset=utf-8'
TEXT = 'text/plain'

# Static files served before and after sign-in: path -> (file, content type).
PUBLIC_FILES = {
    '/login': ('login.html', HTML),
    '/login.js': ('login.js', JS),
    '/theme.js': ('theme.js', JS),
    '/style.css': ('style.css', CSS),
}
APP_FILES = {'/': ('index.html', HTML), '/app.js': ('app.js', JS), '/style.css': ('style.css', CSS)}

PARTS_WITH_QUANTITY = (
    'SELECT p.*, COALESCE((SELECT SUM(quantity) FROM stock WHERE part_id=p.id),0) AS quantity '
    'FROM parts p'
)
# Actions a read-only account may still perform on its own account and tokens.
VIEWER_ACTIONS = ('password', 'theme', 'token_create', 'token_revoke')
# Account actions that need a signed-in browser session, not an API token.
SESSION_ONLY_ACTIONS = ('password', 'token_create', 'token_revoke')


class Connection(sqlite3.Connection):
    """`with connect() as c:` commits or rolls back, then closes the connection."""

    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close()


def connect():
    c = sqlite3.connect(DATA / 'parts.sqlite3', timeout=20, factory=Connection)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c


def init():
    """Create the data folder and the database, or upgrade the database (see schema.py)."""
    accounts.password_policy()  # Fail clearly on invalid installation policy.
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / 'attachments').mkdir(exist_ok=True)
    (DATA / 'images').mkdir(exist_ok=True)
    with connect() as c:
        schema.init(c, USER, PASSWORD)
        sessions.prune(c)


def rows(c, sql, args=()):
    return [dict(r) for r in c.execute(sql, args)]


def prune_branding(c):
    """Delete logo files that are no longer the current logo."""
    current = structure.settings(c).get('logo_file')
    folder = DATA / 'branding'
    if folder.is_dir():
        for f in folder.iterdir():
            if f.is_file() and f.name != current:
                f.unlink(missing_ok=True)


def write_snapshot(out):
    """Write a zip of the whole data folder to the file object `out`, laid out as `data/...`.

    The database is copied with SQLite's backup API, so the copy is consistent while the
    app keeps running and includes changes still in the write-ahead log. Unzipped, the
    `data` folder replaces the live one: stop the container, swap the folders, start it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / 'parts.sqlite3'
        with connect() as c, sqlite3.connect(copy) as dest:
            c.backup(dest)
            dest.execute('PRAGMA journal_mode=DELETE')  # One self-contained file.
        dest.close()
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
            z.write(copy, 'data/parts.sqlite3')
            for folder in ('attachments', 'images', 'branding'):
                z.writestr(f'data/{folder}/', '')
                for f in sorted((DATA / folder).glob('*')) if (DATA / folder).is_dir() else []:
                    try:
                        z.write(f, f'data/{folder}/{f.name}')
                    except FileNotFoundError:
                        pass  # Deleted since the database was copied.


def viewable(data):
    """The type to show a file as in the browser, or None to download it."""
    if data.startswith(b'%PDF-'):
        return 'application/pdf'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    return None


def csv_safe(value):
    """Stop spreadsheet apps from treating exported text as a formula."""
    if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')):
        return "'" + value
    return value


def preview(path, content, limit=4000):
    """The start of a text file the export produced, for checking it before downloading."""
    if path.lower().endswith(('.zip', '.pdf', '.xlsx', '.png', '.jpg')):
        return None
    try:
        return content[:limit].decode()
    except UnicodeDecodeError:
        return None


class Handler(BaseHTTPRequestHandler):
    server_version = 'PartsManager'

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    # --- responses ---------------------------------------------------------

    def send(self, status, body, mime='application/json', extra=None):
        if not isinstance(body, bytes):
            body = body.encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, data, status=200, extra=None):
        self.send(status, json.dumps(data), extra=extra)

    def send_error_json(self, status, message):
        self.send_json({'error': message}, status)

    def send_file(self, path, mime, extra=None):
        self.send(200, path.read_bytes(), mime, extra)

    def auth(self):
        """Sign in from an API token (`Authorization: Bearer`) or the browser session cookie."""
        header = self.headers.get('Authorization', '')
        with connect() as c:
            if header.startswith('Bearer '):
                self.user = cad.authenticate_api(c, header)
                if not self.user:
                    self.send_error_json(401, 'Invalid, expired or revoked API token.')
                    return False
                return True
            self.user = sessions.authenticate(c, self.headers.get('Cookie', ''))
        if self.user:
            return True
        if not urlparse(self.path).path.startswith('/api/'):
            self.send(303, '', TEXT, {'Location': '/login'})
        else:
            self.send_error_json(401, 'Please sign in.')
        return False

    # --- GET ---------------------------------------------------------------

    def do_GET(self):
        url = urlparse(self.path)
        if url.path.startswith('/kicad-api/'):
            return self.kicad(url.path)
        if url.path in PUBLIC_FILES:
            name, mime = PUBLIC_FILES[url.path]
            return self.send_file(STATIC / name, mime)
        if not self.auth():
            return
        if url.path in APP_FILES:
            name, mime = APP_FILES[url.path]
            return self.send_file(STATIC / name, mime)
        if url.path.startswith('/attachment/'):
            route = Handler.get_attachment
        elif url.path.startswith('/image/'):
            route = Handler.get_image
        elif url.path.startswith('/api/parts/'):
            route = Handler.get_part_detail
        else:
            route = self.GET_ROUTES.get(url.path)
        if not route:
            return self.send(404, 'Not found', TEXT)
        try:
            with connect() as c:
                route(self, c, parse_qs(url.query), url.path)
        except (ValueError, KeyError) as e:
            self.send_error_json(400, str(e))
        except PermissionError as e:
            self.send_error_json(403, str(e))
        except FileNotFoundError:
            self.log_error('File missing from data folder for %s', url.path)
            self.send(404, 'Not found', TEXT)
        except Exception:
            self.log_error('Unexpected error while processing %s', url.path)
            self.send_error_json(500, 'Unexpected server error. Check the server logs.')

    def kicad(self, path):
        with connect() as c:
            token = cad.authenticate(c, self.headers.get('Authorization', ''))
            if not token:
                return self.send_error_json(401, 'A valid KiCad token is required.')
            status, result = cad.response(c, path, token)
            self.send_json(result, status)

    def get_template(self, c, qs, path):
        kind = 'parts' if path == '/templates/parts.csv' else 'bom'
        disposition = f'attachment; filename="{kind}-template.csv"'
        self.send(200, csv_imports.template(kind), CSV, {'Content-Disposition': disposition})

    def get_logo(self, c, qs, path):
        config = structure.settings(c)
        name = config.get('logo_file')
        if not name:
            return self.send(404, 'No logo', TEXT)
        self.send_file(DATA / 'branding' / name, config['logo_mime'])

    def get_where_used(self, c, qs, path):
        all_revisions = qs.get('all', ['0'])[0] == '1'
        self.send_json(structure.where_used(c, int(qs['id'][0]), all_revisions))

    def get_structure(self, c, qs, path):
        build = int(qs.get('build', ['1'])[0])
        self.send_json(structure.explode(c, int(qs['id'][0]), build))

    def get_cad(self, c, qs, path):
        self.send_json(cad.mappings(c, int(qs['part_id'][0])))

    def get_tokens(self, c, qs, path):
        self.send_json(cad.tokens(c, self.user, qs.get('scope', ['kicad'])[0]))

    def get_me(self, c, qs, path):
        self.send_json(catalogue.me(self.user))

    def get_prefixes(self, c, qs, path):
        self.send_json(catalogue.prefixes(c))

    def get_parts(self, c, qs, path):
        self.send_json(catalogue.search(c, self.user, qs))

    def get_part_detail(self, c, qs, path):
        key = unquote(path.removeprefix('/api/parts/'))
        self.send_json(catalogue.detail(c, self.user, catalogue.find(c, key)))

    def get_state(self, c, qs, path):
        is_admin = permissions.is_admin(self.user)
        users = 'SELECT id,username,role,active FROM users ORDER BY username'
        parts = rows(
            c,
            'SELECT p.*, u.username AS created_by_name, '
            'COALESCE((SELECT SUM(quantity) FROM stock WHERE part_id=p.id),0) AS quantity '
            'FROM parts p LEFT JOIN users u ON u.id=p.created_by ORDER BY p.ipn COLLATE NOCASE',
        )
        for p in parts:
            p['allowed'] = permissions.allowed(self.user, p)
        self.send_json(
            {
                'password_policy': accounts.password_policy(),
                'settings': structure.settings(c),
                'me': {k: self.user[k] for k in ('id', 'username', 'role', 'theme')},
                'prefixes': rows(c, 'SELECT * FROM part_prefixes ORDER BY code'),
                'users': rows(c, users) if is_admin else [],
                'parts': parts,
                'boms': rows(c, 'SELECT * FROM boms ORDER BY name COLLATE NOCASE'),
                'cems': cems.listing(c),
                'attachment_kinds': cems.ATTACHMENT_KINDS,
            }
        )

    def get_part(self, c, qs, path):
        part_id = int(qs['id'][0])
        result = {
            table: rows(c, f'SELECT * FROM {table} WHERE part_id=?', (part_id,))
            for table in ('stock', 'offers')
        }
        result['attachments'] = rows(
            c,
            'SELECT id,part_id,name,kind FROM attachments WHERE part_id=? AND deleted IS NULL',
            (part_id,),
        )
        result['cems'] = cems.part_cems(c, part_id)
        result['images'] = images.listing(c, part_id)
        if permissions.is_admin(self.user):
            result['deleted_attachments'] = catalogue.deleted_attachments(c, part_id)
        part = c.execute('SELECT * FROM parts WHERE id=?', (part_id,)).fetchone()
        result['history'] = undo.mark(
            self.user, part, history.entries(c, part_id=part_id, limit=100)
        )
        result['movements'] = rows(
            c,
            'SELECT m.*,u.username FROM movements m LEFT JOIN users u ON u.id=m.user_id '
            'WHERE part_id=? ORDER BY m.id DESC LIMIT 100',
            (part_id,),
        )
        self.send_json(result)

    def get_bom(self, c, qs, path):
        self.send_json(rows(c, 'SELECT * FROM lines WHERE bom_id=?', (int(qs['id'][0]),)))

    def get_attachment(self, c, qs, path):
        """Download a file: /attachment/<id>. /attachment/<id>/view shows it in the browser
        instead if it is a PDF, PNG or JPEG, judged by its content so that nothing uploaded
        can run as part of the app; anything else is downloaded as usual."""
        parts = path.split('/')[2:]
        if len(parts) not in (1, 2) or parts[1:] not in ([], ['view']):
            return self.send(404, 'Not found', TEXT)
        row = c.execute('SELECT * FROM attachments WHERE id=?', (int(parts[0]),)).fetchone()
        # Deleted files stay downloadable for administrators, who can restore them.
        if not row or (row['deleted'] and not permissions.is_admin(self.user)):
            return self.send(404, 'Not found', TEXT)
        data = (DATA / 'attachments' / row['stored']).read_bytes()
        mime = viewable(data) if parts[1:] == ['view'] else None
        disposition = ('inline' if mime else 'attachment') + "; filename*=UTF-8''"
        self.send(
            200,
            data,
            mime or 'application/octet-stream',
            {'Content-Disposition': disposition + quote(row['name'], safe='')},
        )

    def get_image(self, c, qs, path):
        row = c.execute('SELECT * FROM images WHERE id=?', (int(path.split('/')[-1]),)).fetchone()
        if not row:
            return self.send(404, 'Not found', TEXT)
        self.send_file(DATA / 'images' / row['stored'], row['mime'])

    def get_cem(self, c, qs, path):
        self.send_json(cems.detail(c, qs['id'][0]))

    def get_history(self, c, qs, path):
        """Change log, newest first: all parts, or one part by `ipn` (includes deleted drafts)."""
        limit = int(qs.get('limit', ['100'])[0])
        offset = int(qs.get('offset', ['0'])[0])
        if not 1 <= limit <= catalogue.MAX_LIMIT or offset < 0:
            raise ValueError(f'limit must be 1–{catalogue.MAX_LIMIT} and offset at least 0.')
        ipn = qs.get('ipn', [''])[0].strip()
        self.send_json(history.entries(c, ipn=ipn or None, limit=limit, offset=offset))

    def get_export(self, c, qs, path):
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        cursor = c.execute(PARTS_WITH_QUANTITY + ' ORDER BY ipn')
        writer.writerow([column[0] for column in cursor.description])
        for r in cursor:
            writer.writerow([csv_safe(v) for v in r])
        disposition = 'attachment; filename="parts.csv"'
        self.send(200, out.getvalue(), CSV, {'Content-Disposition': disposition})

    def get_snapshot(self, c, qs, path):
        if not permissions.is_admin(self.user):
            raise PermissionError('Administrator access required.')
        name = time.strftime('parts-manager-snapshot-%Y-%m-%d-%H%M%S.zip', time.gmtime())
        # Built in full first, so a failure is reported instead of a truncated download.
        with tempfile.TemporaryFile() as f:
            write_snapshot(f)
            size = f.tell()
            f.seek(0)
            self.log_message('Snapshot %s downloaded by %s', name, self.user['username'])
            self.send_response(200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Content-Length', str(size))
            self.send_header('Content-Disposition', f'attachment; filename="{name}"')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            shutil.copyfileobj(f, self.wfile)

    GET_ROUTES = {
        '/templates/parts.csv': get_template,
        '/templates/bom.csv': get_template,
        '/branding/logo': get_logo,
        '/api/where-used': get_where_used,
        '/api/structure': get_structure,
        '/api/cad': get_cad,
        '/api/tokens': get_tokens,
        '/api/me': get_me,
        '/api/prefixes': get_prefixes,
        '/api/parts': get_parts,
        '/api/state': get_state,
        '/api/part': get_part,
        '/api/bom': get_bom,
        '/api/history': get_history,
        '/api/cem': get_cem,
        '/export.csv': get_export,
        '/snapshot.zip': get_snapshot,
    }

    # --- POST --------------------------------------------------------------

    def do_POST(self):
        url = urlparse(self.path)
        if url.path.startswith('/kicad-api/'):
            return self.send_json({'error': 'Read-only API.'}, 405, extra={'Allow': 'GET'})
        signing_in = url.path in ('/api/login', '/api/logout')
        if not signing_in and not self.auth():
            return
        # Cross-site request forgery protection for cookie sessions: the app's own
        # fetch() calls send this custom header, which a form on another site cannot.
        # Browsers never add a Bearer token by themselves, so token requests skip it.
        if not self.via_token():
            if self.headers.get('X-Parts-Request') != '1':
                return self.send_error_json(403, 'Request rejected.')
            if self.headers.get('Sec-Fetch-Site') == 'cross-site':
                return self.send_error_json(403, 'Cross-site request rejected.')
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                return self.send_error_json(403, 'Cross-origin request rejected.')
        self.stored = None  # File written by this request, removed if it fails.
        self.copied = []  # Files copied by this request, removed if it fails.
        self.unused_files = []  # Attachment files to remove once the change is committed.
        self.unused_images = []  # Image files, likewise.
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if signing_in and length > MAX_LOGIN_BODY:
                raise ValueError('Request too large.')
            if length <= 0 or length > MAX_BODY:
                raise ValueError('File/request exceeds the 50 MB limit.')
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError('Incomplete request.')
            route = self.POST_ROUTES.get(url.path)
            if not route:
                return self.send_error_json(404, 'Not found.')
            with connect() as c:
                result = route(self, c, body, parse_qs(url.query))
            for name in self.unused_files:
                (DATA / 'attachments' / name).unlink(missing_ok=True)
            for name in self.unused_images:
                (DATA / 'images' / name).unlink(missing_ok=True)
            if result is not None:
                self.send_json(result)
            if url.path == '/api/logo' or (url.path == '/api/action' and self.action == 'settings'):
                with connect() as c:
                    prune_branding(c)
        except PermissionError as e:
            self.discard_stored()
            self.send_error_json(403, str(e))
        except sqlite3.IntegrityError:
            self.discard_stored()
            self.send_error_json(
                400,
                'Duplicate username, prefix, part number or BOM name, '
                'or referenced record no longer exists.',
            )
        except (ValueError, KeyError, TypeError, OverflowError) as e:
            self.discard_stored()
            self.send_error_json(400, str(e))
        except Exception:
            self.discard_stored()
            self.log_error('Unexpected error while processing request')
            self.send_error_json(500, 'Unable to save. Check free disk space and server logs.')

    def discard_stored(self):
        for path in [self.stored, *self.copied]:
            if path:
                path.unlink(missing_ok=True)

    def copy_file(self, c, source, copy, table='attachments'):
        """Copy an attachment's (or image's) stored file before the change that refers to it
        is committed. The table's name is also its folder in the data folder."""
        folder = DATA / table
        self.copied.append(folder / copy)
        try:
            shutil.copyfile(folder / source, folder / copy)
        except FileNotFoundError:
            # Already missing from the data folder: leave it off the new revision.
            c.execute(f'DELETE FROM {table} WHERE stored=?', (copy,))

    def json_body(self, body, require_json_type=True):
        if require_json_type and self.headers.get_content_type() != 'application/json':
            raise ValueError('Expected JSON.')
        d = json.loads(body)
        if not isinstance(d, dict):
            raise ValueError('Expected an object.')
        return d

    def via_token(self):
        return bool(self.user and self.user.get('token_id'))

    def require_writer(self):
        if self.user['role'] == 'viewer':
            raise PermissionError('Read-only account.')

    # POST route handlers return a JSON-serialisable result, or None if they
    # already sent their own response. The connection commits after they return.

    def post_login(self, c, body, qs):
        d = self.json_body(body)
        cookie = self.headers.get('Cookie', '')
        token = sessions.login(c, d.get('username'), d.get('password', ''), cookie)
        if not token:
            self.send_error_json(401, 'Incorrect username or password.')
            return None
        c.commit()
        self.send_json({'ok': True}, extra={'Set-Cookie': sessions.cookie(token)})
        return None

    def post_logout(self, c, body, qs):
        sessions.revoke(c, self.headers.get('Cookie', ''))
        c.commit()
        self.send_json({'ok': True}, extra={'Set-Cookie': sessions.cookie('', clear=True)})
        return None

    def post_import(self, c, body, qs):
        self.require_writer()
        return csv_imports.run(c, self.json_body(body, require_json_type=False), self.user, mutate)

    def post_logo(self, c, body, qs):
        if not permissions.is_admin(self.user):
            raise PermissionError('Administrator access required.')
        mime = structure.logo_mime(body)
        folder = DATA / 'branding'
        folder.mkdir(exist_ok=True)
        self.stored = folder / secrets.token_hex(24)
        self.stored.write_bytes(body)
        for key, value in [('logo_file', self.stored.name), ('logo_mime', mime)]:
            c.execute(
                'INSERT INTO settings(key,value) VALUES (?,?) '
                'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                (key, value),
            )
        return {'ok': True}

    def post_upload(self, c, body, qs):
        self.require_writer()
        part = catalogue.find(c, qs['part_id'][0])
        name = qs['name'][0].replace('\\', '/').split('/')[-1]
        if not name or len(name) > 255:
            raise ValueError('Invalid filename.')
        if len(body) > MAX_UPLOAD:
            raise ValueError('Files must be 50 MB or smaller.')
        if not c.execute('SELECT 1 FROM parts WHERE id=?', (part,)).fetchone():
            raise ValueError('Part not found.')
        permissions.require(c, self.user, part, 'attach')
        if not permissions.unlocked(
            self.user, c.execute('SELECT lifecycle FROM parts WHERE id=?', (part,)).fetchone()
        ):
            raise ValueError(FILES_LOCKED)
        self.stored = DATA / 'attachments' / secrets.token_hex(24)
        self.stored.write_bytes(body)
        kind = qs.get('kind', [''])[0]
        if kind not in cems.ATTACHMENT_KINDS:
            raise ValueError('Unknown file type.')
        attachment_id = c.execute(
            'INSERT INTO attachments(part_id,name,stored,kind) VALUES (?,?,?,?)',
            (part, name, self.stored.name, kind),
        ).lastrowid
        details = {'kind': kind} if kind else {}
        history.log(
            c,
            part,
            self.user,
            'attachment_added',
            id=attachment_id,
            name=name,
            size=len(body),
            **details,
        )
        return {'ok': True, 'id': attachment_id, 'part': catalogue.detail(c, self.user, part)}

    def post_image(self, c, body, qs):
        self.require_writer()
        part = catalogue.find(c, qs['part_id'][0])
        name = qs['name'][0].replace('\\', '/').split('/')[-1]
        if not name or len(name) > 255:
            raise ValueError('Invalid filename.')
        images.mime(body)
        if not c.execute('SELECT 1 FROM parts WHERE id=?', (part,)).fetchone():
            raise ValueError('Part not found.')
        permissions.require(c, self.user, part, 'images')
        self.stored = DATA / 'images' / secrets.token_hex(24)
        self.stored.write_bytes(body)
        image_id = images.add(c, self.user, part, name, body, self.stored.name)
        return {'ok': True, 'id': image_id, 'part': catalogue.detail(c, self.user, part)}

    def post_action(self, c, body, qs):
        d = self.json_body(body)
        self.action = d.get('action')
        if self.user['role'] == 'viewer' and self.action not in VIEWER_ACTIONS:
            raise PermissionError('Read-only account.')
        if self.via_token() and self.action in SESSION_ONLY_ACTIONS:
            raise PermissionError(
                'Change passwords and tokens in the web interface, not with an API token.'
            )
        before = affected_part(c, d)
        result = mutate(c, d, self.user)
        if self.action == 'delete_part':
            self.unused_files = result.pop('files')
            self.unused_images = result.pop('image_files')
            return result
        if self.action == 'image_delete':
            self.unused_images = result.pop('files')
        for source, copy in result.pop('copy_files', []):
            self.copy_file(c, source, copy)
        for source, copy in result.pop('copy_images', []):
            self.copy_file(c, source, copy, 'images')
        # Return the part as it is now, so callers need not fetch it again.
        part_id = affected_part(c, d, result) or before
        if part_id:
            result = {**result, 'part': catalogue.detail(c, self.user, part_id)}
        return result

    def post_export(self, c, body, qs):
        """Run a CEM's export for an assembly. With "preview", return the report and the list
        of files as JSON, unlogged; otherwise send the zip and log the download. Any signed-in
        user may export. Administrators may preview an unsaved script ("source")."""
        d = self.json_body(body)
        part_id = catalogue.find(c, str(d.get('part', '')))
        source = d.get('source')
        if source is not None and not (permissions.is_admin(self.user) and d.get('preview')):
            raise PermissionError('Only administrators can test unsaved scripts.')
        try:
            export = exports.prepare(c, DATA, part_id, d.get('cem_id', 0), source)
        except exports.ExportError as e:
            self.send_json({'error': str(e), 'problems': e.problems}, 400)
            return None
        if d.get('preview'):
            return {
                'name': export['name'],
                'version': export['version'],
                'report': export['report'],
                'files': [
                    {'path': p, 'size': len(b), 'preview': preview(p, b)}
                    for p, b in export['files']
                ],
            }
        exports.log(c, part_id, self.user, d['cem_id'], export)
        c.commit()
        disposition = 'attachment; filename="' + export['name'] + '"'
        self.send(
            200,
            exports.zip_bytes(export['files']),
            'application/zip',
            {'Content-Disposition': disposition},
        )
        return None

    POST_ROUTES = {
        '/api/login': post_login,
        '/api/logout': post_logout,
        '/api/import': post_import,
        '/api/logo': post_logo,
        '/api/upload': post_upload,
        '/api/image': post_image,
        '/api/action': post_action,
        '/api/export': post_export,
    }
    action = None
    user = None


if __name__ == '__main__':
    init()
    if sys.argv[1:2] == ['make-superadmin'] and len(sys.argv) == 3:
        # docker compose exec parts-manager python3 app.py make-superadmin <username>
        with connect() as c:
            accounts.make_superadmin(c, sys.argv[2])
        print(f'{sys.argv[2]} is now a super administrator.')
        sys.exit()
    if sys.argv[1:2] == ['snapshot'] and len(sys.argv) == 3:
        # docker compose exec parts-manager python3 app.py snapshot /data/snapshot.zip
        with open(sys.argv[2], 'wb') as f:
            write_snapshot(f)
        print(f'Snapshot written to {sys.argv[2]}.')
        sys.exit()
    server = ThreadingHTTPServer(('0.0.0.0', int(os.environ.get('PORT', '8080'))), Handler)
    print(f'Parts Manager listening on port {server.server_port}', flush=True)
    print(f'Data folder: {DATA.resolve()}', flush=True)
    server.serve_forever()
