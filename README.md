# Parts Manager

A small self-hosted web app for managing electronic parts: controlled part numbers with
revisions, stock by location, suppliers, attachments, nested BOMs, a read-only KiCad
library API and assembly exports for contract manufacturers. It is a single Python process
using the standard library and SQLite, plus the Starlark interpreter for export scripts,
packaged to run with Docker Compose on a NAS (written for Synology, works on any Docker host).

**Scripts and AI agents:** everything can be done over a token-authenticated JSON API
without the web interface. See [Using it from scripts and AI agents](#using-it-from-scripts-and-ai-agents)
and the full reference in [API.md](API.md).

- [Installation](#installation)
- [First-time setup](#first-time-setup)
- [Configuration reference](#configuration-reference)
- [Using Parts Manager](#using-parts-manager)
- [Using it from scripts and AI agents](#using-it-from-scripts-and-ai-agents)
- [Where the data lives](#where-the-data-lives)
- [Moving the data to another folder](#moving-the-data-to-another-folder)
- [Backup, restore and upgrades](#backup-restore-and-upgrades)
- [Development](#development)

## Installation

You need Docker with the Compose plugin (on Synology DSM 7.2+: **Container Manager**).

1. **Copy the project** to a folder on the NAS, for example `/volume1/docker/parts-manager`
   (clone this repository or copy its files; `data/` and `.env` are not part of the repository).

2. **Find the user that will own the data.** SSH into the NAS and run `id <username>` for the
   account that should own the files, e.g. `uid=1030(tom) gid=100(users)`.

3. **Create the data folder** owned by that user. The container does not change ownership
   itself:

   ```bash
   mkdir data
   ```

   (If you created it as another user: `sudo chown 1030:100 data`.)

4. **Create `.env`** from the example and edit it:

   ```bash
   cp .env.example .env
   ```

   Set `PUID`/`PGID` to the numbers from step 2, and set `APP_PASSWORD` to the initial
   administrator password (at least `PASSWORD_MIN_LENGTH` characters, default 12). Keep the
   single quotes around the password so Compose does not interpret `$` characters.

5. **Build and start:**

   ```bash
   docker compose up -d --build
   ```

   In Container Manager: **Project → Create**, choose the folder, use the existing
   `compose.yaml`, and build.

6. Open `http://<nas-address>:8085` and sign in with `APP_USER` (default `admin`) and
   `APP_PASSWORD`.

The container listens on 8080 internally; Compose publishes it on port 8085. To use another
port, change the left-hand side of `"8085:8080"` in `compose.yaml`.

`APP_USER`/`APP_PASSWORD` are only used to create the first administrator when the database
is new. After that, accounts and passwords are managed in the web interface and changing
these values has no effect.

## First-time setup

Sign in as the administrator and work through the sidebar:

1. **Part prefixes** — create at least one prefix before anyone can add parts. A prefix is
   exactly three capital letters with a description, e.g. `RES` Resistors, `CAP` Capacitors,
   `PCB` Circuit boards. Part numbers are allocated per prefix as `RES-000000-00`,
   `RES-000001-00`, … (prefix, six-digit number, two-digit revision). Numbers are never
   reused. A prefix in use cannot be renamed or deleted, only deactivated. Tick *Exclude new
   parts from the BOM by default* for prefixes such as mounting holes or fiducials.
2. **Users** — add accounts with one of these roles:

   | Role          | Can do                                                                  |
   | ------------- | ----------------------------------------------------------------------- |
   | Super administrator | Everything an Administrator can, plus change parts in **any** lifecycle state (see below) |
   | Administrator | Everything, including users, prefixes and company settings              |
   | Editor        | Create and edit any part, stock, suppliers, BOMs, CAD data and CSV imports; release and obsolete parts; delete drafts and files |
   | Drafter       | Create parts (always Draft), CSV import, and fill in drafts it may work on (see below). New revision and duplicate of any part. Cannot adjust stock, release or obsolete anything. |
   | Read only     | View everything; change own password; manage own KiCad tokens           |

   Only Administrators can restore deleted files.

   A **Super administrator** is not bound by lifecycle locks: on Active and Obsolete parts it
   can edit the specification, BOM, CAD mappings and files, undo changes and delete the part
   (if it is not used in a BOM and has no stock records), and it can move a part to any
   lifecycle state, including back to Draft. Every change is recorded in the part's change
   history like any other. Rules that keep the data consistent still apply: a part with a
   BOM can only be made Active when all its BOM parts are Active, obsolete parts cannot be
   added to BOMs, BOMs cannot be circular and part numbers are never reused. Only a super
   administrator can make, change or remove super administrators. Make the first one from
   the server, for an existing account:

   ```bash
   docker compose exec parts-manager python3 app.py make-superadmin admin
   ```

   Every role sees all parts, including drafts. Each part records who created it (shown as
   *Created by* in the part details). A Drafter may work on a draft it created, or on a draft
   an Editor or Administrator has opened to drafters by ticking **Allow drafters to edit this
   part while it is in Draft** on the part form. That lets a person start a part and have an
   agent fill it in, while every other draft stays protected. What a Drafter may do:

   | Drafter can…                                   | Its own drafts | Drafts opened to drafters | Other drafts | Released or obsolete parts |
   | ---------------------------------------------- | -------------- | ------------------------- | ------------ | -------------------------- |
   | Edit specification, BOM, CAD mappings          | Yes            | Yes                       | No           | No (locked for everyone)   |
   | Add or remove suppliers                        | Yes            | Yes                       | No           | No                         |
   | Add or delete files                            | Yes            | Yes                       | No           | No (locked for everyone)   |
   | Delete the part                                | Yes            | No                        | No           | No (never, for anyone)     |
   | New revision, duplicate                        | Yes            | Yes                       | Yes          | Yes                        |
   | Adjust stock, release, obsolete, open to drafters | No          | No                        | No           | No                         |

   New revisions and duplicates belong to whoever created them and start closed to other
   drafters. Parts created before the Drafter role existed have no recorded creator. An
   Editor or Administrator releases a Drafter's parts when they are ready.
3. **Company settings** — optional company name and logo (PNG, JPEG, GIF or WebP, max 2 MB)
   shown in the sidebar.
4. **My account** — change your own password.

If you access the app only through HTTPS (e.g. via the DSM reverse proxy), set
`SESSION_COOKIE_SECURE=true` in `.env` and recreate the container. Leave it `false` for plain
`http://` access on your home network.

## Configuration reference

All settings go in `.env` next to `compose.yaml`. After changing them, run
`docker compose up -d` to recreate the container.

| Variable                | Default       | Meaning                                                                        |
| ----------------------- | ------------- | ------------------------------------------------------------------------------ |
| `DATA_PATH`             | `./data`      | Folder on the NAS holding the database, attachments and logo. Relative paths are relative to `compose.yaml`. |
| `PUID` / `PGID`         | `1030` / `100`| User and group the container runs as; must be able to write `DATA_PATH`.       |
| `APP_USER`              | `admin`       | Username of the first administrator (new databases only).                      |
| `APP_PASSWORD`          | *(empty)*     | Password of the first administrator (new databases only).                      |
| `PASSWORD_MIN_LENGTH`   | `12`          | Minimum length for new or changed passwords (0–1024).                          |
| `ALLOW_EMPTY_PASSWORDS` | `false`       | Allow accounts with a blank password. Non-blank passwords still need the minimum length. |
| `SESSION_COOKIE_SECURE` | `false`       | Set `true` when the app is only reached over HTTPS.                            |

Password policy changes apply only to passwords set afterwards; existing passwords keep
working.

When running `app.py` directly (without Docker), two more variables apply: `DATA_DIR`
(data folder, default `./data`) and `PORT` (default `8080`). In the container these are fixed
to `/data` and `8080`; use `DATA_PATH` and the Compose port mapping instead.

## Using Parts Manager

### Parts and lifecycle

**+ Add part** chooses a prefix and allocates the next number at revision `00`. Parts have
manufacturer, manufacturer part number (MPN), description, category, package, parameters,
notes and a minimum stock level. Categories, parameters and locations are free text.
*Exclude from BOM* starts with the prefix's default and can be changed on a draft; KiCad
then leaves the part out of its BOM.

Every part has a lifecycle:

- **Draft** — new parts start here. The specification, BOM and CAD mappings can be edited.
- **Active** — *Release as Active* locks the specification, BOM, CAD mappings and files. A part
  with a BOM can only be released when every part in its BOM is Active. Editors and
  Administrators can still change a released mapping's value, datasheet, simulation, preferred
  and enabled settings; its name, symbol, footprint and reference stay locked.
- **Obsolete** — kept with its stock and history, but cannot be added to new BOM lines.

Each revision has its own lifecycle. Releasing `-01` does not change `-00`: both stay Active,
and either can be used in BOMs, stocked and chosen in KiCad, until you mark the old one
Obsolete. Assemblies that already use an obsolete revision keep it; a new revision of such an
assembly copies the line but cannot be released until it uses an Active revision instead.

Allowed changes are Draft → Active → Obsolete and Draft → Obsolete. Released and obsolete
parts are never deleted.

A draft that was never released can be deleted with **Delete draft** (Editors and
Administrators: any draft; Drafters: their own). Its BOM, CAD mappings, suppliers and files go
with it. Deletion is refused while the draft is used in any BOM or has any stock or stock
history. Its part number is never used again: deleting `RES-000012-01` leaves a gap, and the
next revision is `-02`. This matters because the draft may already have been placed in a
design (for example through a KiCad token that includes drafts).

To change a released part, open it and choose **New revision**: this creates the same number
with the next revision (e.g. `-01`) in Draft, copying the specification, BOM, CAD mappings,
supplier entries (with their CEM corrections) and files (each file is copied, so the new
revision can delete or replace it without affecting the released one).
**Duplicate part** instead creates a *new* part number from the same specification (also
copying BOM and CAD mappings, but not stock, suppliers, history or attachments).

The catalogue filters by text, category, lifecycle (default: Draft & active) and low stock.

### Stock, suppliers and attachments

In a part's details:

- **Stock** — adjust the quantity at a named location by a positive or negative amount with a
  reason. Stock cannot go negative. Each adjustment is recorded with the user and time; the
  latest 100 movements are shown.
- **Suppliers** — any number of supplier entries with stock code, price, currency and link.
  **Edit** changes an entry. An entry can be linked to a CEM (contract manufacturer), making
  its stock code that CEM's part number, with placement corrections for that CEM (see
  [CEM exports](#cem-exports)).
- **Attachments** — upload files up to 20 MB (datasheets, drawings) and download them again.
  Each file has a type (Datasheet, Schematic, Gerbers, Position file, Assembly drawing or Other);
  CEM exports read the position file and Gerbers.
  Files can be added and deleted only while a part is a draft; they are locked on release like
  the specification. **✕** deletes a file; the file is kept on disk, and an Administrator can
  restore it from **Deleted files** while the part is still a draft.
- **Change history** — every change to the part: who, when, and old → new values. It covers
  the specification, lifecycle, BOM lines, CAD mappings, suppliers, files and the
  *open to drafters* setting. The history of a deleted draft is kept (see `GET /api/history` in
  [API.md](API.md)). Stock adjustments have their own history above it. Changes made before
  the change log was added (version 10 of the database) are not listed.
- **Undo** — while a part is a draft, **Undo** next to a change in its history reverses that one
  change, for example a bad edit by an agent. You need the same permission as for making the
  change by hand (restoring a deleted file is for Administrators). If something has changed the
  same field or row since, the undo is refused: undo the later change first. Each undo is
  recorded in the history, and undoing an undo redoes the change. Creating, deleting, lifecycle
  changes and stock cannot be undone, nor can some changes logged before undo was added.

**Export catalogue** in the sidebar downloads all parts with total stock as CSV. This is a
convenience export, not a backup.

### BOMs and structure

Any Draft part can have a BOM: open the part and choose **Create BOM**, then add lines (part
revision, quantity, reference designators). BOM lines point to an exact part revision.
Nested BOMs are allowed; circular ones are rejected. **Parts with BOMs** lists all parts
that have one.

From a part you can see **Where used** (which BOMs include it, optionally through
higher-level assemblies and across all revisions) and, for a part with a BOM, the expanded
tree and flattened totals for a build quantity, compared with stock on hand.

### CEM exports

Administrators add the contract manufacturers (CEMs) that assemble boards under **CEMs**,
each with an export script that writes its BOM and placement files. On an assembly part,
**Assembly exports** lists the CEMs that can build it. **Export…** checks the BOM against the
file marked as the position file, shows what will be produced, and downloads a zip. Each
download is recorded in the part's change history. See [EXPORTS.md](EXPORTS.md) for setting
up, the checks, placement corrections and writing scripts. A JLCPCB script is included in
[`cem_scripts/`](cem_scripts).

### CSV import

**Import parts CSV** (sidebar) creates many Draft parts at once. Download the template from
the dialog. Columns:

```csv
prefix,description,manufacturer,manufacturer_pn,supplier,supplier_stock_code,package,parameters,notes
RES,10k resistor,UNI-ROYAL,0603WAF1002T5E,JLCPCB,C25804,0603,10 kΩ; 1%,Example only
```

`prefix` and `description` are required; the prefix must exist and be active.

**Import BOM CSV** (from a Draft part's BOM) adds lines:

```csv
part_number,quantity,references
RES-000000-00,2,"R1,R2"
CAP-000000-00,1,C1
```

*Merge* updates matching lines and keeps the others; *Replace* replaces the whole BOM. Rows for
parts marked *Exclude from BOM* are skipped, with a warning in the preview.

Both imports show a preview first (nothing is saved and no numbers are used), with errors
per row and warnings about possible duplicates. Confirming saves everything in one
transaction or nothing. Files must be UTF-8 CSV, at most 1 MB and 500 rows.

### KiCad integration

Parts Manager can act as a KiCad HTTP symbol library, so you can place parts from your
catalogue directly in KiCad schematics.

1. Open a **Draft** part and add a **CAD mapping**: a name, KiCad symbol (e.g. `Device:R`),
   optional footprint (e.g. `Resistor_SMD:R_0603_1608Metric`), value, reference prefix
   (e.g. `R`) and optional datasheet URL. A part can have several mappings.
2. Release the part. Each mapping's name, symbol, footprint and reference are locked with the
   revision; Editors and Administrators can still change its value, datasheet, simulation,
   preferred and enabled settings. KiCad copies these into a symbol when it is placed, so
   existing schematics pick up a change only through *Update Symbols from Library*.
3. Open **KiCad integration** in the sidebar and create a token. Tick *Include draft parts*
   if you also want drafts in KiCad. Lifetime 0 days means it never expires.
4. **Download the `.kicad_httplib` file straight away** — the token is shown only once.
   Keep the file private; it contains the token.
5. In KiCad: **Preferences → Manage Symbol Libraries**, add the file.

The symbol and footprint libraries named in mappings must be installed in KiCad under the
same nicknames. Tokens are read-only and can only read the catalogue (not stock,
attachments or accounts). Revoke tokens from the same screen. Parts marked *Exclude from BOM*
are sent to KiCad with its *Exclude from bill of materials* attribute set. Obsolete parts disappear from
KiCad's chooser but existing designs can still resolve them.

## Using it from scripts and AI agents

Agents use the same accounts and roles as people, through the HTTP API in [API.md](API.md):

1. **Create a user for the agent** (as an administrator):
   1. In the sidebar, click **Users**, then **+ Add user**.
   2. Enter a username such as `parts-agent` and a password. You need the password once, to
      sign in and create the token.
   3. Choose the **Role**. For an agent that proposes new parts for a person to review,
      choose **Drafter**: it can create parts and fill them in (suppliers, attachments, BOMs,
      KiCad mappings), on its own drafts and on drafts you open to drafters; it cannot adjust
      stock or release anything. An Editor or
      Administrator reviews and releases its parts. Every change it makes appears in the part's
      change history under its username. Choose **Read
      only** for an agent that only looks things up, or **Editor** to let it change any part
      and release parts.
   4. Leave **Status** as Active and save.
2. **Create the agent's API token:**
   1. In the sidebar, click **Switch user** and sign in as the agent's user.
   2. Click **My account**. Under **API tokens**, enter a name (e.g. `Parts agent`) and an
      expiry in days (`0` means it never expires), then click **Create API token**.
   3. Copy the token straight away; it is shown only once. If you lose it, revoke it and
      create a new one.
   4. Click **Switch user** to sign back in as yourself.
3. **Give the agent** the token, the app's address (e.g. `http://nas.home.arpa:8085`) and
   [API.md](API.md). Keep the token private, like a password; for example, pass it to the agent
   in an environment variable such as `PARTS_TOKEN` rather than pasting it into prompts or files
   that are shared.
4. The agent sends `Authorization: Bearer <token>` with every request. It starts with
   `GET /api/me` (its role and permissions), searches with `GET /api/parts?search=…`, reads a
   part with `GET /api/parts/RES-000012-00`, and makes changes with `POST /api/action`.
   Every change returns the updated part.

[API.md](API.md) documents every endpoint and action with examples, the permission rules,
error responses and step-by-step recipes; give it to the agent to read. Tokens can be given
an expiry and revoked at any time from the same screen; **Last used** shows whether the agent
is active. Disabling the user stops all of its tokens. A token cannot change passwords or
create other tokens.

Use HTTPS (via the NAS reverse proxy) if the agent reaches the app over an untrusted network:
the token is sent with every request.

## Where the data lives

Everything the app stores is in one folder — `./data` next to `compose.yaml` unless you set
`DATA_PATH`:

| Path                  | Contents                                                     |
| --------------------- | ------------------------------------------------------------ |
| `parts.sqlite3`       | The database: parts, stock, BOMs, users, settings, tokens    |
| `parts.sqlite3-wal`, `parts.sqlite3-shm` | SQLite write-ahead log; may hold recent changes not yet written to `parts.sqlite3` |
| `attachments/`        | Uploaded files (stored under random names; the database maps them to the original filename) |
| `branding/`           | The company logo                                             |

**Treat the folder as one unit.** The database refers to files in `attachments/` and
`branding/`, and the `-wal` file can contain data that is not in `parts.sqlite3` yet. Copy,
move and back up the whole folder, with the container stopped.

Keep the folder on a disk inside the NAS that runs the container (for example under
`/volume1/...`). Do not point it at a network share mounted from another machine: SQLite's
write-ahead log does not work reliably over SMB or NFS.

## Moving the data to another folder

This moves the database, attachments and logo to another folder on the NAS, e.g.
`/volume1/data/parts-manager`. It takes a few minutes, and the app is unavailable while the
container is stopped. Nothing changes inside the database.

Run the commands over SSH on the NAS, from the project folder (the one with `compose.yaml`).
Replace `/volume1/data/parts-manager` with your folder and `1030:100` with your `PUID:PGID`.

1. **Stop the app** so nothing writes during the copy:

   ```bash
   docker compose down
   ```

2. **Copy the whole data folder**, keeping permissions and including the hidden `-wal`/`-shm`
   files:

   ```bash
   sudo mkdir -p /volume1/data/parts-manager
   ```

   ```bash
   sudo cp -a data/. /volume1/data/parts-manager/
   ```

   ```bash
   sudo chown -R 1030:100 /volume1/data/parts-manager
   ```

3. **Point the app at the new folder.** Add this line to `.env`:

   ```dotenv
   DATA_PATH=/volume1/data/parts-manager
   ```

4. **Check Compose picked it up** — the `source` shown should be the new folder:

   ```bash
   docker compose config | grep -A3 'target: /data'
   ```

5. **Start the app:**

   ```bash
   docker compose up -d
   ```

6. **Check it.** Sign in and confirm the part count, open a part with an attachment and
   download it, and check the logo shows. `docker compose logs` should show no errors.

7. **Keep the old folder until you are sure**, renamed so it cannot be used by mistake:

   ```bash
   mv data data.old
   ```

   Delete `data.old` once you are happy (and have a backup of the new folder).

**To undo** before any new changes were made: `docker compose down`, remove the `DATA_PATH`
line from `.env`, `mv data.old data`, `docker compose up -d`. Changes made after the move are
only in the new folder.

If you use Container Manager's UI rather than SSH, stop the project, copy the folder with
File Station (enable *Show hidden files* so the `-wal`/`-shm` files are included), add
`DATA_PATH` to `.env`, then build/start the project again.

## Backup, restore and upgrades

**Snapshot from the web page:** administrators can open **Company settings** and click
**Download snapshot**. This downloads `parts-manager-snapshot-<date>-<time>.zip` (UTC) holding a `data` folder
with the database, attachments and logo as they are at that moment. It is safe to take while
the app is in use: the database is copied with SQLite's backup function, so the copy is
consistent and includes recent changes still in the `-wal` file. Each download is noted in
the container log (`docker compose logs`). The zip contains password hashes and API token
records, so store it privately.

The same snapshot can be written from the command line, for example from a scheduled task
on the NAS:

```bash
docker compose exec parts-manager python3 app.py snapshot /data/snapshot.zip
```

`/data` is the data folder inside the container, so the file appears in your data folder.
Move it somewhere else afterwards. Scripts can also download it with an administrator's API
token: `GET /snapshot.zip`.

**Backup by copying the folder:** stop the container (`docker compose down`), copy the whole data folder (see
[Where the data lives](#where-the-data-lives)), start it again. Also keep a copy of `.env`.
Hyper Backup or a snapshot of the stopped folder works too. The CSV export is not a backup.

**Restore:** stop the container, replace the data folder with the backup (for a snapshot,
the `data` folder from the zip), keeping the `PUID:PGID` owner, and start it. Remove any
leftover `parts.sqlite3-wal` and `parts.sqlite3-shm` files from the old folder so they are
not applied to the restored database. The app starts only on a database whose schema version
it supports (see `schema.py`), so restore a snapshot with the release it was taken from, or one
that upgrades from its version; otherwise it stops with a message naming both versions.

**Upgrade:** back up first, then update the application files (e.g. `git pull`), keeping
`data` and `.env`, and rebuild:

```bash
docker compose up -d --build
```

The database is upgraded automatically on startup. Each release upgrades only from the
previous schema version, so upgrade one release at a time; an older database is refused with a
message saying so. After an upgrade, do not run older application code against the database;
restore the backup to roll back. See [CHANGELOG.md](CHANGELOG.md) for what changed.

## Development

The app needs Python 3.10+ and, for CEM exports only, the `starlark-pyo3` package
(`pip install starlark-pyo3`; the Docker image installs it). Everything else works without it.

**Run locally** against a data folder (a copy of the NAS data, or an empty folder for a fresh
database):

```bash
DATA_DIR=data PORT=8090 APP_PASSWORD='choose-a-password' python3 app.py
```

Then open `http://localhost:8090`. `APP_PASSWORD` is only needed when creating a new database.

**Run the tests:**

```bash
python3 -m unittest discover -p 'test_*.py'
```

**Formatting:** Python is formatted and linted with [Ruff](https://docs.astral.sh/ruff/)
(`ruff format .` and `ruff check .`, settings in `pyproject.toml`); the frontend with
[Prettier](https://prettier.io/) (settings in `.prettierrc.json`). Neither is needed to run
the app.

### Project layout

| File              | Purpose                                                                 |
| ----------------- | ----------------------------------------------------------------------- |
| `app.py`          | Entry point: configuration, database setup, HTTP routes                 |
| `schema.py`       | The database schema, and upgrades from earlier versions (`UPGRADES`)    |
| `parts.py`        | Part, stock, supplier and BOM-line actions; dispatches all `/api/action` requests |
| `accounts.py`     | Users, roles, password policy and hashing, prefixes and number allocation |
| `sessions.py`     | Browser sign-in sessions (cookie tokens, stored hashed)                 |
| `lifecycle.py`    | Draft/Active/Obsolete transitions and part-owned BOMs                   |
| `structure.py`    | Where-used and BOM expansion, company settings and logo checks          |
| `csv_imports.py`  | Parts and BOM CSV import with preview                                   |
| `cad.py`          | CAD mappings, KiCad and personal API tokens, and the KiCad HTTP library API |
| `catalogue.py`    | Search and full part details for the agent API (`/api/me`, `/api/parts`) |
| `permissions.py`  | Who may do what to a part; used to enforce the rules and to report them |
| `history.py`      | Change log                                                              |
| `undo.py`         | Undo one change-log entry on a draft by applying the opposite action    |
| `cems.py`         | CEMs, their export script versions and the assemblies they build        |
| `exports.py`      | CEM exports: gathering and checking the data, running the script, building the zip |
| `sandbox.py`      | Runs one export script in its own process, with time and memory limits  |
| `cem_scripts/`    | Example export scripts (JLCPCB), uploaded through the web app            |
| `EXPORTS.md`      | CEM exports and the export script reference                             |
| `static/`         | Browser UI (`index.html`, `app.js`, `style.css`, login page)            |
| `test_*.py`       | Tests (`unittest`), each using a temporary database                     |
| `API.md`          | HTTP API reference for scripts and AI agents                            |

All browser changes go through `POST /api/action` with an `action` field (see `ACTIONS` in
`parts.py`). Permissions are defined once in `permissions.py`, enforced in `parts.py`
(`check_permission`) and sent with every part as `allowed`; the browser only hides controls that
the server would refuse. The schema version is stored in SQLite's `PRAGMA user_version`. `schema.py` creates a new
database whole, and upgrades one from the previous version only (`UPGRADES`). When changing
the schema, change `SCHEMA` and add the upgrade from the current version; once every database
is upgraded, the older upgrade can be removed.
