# Development

The app needs Python 3.10+ and, for CEM exports only, the `starlark-pyo3` package
(`pip install starlark-pyo3`; the Docker image installs it). Everything else uses the
standard library.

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

The CEM export tests need `starlark-pyo3`.

**Formatting:** Python is formatted and linted with [Ruff](https://docs.astral.sh/ruff/)
(`ruff format .` and `ruff check .`, settings in `pyproject.toml`); the frontend with
[Prettier](https://prettier.io/) (settings in `.prettierrc.json`). Neither is needed to run
the app.

## Project layout

| File              | Purpose                                                                 |
| ----------------- | ----------------------------------------------------------------------- |
| `app.py`          | Entry point: configuration, database setup, HTTP routes, backup snapshots |
| `schema.py`       | The database schema, and upgrades from earlier versions (`UPGRADES`)    |
| `parts.py`        | Part, stock, supplier and BOM-line actions; dispatches all `/api/action` requests |
| `accounts.py`     | Users, roles, password policy and hashing, prefixes, categories and number allocation |
| `sessions.py`     | Browser sign-in sessions (cookie tokens, stored hashed)                 |
| `lifecycle.py`    | Draft/Active/Obsolete transitions and part-owned BOMs                   |
| `structure.py`    | Where-used and BOM expansion, company settings and logo checks          |
| `csv_imports.py`  | Parts and BOM CSV import with preview                                   |
| `cad.py`          | CAD mappings, KiCad and personal API tokens, and the KiCad HTTP library API |
| `catalogue.py`    | Search and full part details for the agent API (`/api/me`, `/api/parts`) |
| `permissions.py`  | Who may do what to a part; used to enforce the rules and to report them |
| `images.py`       | Preview images on parts: type checks, main image, copies for new revisions |
| `history.py`      | Change log                                                              |
| `undo.py`         | Undo one change-log entry on a draft by applying the opposite action    |
| `cems.py`         | CEMs, their export script versions and the assemblies they build        |
| `exports.py`      | CEM exports: gathering and checking the data, running the script, building the zip |
| `sandbox.py`      | Runs one export script in its own process, with time and memory limits  |
| `cem_scripts/`    | Example export scripts (JLCPCB), uploaded through the web app            |
| `scripts/`        | Scripts run against the API from another computer (`categories.py`)      |
| `static/`         | Browser UI (`index.html`, `app.js`, `style.css`, login page)            |
| `test_*.py`       | Tests (`unittest`), each using a temporary database                     |
| `docs/`           | Documentation, and its screenshots in `docs/images/`                    |

## How it fits together

All browser changes go through `POST /api/action` with an `action` field (see `ACTIONS` in
`parts.py`). Permissions are defined once in `permissions.py`, enforced in `parts.py`
(`check_permission`) and sent with every part as `allowed`; the browser only hides controls
that the server would refuse.

The browser UI is a single page (`static/app.js`). Part and BOM pages are built in layers,
each adding sections (see the comment at the top of `app.js`), and have their own address
(`#part/<part number>`, `#bom/<id>`) so the browser's history works.

Colours are CSS variables at the top of `style.css`, with a dark palette that applies when
the user chooses Dark, or Match system on a device in dark mode. `theme.js` loads before the
page draws and applies the browser's last choice, so pages do not flash light first.

The schema version is stored in SQLite's `PRAGMA user_version`. `schema.py` creates a new
database whole, and upgrades one from the previous version only (`UPGRADES`). When changing
the schema, change `SCHEMA` and add the upgrade from the current version; once every database
is upgraded, the older upgrade can be removed.
