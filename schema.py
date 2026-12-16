"""The database schema: created whole for a new database, or upgraded from the previous version.

PRAGMA user_version records the schema version. A release upgrades only the versions in
UPGRADES; an older database must first be upgraded by an older release of the Parts Manager.
"""

import accounts

VERSION = 17
OLDEST = 13  # The oldest version this release upgrades (see UPGRADES).

SCHEMA = """
CREATE TABLE users (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('superadmin','admin','editor','drafter','viewer')),
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  theme TEXT NOT NULL DEFAULT 'system' CHECK(theme IN ('system','light','dark')));
CREATE TABLE sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  credential_hash TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE api_tokens (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
  name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  include_drafts INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, expires INTEGER NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0,
  scope TEXT NOT NULL DEFAULT 'kicad' CHECK(scope IN ('kicad','api')), last_used INTEGER);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE part_prefixes (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE CHECK(length(code)=3 AND code NOT GLOB '*[^A-Z]*'),
  description TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  next_number INTEGER NOT NULL DEFAULT 0 CHECK(next_number BETWEEN 0 AND 1000000),
  exclude_from_bom INTEGER NOT NULL DEFAULT 0 CHECK(exclude_from_bom IN (0,1)));
CREATE TABLE categories (
  id INTEGER PRIMARY KEY, prefix_id INTEGER NOT NULL REFERENCES part_prefixes(id),
  name TEXT NOT NULL COLLATE NOCASE, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  UNIQUE(prefix_id, name));
CREATE TABLE parts (
  id INTEGER PRIMARY KEY, ipn TEXT UNIQUE NOT NULL, mpn TEXT NOT NULL DEFAULT '',
  manufacturer TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT '', package TEXT NOT NULL DEFAULT '',
  parameters TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  minimum INTEGER NOT NULL DEFAULT 0 CHECK(minimum>=0),
  prefix_id INTEGER REFERENCES part_prefixes(id),
  part_number INTEGER CHECK(part_number BETWEEN 0 AND 999999),
  revision INTEGER CHECK(revision BETWEEN 0 AND 99),
  lifecycle TEXT NOT NULL DEFAULT 'draft' CHECK(lifecycle IN ('draft','active','obsolete')),
  created_by INTEGER REFERENCES users(id),
  agent_edit INTEGER NOT NULL DEFAULT 0 CHECK(agent_edit IN (0,1)),
  exclude_from_bom INTEGER NOT NULL DEFAULT 0 CHECK(exclude_from_bom IN (0,1)));
CREATE UNIQUE INDEX parts_number_revision ON parts(prefix_id,part_number,revision);
-- Part numbers of deleted drafts. They are never allocated again.
CREATE TABLE retired_ipns (
  ipn TEXT PRIMARY KEY, prefix_id INTEGER, part_number INTEGER, revision INTEGER,
  deleted TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')));
CREATE TABLE lifecycle_events (
  id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL REFERENCES parts(id),
  old_state TEXT NOT NULL, new_state TEXT NOT NULL, user_id INTEGER REFERENCES users(id),
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
-- Entries keep the part number as text and have no foreign key to parts, so the
-- history of a deleted draft survives it.
CREATE TABLE part_history (
  id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL, ipn TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id), event TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}',
  created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')));
CREATE INDEX part_history_part ON part_history(part_id);
CREATE INDEX part_history_ipn ON part_history(ipn COLLATE NOCASE);
CREATE TABLE stock (
  part_id INTEGER REFERENCES parts(id), location TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK(quantity>=0), PRIMARY KEY(part_id,location));
CREATE TABLE movements (
  id INTEGER PRIMARY KEY, part_id INTEGER REFERENCES parts(id),
  location TEXT NOT NULL, delta INTEGER NOT NULL, reason TEXT NOT NULL,
  created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  user_id INTEGER REFERENCES users(id));
CREATE TABLE cems (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  notes TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)));
-- Every uploaded version is kept. The highest is the one exports run.
CREATE TABLE cem_scripts (
  id INTEGER PRIMARY KEY, cem_id INTEGER NOT NULL REFERENCES cems(id),
  version INTEGER NOT NULL, source TEXT NOT NULL, user_id INTEGER REFERENCES users(id),
  created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  UNIQUE(cem_id,version));
CREATE TABLE part_cems (
  part_id INTEGER NOT NULL REFERENCES parts(id), cem_id INTEGER NOT NULL REFERENCES cems(id),
  PRIMARY KEY(part_id,cem_id));
CREATE TABLE offers (
  id INTEGER PRIMARY KEY, part_id INTEGER REFERENCES parts(id), supplier TEXT NOT NULL,
  sku TEXT NOT NULL DEFAULT '', price TEXT NOT NULL DEFAULT '',
  currency TEXT NOT NULL DEFAULT 'GBP', url TEXT NOT NULL DEFAULT '',
  cem_id INTEGER REFERENCES cems(id),
  preferred INTEGER NOT NULL DEFAULT 0 CHECK(preferred IN (0,1)),
  rot_offset REAL NOT NULL DEFAULT 0, x_offset REAL NOT NULL DEFAULT 0,
  y_offset REAL NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '');
CREATE TABLE attachments (
  id INTEGER PRIMARY KEY, part_id INTEGER REFERENCES parts(id),
  name TEXT NOT NULL, stored TEXT UNIQUE NOT NULL,
  deleted TEXT, deleted_by INTEGER REFERENCES users(id),
  kind TEXT NOT NULL DEFAULT '');
CREATE TABLE images (
  id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL REFERENCES parts(id),
  name TEXT NOT NULL, stored TEXT UNIQUE NOT NULL, mime TEXT NOT NULL,
  main INTEGER NOT NULL DEFAULT 0 CHECK(main IN (0,1)));
CREATE UNIQUE INDEX image_main ON images(part_id) WHERE main=1;
CREATE TABLE boms (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, notes TEXT NOT NULL DEFAULT '',
  assembly_id INTEGER REFERENCES parts(id));
CREATE UNIQUE INDEX bom_assembly ON boms(assembly_id);
CREATE TABLE lines (
  id INTEGER PRIMARY KEY, bom_id INTEGER REFERENCES boms(id) ON DELETE CASCADE,
  part_id INTEGER REFERENCES parts(id), quantity INTEGER NOT NULL CHECK(quantity>0),
  refs TEXT NOT NULL DEFAULT '', UNIQUE(bom_id,part_id));
CREATE TABLE cad_mappings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, part_id INTEGER NOT NULL REFERENCES parts(id),
  label TEXT NOT NULL, symbol TEXT NOT NULL, footprint TEXT NOT NULL DEFAULT '',
  value TEXT NOT NULL DEFAULT '', datasheet TEXT NOT NULL DEFAULT '',
  reference TEXT NOT NULL DEFAULT 'U',
  is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0,1)),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
  exclude_from_sim INTEGER NOT NULL DEFAULT 1 CHECK(exclude_from_sim IN (0,1)),
  UNIQUE(part_id,label));
CREATE UNIQUE INDEX cad_default ON cad_mappings(part_id) WHERE is_default=1;
"""


