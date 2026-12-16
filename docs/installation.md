# Installation and setup

- [Installation](#installation)
- [First-time setup](#first-time-setup)
- [Users and roles](#users-and-roles)
- [Configuration reference](#configuration-reference)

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

If you access the app only through HTTPS (e.g. via the DSM reverse proxy), set
`SESSION_COOKIE_SECURE=true` in `.env` and recreate the container. Leave it `false` for plain
`http://` access on your home network.

## First-time setup

Sign in as the administrator and work through the sidebar:

1. **Part prefixes** — create at least one prefix before anyone can add parts. A prefix is
   exactly three capital letters with a description, e.g. `RES` Resistors, `CAP` Capacitors,
   `PCB` Circuit boards. Part numbers are allocated per prefix as `RES-000000-00`,
   `RES-000001-00`, … (prefix, six-digit number, two-digit revision). Numbers are never
   reused. A prefix in use cannot be renamed or deleted, only deactivated. Tick *Exclude new
   parts from the BOM by default* for prefixes such as mounting holes or fiducials.
   Open a prefix to add its **categories**, the list its parts choose from (e.g. *Ceramic
   (MLCC)* and *Electrolytic* for `CAP`). Like prefixes, a category in use cannot be renamed
   or deleted, only deactivated. `scripts/categories.py` can add a suggested set and assign
   existing parts to them; see [Scripts and AI agents](agents.md).
2. **Users** — add accounts for the people (and agents) who will use the app, each with a
   role; see [Users and roles](#users-and-roles).
3. **Company settings** — optional company name and logo (PNG, JPEG, GIF or WebP, max 2 MB)
   shown in the sidebar. This is also where administrators download a
   [backup snapshot](data-and-backups.md#backups).
4. **CEMs** — optional: the contract manufacturers that assemble your boards; see
   [CEM exports](exports.md).
5. **My account** — choose a light or dark colour theme, change your own password and create
   personal API tokens.

## Users and roles

| Role                | Can do                                                                  |
| ------------------- | ----------------------------------------------------------------------- |
| Super administrator | Everything an Administrator can, plus change parts in **any** lifecycle state (see below) |
| Administrator       | Everything else, including users, prefixes, CEMs, company settings and backup snapshots |
| Editor              | Create and edit any part, stock, suppliers, BOMs, CAD data and CSV imports; release and obsolete parts; delete drafts and files |
| Drafter             | Create parts (always Draft), CSV import, and fill in drafts it may work on (see below). New revision and duplicate of any part. Cannot adjust stock, release or obsolete anything. |
| Read only           | View everything; change own password; manage own KiCad tokens           |

Only Administrators can restore deleted files.

### Super administrators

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

### Drafters

Every role sees all parts, including drafts. Each part records who created it (shown as
*Created by* on the part page). A Drafter may work on a draft it created, or on a draft
an Editor or Administrator has opened to drafters by ticking **Allow drafters to edit this
part while it is in Draft** on the part form. That lets a person start a part and have an
agent fill it in, while every other draft stays protected. What a Drafter may do:

| Drafter can…                                      | Its own drafts | Drafts opened to drafters | Other drafts | Released or obsolete parts |
| ------------------------------------------------- | -------------- | ------------------------- | ------------ | -------------------------- |
| Edit specification, BOM, CAD mappings             | Yes            | Yes                       | No           | No (locked for everyone)   |
| Add, edit or remove suppliers                     | Yes            | Yes                       | No           | No                         |
| Add or delete files                               | Yes            | Yes                       | No           | No (locked for everyone)   |
| Delete the part                                   | Yes            | No                        | No           | No (never, for anyone)     |
| New revision, duplicate                           | Yes            | Yes                       | Yes          | Yes                        |
| Adjust stock, release, obsolete, open to drafters | No             | No                        | No           | No                         |

New revisions and duplicates belong to whoever created them and start closed to other
drafters. Parts created before the Drafter role existed have no recorded creator. An
Editor or Administrator releases a Drafter's parts when they are ready.

## Configuration reference

All settings go in `.env` next to `compose.yaml`. After changing them, run
`docker compose up -d` to recreate the container.

| Variable                | Default        | Meaning                                                                        |
| ----------------------- | -------------- | ------------------------------------------------------------------------------ |
| `DATA_PATH`             | `./data`       | Folder on the NAS holding the database, attachments and logo. Relative paths are relative to `compose.yaml`. |
| `PUID` / `PGID`         | `1030` / `100` | User and group the container runs as; must be able to write `DATA_PATH`.       |
| `APP_USER`              | `admin`        | Username of the first administrator (new databases only).                      |
| `APP_PASSWORD`          | *(empty)*      | Password of the first administrator (new databases only).                      |
| `PASSWORD_MIN_LENGTH`   | `12`           | Minimum length for new or changed passwords (0–1024).                          |
| `ALLOW_EMPTY_PASSWORDS` | `false`        | Allow accounts with a blank password. Non-blank passwords still need the minimum length. |
| `SESSION_COOKIE_SECURE` | `false`        | Set `true` when the app is only reached over HTTPS.                            |

Password policy changes apply only to passwords set afterwards; existing passwords keep
working.

When running `app.py` directly (without Docker), two more variables apply: `DATA_DIR`
(data folder, default `./data`) and `PORT` (default `8080`). In the container these are fixed
to `/data` and `8080`; use `DATA_PATH` and the Compose port mapping instead.
