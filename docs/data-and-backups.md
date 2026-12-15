# Data, backups and upgrades

- [Where the data lives](#where-the-data-lives)
- [Backups](#backups)
- [Restoring](#restoring)
- [Upgrading](#upgrading)
- [Moving the data to another folder](#moving-the-data-to-another-folder)

## Where the data lives

Everything the app stores is in one folder — `./data` next to `compose.yaml` unless you set
`DATA_PATH`:

| Path                                     | Contents                                                     |
| ---------------------------------------- | ------------------------------------------------------------ |
| `parts.sqlite3`                          | The database: parts, stock, BOMs, users, settings, tokens    |
| `parts.sqlite3-wal`, `parts.sqlite3-shm` | SQLite write-ahead log; may hold recent changes not yet written to `parts.sqlite3` |
| `attachments/`                           | Uploaded files (stored under random names; the database maps them to the original filename) |
| `images/`                                | Preview images of parts (also under random names)            |
| `branding/`                              | The company logo                                             |

**Treat the folder as one unit.** The database refers to files in `attachments/`, `images/`
and `branding/`, and the `-wal` file can contain data that is not in `parts.sqlite3` yet. Copy,
move and back up the whole folder, with the container stopped (or use a snapshot, below).

Keep the folder on a disk inside the NAS that runs the container (for example under
`/volume1/...`). Do not point it at a network share mounted from another machine: SQLite's
write-ahead log does not work reliably over SMB or NFS.

## Backups

**Snapshot from the web page:** administrators can open **Company settings** and click
**Download snapshot**. This downloads `parts-manager-snapshot-<date>-<time>.zip` (UTC) holding
a `data` folder with the database, attachments, images and logo as they are at that moment. It is safe
to take while the app is in use: the database is copied with SQLite's backup function, so the
copy is consistent and includes recent changes still in the `-wal` file. Each download is
noted in the container log (`docker compose logs`). The zip contains password hashes and API
token records, so store it privately.

The same snapshot can be written from the command line, for example from a scheduled task
on the NAS:

```bash
docker compose exec parts-manager python3 app.py snapshot /data/snapshot.zip
```

`/data` is the data folder inside the container, so the file appears in your data folder.
Move it somewhere else afterwards. Scripts can also download it with an administrator's API
token: `GET /snapshot.zip`.

**Copying the folder:** stop the container (`docker compose down`), copy the whole data
folder, start it again. Also keep a copy of `.env`. Hyper Backup or a snapshot of the stopped
folder works too.

The CSV export (**Export catalogue**) is not a backup: it has no users, history, BOMs or files.

## Restoring

Stop the container, replace the data folder with the backup (for a snapshot, the `data`
folder from the zip), keeping the `PUID:PGID` owner, and start it. Remove any leftover
`parts.sqlite3-wal` and `parts.sqlite3-shm` files from the old folder so they are not applied
to the restored database.

The app starts only on a database whose schema version it supports (see `schema.py`), so
restore a backup with the release it was taken from, or one that upgrades from its version;
otherwise it stops with a message naming both versions.

## Upgrading

Back up first, then update the application files (e.g. `git pull`), keeping `data` and
`.env`, and rebuild:

```bash
docker compose up -d --build
```

The database is upgraded automatically on startup. Each release upgrades only from the
previous schema version, so upgrade one release at a time; an older database is refused with a
message saying so. After an upgrade, do not run older application code against the database;
restore the backup to roll back. See the [changelog](../CHANGELOG.md) for what changed.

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