def upgrade_13(c):
    """Schema 14: each user's colour theme (My account → Appearance)."""
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    try:
        c.execute(
            "ALTER TABLE users ADD COLUMN theme TEXT NOT NULL DEFAULT 'system' "
            "CHECK(theme IN ('system','light','dark'))"
        )
        c.execute('PRAGMA user_version=14')
        c.commit()
    except Exception:
        c.rollback()
        raise


def upgrade_14(c):
    """Schema 15: preview images on parts."""
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    try:
        c.execute(
            'CREATE TABLE images ('
            'id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL REFERENCES parts(id), '
            'name TEXT NOT NULL, stored TEXT UNIQUE NOT NULL, mime TEXT NOT NULL, '
            'main INTEGER NOT NULL DEFAULT 0 CHECK(main IN (0,1)))'
        )
        c.execute('CREATE UNIQUE INDEX image_main ON images(part_id) WHERE main=1')
        c.execute('PRAGMA user_version=15')
        c.commit()
    except Exception:
        c.rollback()
        raise


def upgrade_15(c):
    """Schema 16: attachment types are checked by the app (cems.ATTACHMENT_KINDS), not the
    schema. SQLite cannot drop a CHECK, so the attachments table is rebuilt."""
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    try:
        c.execute(
            'CREATE TABLE attachments_new ('
            'id INTEGER PRIMARY KEY, part_id INTEGER REFERENCES parts(id), '
            'name TEXT NOT NULL, stored TEXT UNIQUE NOT NULL, '
            'deleted TEXT, deleted_by INTEGER REFERENCES users(id), '
            "kind TEXT NOT NULL DEFAULT '')"
        )
        c.execute(
            'INSERT INTO attachments_new(id,part_id,name,stored,deleted,deleted_by,kind) '
            'SELECT id,part_id,name,stored,deleted,deleted_by,kind FROM attachments'
        )
        c.execute('DROP TABLE attachments')
        c.execute('ALTER TABLE attachments_new RENAME TO attachments')
        c.execute('PRAGMA user_version=16')
        c.commit()
    except Exception:
        c.rollback()
        raise


def upgrade_16(c):
    """Schema 17: each prefix's categories, managed by administrators. Seeded with the
    categories parts already have, so every part's category stays valid."""
    if not c.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    try:
        c.execute(
            'CREATE TABLE categories ('
            'id INTEGER PRIMARY KEY, prefix_id INTEGER NOT NULL REFERENCES part_prefixes(id), '
            'name TEXT NOT NULL COLLATE NOCASE, '
            'active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), UNIQUE(prefix_id, name))'
        )
        c.execute(
            'INSERT OR IGNORE INTO categories(prefix_id,name) SELECT DISTINCT prefix_id,category '
            "FROM parts WHERE category!='' ORDER BY prefix_id,category"
        )
        c.execute('PRAGMA user_version=17')
        c.commit()
    except Exception:
        c.rollback()
        raise


# Upgrades from each version to the next: version -> function(connection).
UPGRADES = {13: upgrade_13, 14: upgrade_14, 15: upgrade_15, 16: upgrade_16}


def init(c, username, password):
    """Create a new database (with its first administrator), or upgrade an existing one."""
    c.execute('PRAGMA journal_mode=WAL')
    version = c.execute('PRAGMA user_version').fetchone()[0]
    if version == 0 and not c.execute('SELECT 1 FROM sqlite_master').fetchone():
        c.execute('BEGIN IMMEDIATE')
        try:
            for statement in SCHEMA.split(';'):
                if statement.strip():
                    c.execute(statement)
            c.execute(
                "INSERT INTO users(username,password_hash,role) VALUES (?,?,'admin')",
                (accounts.valid_username(username), accounts.password_hash(password)),
            )
            c.execute("INSERT INTO settings VALUES ('company_name','')")
            c.execute(f'PRAGMA user_version={VERSION}')
            c.commit()
        except Exception:
            c.rollback()
            raise
        return
    if not OLDEST <= version <= VERSION:
        raise SystemExit(
            f'The database is schema version {version}. This release creates version {VERSION} '
            f'and upgrades only from version {OLDEST}. Upgrade it with an older release first.'
        )
    while version < VERSION:
        UPGRADES[version](c)
        version = c.execute('PRAGMA user_version').fetchone()[0]
