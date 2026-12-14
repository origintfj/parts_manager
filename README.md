# Parts Manager

A small self-hosted web app for managing electronic parts: controlled part numbers with
revisions, stock by location, suppliers, datasheets, nested BOMs, a KiCad symbol library and
assembly exports for contract manufacturers. It is a single Python process using the
standard library and SQLite, packaged to run with Docker Compose on a NAS (written for
Synology, works on any Docker host).

![The parts catalogue](docs/images/catalogue.png)

## Features

- **Controlled part numbers** per prefix (`RES-000012-00`), with revisions and a
  Draft → Active → Obsolete lifecycle that locks released parts.
- **Part pages** with specification, stock by location, supplier entries, datasheets and
  other files, CAD mappings, where-used and a full change history with undo.
- **Nested BOMs** that reference exact part revisions, with build quantities, shortages and
  flattened component totals.
- **KiCad integration**: the catalogue acts as a KiCad HTTP symbol library, so released parts
  can be placed straight into schematics.
- **CEM exports**: BOM and placement files in a contract manufacturer's format (JLCPCB
  included), produced by a sandboxed script and checked against the position file.
- **Users and roles**, from read-only to super administrator, including a Drafter role for
  people or AI agents that propose parts for review.
- **JSON API** for scripts and AI agents, with personal API tokens.
- **CSV import** of parts and BOMs with a preview, a CSV export of the catalogue, and
  one-click backup snapshots.

![A part page](docs/images/part-page.png)

## Quick start

You need Docker with the Compose plugin (on Synology DSM 7.2+: **Container Manager**).

```bash
cp .env.example .env
```

Set `PUID`/`PGID` and the initial `APP_PASSWORD` in `.env`, then:

```bash
docker compose up -d --build
```

Open `http://<nas-address>:8085` and sign in as `admin`. The
[installation guide](docs/installation.md) covers each step and the first-time setup.

## Documentation

| Guide | What it covers |
| ----- | -------------- |
| [Installation and setup](docs/installation.md) | Installing on a NAS, prefixes, users and roles, configuration |
| [User guide](docs/user-guide.md) | Parts and lifecycle, stock, suppliers and files, history and undo, BOMs, CSV import, KiCad |
| [CEM exports](docs/exports.md) | Setting up contract manufacturers, the export checks, writing export scripts |
| [Data, backups and upgrades](docs/data-and-backups.md) | Where the data lives, snapshots, restoring, upgrading, moving the data |
| [Scripts and AI agents](docs/agents.md) | Giving an agent its own account and API token |
| [HTTP API reference](docs/api.md) | Every endpoint and action, with examples |
| [Development](docs/development.md) | Running locally, tests, formatting and the code layout |
| [Changelog](CHANGELOG.md) | What changed in each version |
