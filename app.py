"""Parts Manager: a small, dependency-free LAN application."""
import cad
import csv_imports
import sessions
import structure
import lifecycle
import accounts
import base64
import csv
import hmac
import io
import json
import os
from pathlib import Path
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote

DATA = Path(os.environ.get('DATA_DIR', './data'))
STATIC = Path(__file__).parent / 'static'
USER = os.environ.get('APP_USER', 'admin')
PASSWORD = os.environ.get('APP_PASSWORD', '')
MAX_BODY = 21 * 1024 * 1024

def connect():
    c = sqlite3.connect(DATA / 'parts.sqlite3', timeout=20)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c

def init():
    accounts.password_policy() # Fail clearly on invalid installation policy.
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / 'attachments').mkdir(exist_ok=True)
    with connect() as c:
        c.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS parts (
          id INTEGER PRIMARY KEY, ipn TEXT UNIQUE NOT NULL, mpn TEXT NOT NULL DEFAULT '',
          manufacturer TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
          category TEXT NOT NULL DEFAULT '', package TEXT NOT NULL DEFAULT '',
          parameters TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
          minimum INTEGER NOT NULL DEFAULT 0 CHECK(minimum>=0));
        CREATE TABLE IF NOT EXISTS stock (
          part_id INTEGER REFERENCES parts(id), location TEXT NOT NULL,
          quantity INTEGER NOT NULL CHECK(quantity>=0), PRIMARY KEY(part_id,location));
        CREATE TABLE IF NOT EXISTS movements (
          id INTEGER PRIMARY KEY, part_id INTEGER REFERENCES parts(id),
          location TEXT NOT NULL, delta INTEGER NOT NULL, reason TEXT NOT NULL,
          created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')));
        CREATE TABLE IF NOT EXISTS offers (
          id INTEGER PRIMARY KEY, part_id INTEGER REFERENCES parts(id), supplier TEXT NOT NULL,
          sku TEXT NOT NULL DEFAULT '', price TEXT NOT NULL DEFAULT '', currency TEXT NOT NULL DEFAULT 'GBP',
          url TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS attachments (
          id INTEGER PRIMARY KEY, part_id INTEGER REFERENCES parts(id),
          name TEXT NOT NULL, stored TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS boms (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, notes TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS lines (
          id INTEGER PRIMARY KEY, bom_id INTEGER REFERENCES boms(id) ON DELETE CASCADE,
          part_id INTEGER REFERENCES parts(id), quantity INTEGER NOT NULL CHECK(quantity>0),
          refs TEXT NOT NULL DEFAULT '', UNIQUE(bom_id,part_id));

        ''')
        accounts.migrate(c, USER, PASSWORD)
        lifecycle.migrate(c)
        structure.migrate(c)
        sessions.init(c)
        if c.execute('PRAGMA user_version').fetchone()[0]<5:
            c.execute('ALTER TABLE parts DROP COLUMN part_type')
            c.execute('PRAGMA user_version=5')
        cad.migrate(c)

def rows(c, sql, args=()):
    return [dict(r) for r in c.execute(sql, args)]

def integer(v, minimum=0):
    if isinstance(v, bool) or str(v).strip() != str(int(v)) or int(v)<minimum:
        raise ValueError('Enter a whole number of at least %s.' % minimum)
    return int(v)

def clean(d, k, required=False):
    s = str(d.get(k, '')).strip()
    if len(s)>10000 or (required and not s):
        raise ValueError('Check the '+k+' field.')
    return s

def copy_design(c,source_id,new_id,ipn):
    source=c.execute('SELECT * FROM boms WHERE assembly_id=?',(source_id,)).fetchone()
    if source:
        name='BOM '+ipn
        while c.execute('SELECT 1 FROM boms WHERE name=?',(name,)).fetchone():name+=' copy'
        bid=c.execute('INSERT INTO boms(name,notes,assembly_id) VALUES (?,?,?)',(name,source['notes'],new_id)).lastrowid
        c.execute('INSERT INTO lines(bom_id,part_id,quantity,refs) SELECT ?,part_id,quantity,refs FROM lines WHERE bom_id=?',(bid,source['id']))
    cad.copy(c,source_id,new_id)

def mutate(c, d, user=None):
    action = d.get('action')
    if action in ('cad_save','cad_remove','token_create','token_revoke'):return cad.action(c,d,user)
    if action=='settings':return structure.configure(c,d,user)
    if action in ('lifecycle','assembly_bom'):return lifecycle.action(c,d,user)
    if action in ('user','prefix','remove_prefix','password'):
        return accounts.action(c,d,user)
    if action == 'duplicate':
        if not user or user['role']=='viewer':raise PermissionError('Read-only account.')
        if not c.in_transaction:c.execute('BEGIN IMMEDIATE')
        source=lifecycle.part(c,integer(d['source_id'],1))
        keys=['mpn','manufacturer','description','category','package','parameters','notes','minimum']
        # Only specification fields are inherited; operational records start empty.
        values={key:d.get(key,source[key]) for key in keys}
        result=mutate(c,dict(values,action='part',prefix_id=d.get('prefix_id',source['prefix_id'])),user)
        new_id=result['id']
        ipn=c.execute('SELECT ipn FROM parts WHERE id=?',(new_id,)).fetchone()[0]
        copy_design(c,source['id'],new_id,ipn)
        return result
    if action == 'revision':
        c.execute('BEGIN IMMEDIATE') if not c.in_transaction else None
        old=c.execute('SELECT * FROM parts WHERE id=?',(integer(d['id'],1),)).fetchone()
        if not old or old['prefix_id'] is None: raise ValueError('Only numbered parts can have new revisions.')
        prefix=c.execute('SELECT * FROM part_prefixes WHERE id=? AND active=1',(old['prefix_id'],)).fetchone()
        if not prefix: raise ValueError('The prefix is inactive.')
        rev=c.execute('SELECT MAX(revision)+1 FROM parts WHERE prefix_id=? AND part_number=?',(old['prefix_id'],old['part_number'])).fetchone()[0]
        if rev>99: raise ValueError('Revision limit reached.')
        ipn=f"{prefix['code']}-{old['part_number']:06d}-{rev:02d}"
        keys=['mpn','manufacturer','description','category','package','parameters','notes','minimum']
        values=[old[k] for k in keys]+[ipn,old['prefix_id'],old['part_number'],rev]
        keys+=['ipn','prefix_id','part_number','revision']
        cur=c.execute('INSERT INTO parts ('+','.join(keys)+') VALUES ('+','.join('?' for _ in keys)+')',values)
        new_id=cur.lastrowid
        copy_design(c,old['id'],new_id,ipn)
        return {'id':new_id}
    if action == 'part':
        c.execute('BEGIN IMMEDIATE') if not c.in_transaction else None
        if d.get('id'):
            if lifecycle.part(c,d['id'])['lifecycle']!='draft':raise ValueError('Released or obsolete specifications are locked. Create a new revision.')
            current=c.execute('SELECT ipn FROM parts WHERE id=?',(d['id'],)).fetchone()
            if not current: raise ValueError('Part not found.')
            d={**d,'ipn':current['ipn']}
        else:
            ipn,prefix_id,number,revision=accounts.allocate(c,d)
            d={**d,'ipn':ipn}
        keys = ['ipn','mpn','manufacturer','description','category','package','parameters','notes']
        values = [clean(d,k,k=='ipn') for k in keys] + [integer(d.get('minimum',0))]
        if d.get('id'):
            if not c.execute('SELECT 1 FROM parts WHERE id=?',(d['id'],)).fetchone():
                raise ValueError('Part not found.')
            c.execute('UPDATE parts SET '+','.join(k+'=?' for k in keys+['minimum'])+' WHERE id=?', values+[d['id']])
            return {'id':d['id']}
        cur = c.execute('INSERT INTO parts ('+','.join(keys+['minimum'])+') VALUES ('+','.join('?' for _ in values)+')',values)
        c.execute('UPDATE parts SET prefix_id=?,part_number=?,revision=? WHERE id=?',(prefix_id,number,revision,cur.lastrowid))
        if clean(d,'supplier') or clean(d,'sku'):
            if not clean(d,'supplier'):raise ValueError('Enter a supplier name for the stock code.')
            c.execute('INSERT INTO offers(part_id,supplier,sku) VALUES (?,?,?)',(cur.lastrowid,clean(d,'supplier'),clean(d,'sku')))
        return {'id':cur.lastrowid}
    if action == 'stock':
        part = integer(d['part_id'],1)
        location = clean(d,'location',True)
        delta = integer(d['delta'],-1000000000)
        if not delta: raise ValueError('Adjustment cannot be zero.')
        reason = clean(d,'reason',True)
        c.execute('BEGIN IMMEDIATE') if not c.in_transaction else None
        old = c.execute('SELECT quantity FROM stock WHERE part_id=? AND location=?',(part,location)).fetchone()
        new = (old['quantity'] if old else 0) + delta
        if new<0: raise ValueError('This would make stock negative at that location.')
        c.execute('INSERT INTO stock VALUES (?,?,?) ON CONFLICT(part_id,location) DO UPDATE SET quantity=excluded.quantity',(part,location,new))
        c.execute('INSERT INTO movements(part_id,location,delta,reason,user_id) VALUES (?,?,?,?,?)',(part,location,delta,reason,user['id'] if user else None))
    elif action == 'offer':
        url = clean(d,'url')
        if url and urlparse(url).scheme not in ('http','https'): raise ValueError('Use an http or https supplier URL.')
        price = clean(d,'price')
        if price:
            from decimal import Decimal, InvalidOperation
            try:
                value=Decimal(price)
                if not value.is_finite() or value<0: raise ValueError('Price must be nonnegative.')
            except InvalidOperation: raise ValueError('Enter a valid price.')
        c.execute('INSERT INTO offers(part_id,supplier,sku,price,currency,url) VALUES (?,?,?,?,?,?)',
          (integer(d['part_id'],1),clean(d,'supplier',True),clean(d,'sku'),price,clean(d,'currency',True),url))
    elif action == 'remove_offer':
        c.execute('DELETE FROM offers WHERE id=?',(integer(d['id'],1),))
    elif action == 'bom':
        raise ValueError('Create a BOM from an assembly part instead.')
    elif action == 'line':
        c.execute('BEGIN IMMEDIATE') if not c.in_transaction else None
        parent=lifecycle.owner(c,d['bom_id'])
        child=lifecycle.part(c,d['part_id'])
        existing=c.execute('SELECT 1 FROM lines WHERE bom_id=? AND part_id=?',(d['bom_id'],child['id'])).fetchone()
        if child['lifecycle']=='obsolete' and not existing:raise ValueError('Obsolete parts cannot be added to new BOM lines.')
        if lifecycle.cycle(c,parent['id'],child['id']):raise ValueError('Circular assembly BOMs are not allowed.')
        c.execute('INSERT INTO lines(bom_id,part_id,quantity,refs) VALUES (?,?,?,?) ON CONFLICT(bom_id,part_id) DO UPDATE SET quantity=excluded.quantity,refs=excluded.refs',
          (integer(d['bom_id'],1),integer(d['part_id'],1),integer(d['quantity'],1),clean(d,'refs')))
    elif action == 'remove_line':
        c.execute('BEGIN IMMEDIATE') if not c.in_transaction else None
        line=c.execute('SELECT bom_id FROM lines WHERE id=?',(integer(d['id'],1),)).fetchone()
        if not line:raise ValueError('BOM line not found.')
        lifecycle.owner(c,line[0])
        c.execute('DELETE FROM lines WHERE id=?',(integer(d['id'],1),))
    else: raise ValueError('Unknown action.')
    return {'ok':True}

class Handler(BaseHTTPRequestHandler):
    server_version='PartsManager'
    def setup(self):
        super().setup()
        self.connection.settimeout(30)
    def send(self, status, body, mime='application/json', extra=None):
        if not isinstance(body,bytes): body = body.encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers()
        self.wfile.write(body)
    def auth(self):
        with connect() as c:
            self.user=sessions.authenticate(c,self.headers.get('Cookie',''))
        if self.user: return True
        if not urlparse(self.path).path.startswith('/api/'):
            self.send(303,'','text/plain',{'Location':'/login'})
        else:self.send(401,json.dumps({'error':'Please sign in.'}))
        return False
    def do_GET(self):
        public={'/login':('login.html','text/html; charset=utf-8'),'/login.js':('login.js','application/javascript'),'/style.css':('style.css','text/css')}
        path=urlparse(self.path).path
        if path.startswith('/kicad-api/'):
            with connect() as c:
                token=cad.authenticate(c,self.headers.get('Authorization',''))
                if not token:return self.send(401,json.dumps({'error':'A valid KiCad token is required.'}))
                status,result=cad.response(c,path,token)
                return self.send(status,json.dumps(result))
        if path in public:
            name,mime=public[path];return self.send(200,(STATIC/name).read_bytes(),mime)
        if not self.auth(): return
        try:
            p=urlparse(self.path)
            if p.path in ('/','/app.js','/style.css'):
                name={'/':'index.html','/app.js':'app.js','/style.css':'style.css'}[p.path]
                mime={'/':'text/html; charset=utf-8','/app.js':'application/javascript','/style.css':'text/css'}[p.path]
                return self.send(200,(STATIC/name).read_bytes(),mime)
            with connect() as c:
                if p.path in ('/templates/parts.csv','/templates/bom.csv'):
                    kind='parts' if 'parts.csv' in p.path else 'bom'
                    return self.send(200,csv_imports.template(kind),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename="'+kind+'-template.csv"'})
                if p.path=='/branding/logo':
                    config=structure.settings(c);name=config.get('logo_file')
                    if not name:return self.send(404,'No logo','text/plain')
                    return self.send(200,(DATA/'branding'/name).read_bytes(),config['logo_mime'])
                if p.path=='/api/where-used':
                    qs=parse_qs(p.query)
                    return self.send(200,json.dumps(structure.where_used(c,int(qs['id'][0]),qs.get('all',['0'])[0]=='1')))
                if p.path=='/api/structure':
                    qs=parse_qs(p.query)
                    return self.send(200,json.dumps(structure.explode(c,int(qs['id'][0]),int(qs.get('build',['1'])[0]))))
                if p.path=='/api/cad':
                    return self.send(200,json.dumps(cad.mappings(c,int(parse_qs(p.query)['part_id'][0]))))
                if p.path=='/api/tokens':
                    return self.send(200,json.dumps(cad.tokens(c,self.user)))
                if p.path=='/api/state':
                    result={
                      'password_policy':accounts.password_policy(),
                      'settings':structure.settings(c),
                      'me':{k:self.user[k] for k in ('id','username','role')},
                      'prefixes':rows(c,'SELECT * FROM part_prefixes ORDER BY code'),
                      'users':rows(c,'SELECT id,username,role,active FROM users ORDER BY username') if self.user['role']=='admin' else [],
                      'parts':rows(c,'SELECT p.*, COALESCE((SELECT SUM(quantity) FROM stock WHERE part_id=p.id),0) AS quantity FROM parts p ORDER BY ipn COLLATE NOCASE'),
                      'boms':rows(c,'SELECT * FROM boms ORDER BY name COLLATE NOCASE')}
                    return self.send(200,json.dumps(result))
                if p.path=='/api/part':
                    id=int(parse_qs(p.query)['id'][0])
                    result={t:rows(c,'SELECT * FROM '+t+' WHERE part_id=?',(id,)) for t in ('stock','offers','attachments')}
                    result['movements']=rows(c,"SELECT m.*,u.username FROM movements m LEFT JOIN users u ON u.id=m.user_id WHERE part_id=? ORDER BY m.id DESC LIMIT 100",(id,))
                    return self.send(200,json.dumps(result))
                if p.path=='/api/bom':
                    id=int(parse_qs(p.query)['id'][0])
                    return self.send(200,json.dumps(rows(c,'SELECT * FROM lines WHERE bom_id=?',(id,))))
                if p.path.startswith('/attachment/'):
                    row=c.execute('SELECT * FROM attachments WHERE id=?',(int(p.path.split('/')[-1]),)).fetchone()
                    if not row: return self.send(404,'Not found','text/plain')
                    return self.send(200,(DATA/'attachments'/row['stored']).read_bytes(),'application/octet-stream',{'Content-Disposition':"attachment; filename*=UTF-8''"+quote(row['name'],safe='')})
                if p.path=='/export.csv':
                    out=io.StringIO(newline=''); w=csv.writer(out)
                    data=rows(c,'SELECT p.*, COALESCE((SELECT SUM(quantity) FROM stock WHERE part_id=p.id),0) AS quantity FROM parts p ORDER BY ipn')
                    if data:
                        w.writerow(data[0].keys())
                        for r in data:
                            w.writerow([("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v) for v in r.values()])
                    else: w.writerow(['id','ipn','mpn','manufacturer','description','category','package','parameters','notes','minimum','quantity'])
                    return self.send(200,out.getvalue(),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename="parts.csv"'})
            self.send(404,'Not found','text/plain')
        except (ValueError,KeyError) as e: self.send(400,json.dumps({'error':str(e)}))
    def do_POST(self):
        path=urlparse(self.path).path
        if path.startswith('/kicad-api/'):return self.send(405,json.dumps({'error':'Read-only API.'}),extra={'Allow':'GET'})
        if path not in ('/api/login','/api/logout') and not self.auth(): return
        if self.headers.get('X-Parts-Request')!='1': return self.send(403,json.dumps({'error':'Request rejected.'}))
        if self.headers.get('Sec-Fetch-Site')=='cross-site': return self.send(403,json.dumps({'error':'Cross-site request rejected.'}))
        origin=self.headers.get('Origin')
        if origin and urlparse(origin).netloc!=self.headers.get('Host'):return self.send(403,json.dumps({'error':'Cross-origin request rejected.'}))
        stored=None
        try:
            n=int(self.headers.get('Content-Length','0'))
            if path in ('/api/login','/api/logout') and n>8192:raise ValueError('Request too large.')
            if n<=0 or n>MAX_BODY: raise ValueError('File/request exceeds the 20 MB limit.')
            body=self.rfile.read(n)
            if len(body)!=n: raise ValueError('Incomplete request.')
            with connect() as c:
                p=urlparse(self.path)
                if p.path=='/api/login':
                    if self.headers.get_content_type()!='application/json':raise ValueError('Expected JSON.')
                    d=json.loads(body)
                    if not isinstance(d,dict):raise ValueError('Expected an object.')
                    token=sessions.login(c,d.get('username'),d.get('password',''),self.headers.get('Cookie',''))
                    if not token:return self.send(401,json.dumps({'error':'Incorrect username or password.'}))
                    c.commit()
                    return self.send(200,json.dumps({'ok':True}),extra={'Set-Cookie':sessions.cookie(token)})
                elif p.path=='/api/logout':
                    sessions.revoke(c,self.headers.get('Cookie',''));c.commit()
                    return self.send(200,json.dumps({'ok':True}),extra={'Set-Cookie':sessions.cookie('',clear=True)})
                elif p.path=='/api/import':
                    if self.user['role']=='viewer':raise PermissionError('Read-only account.')
                    d=json.loads(body)
                    if not isinstance(d,dict):raise ValueError('Expected an object.')
                    result=csv_imports.run(c,d,self.user,mutate)
                elif p.path=='/api/logo':
                    if self.user['role']!='admin':raise PermissionError('Administrator access required.')
                    mime=structure.logo_mime(body)
                    folder=DATA/'branding';folder.mkdir(exist_ok=True)
                    stored=folder/secrets.token_hex(24);stored.write_bytes(body)
                    for key,value in [('logo_file',stored.name),('logo_mime',mime)]:
                        c.execute('INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
                    result={'ok':True}
                elif p.path=='/api/upload':
                    if self.user['role']=='viewer': raise PermissionError('Read-only account.')
                    qs=parse_qs(p.query); part=int(qs['part_id'][0]); name=qs['name'][0].replace('\\','/').split('/')[-1]
                    if not name or len(name)>255: raise ValueError('Invalid filename.')
                    if n>20*1024*1024: raise ValueError('Files must be 20 MB or smaller.')
                    if not c.execute('SELECT 1 FROM parts WHERE id=?',(part,)).fetchone(): raise ValueError('Part not found.')
                    stored=DATA/'attachments'/secrets.token_hex(24)
                    stored.write_bytes(body)
                    c.execute('INSERT INTO attachments(part_id,name,stored) VALUES (?,?,?)',(part,name,stored.name))
                    result={'ok':True}
                elif p.path=='/api/action':
                    if self.headers.get_content_type()!='application/json': raise ValueError('Expected JSON.')
                    d=json.loads(body)
                    if not isinstance(d,dict): raise ValueError('Expected an object.')
                    if self.user['role']=='viewer' and d.get('action') not in ('password','token_create','token_revoke'): raise PermissionError('Read-only account.')
                    result=mutate(c,d,self.user)
                else: return self.send(404,json.dumps({'error':'Not found.'}))
            self.send(200,json.dumps(result))
        except PermissionError as e:
            self.send(403,json.dumps({'error':str(e)}))
        except sqlite3.IntegrityError:
            if stored: stored.unlink(missing_ok=True)
            self.send(400,json.dumps({'error':'Duplicate username, prefix, part number or BOM name, or referenced record no longer exists.'}))
        except (ValueError,KeyError,TypeError,OverflowError) as e:
            if stored: stored.unlink(missing_ok=True)
            self.send(400,json.dumps({'error':str(e)}))
        except Exception:
            if stored: stored.unlink(missing_ok=True)
            self.log_error('Unexpected error while processing request')
            self.send(500,json.dumps({'error':'Unable to save. Check free disk space and server logs.'}))

if __name__=='__main__':
    init()
    server=ThreadingHTTPServer(('0.0.0.0',int(os.environ.get('PORT','8080'))),Handler)
    print('Parts Manager listening on port '+str(server.server_port),flush=True)
    server.serve_forever()
