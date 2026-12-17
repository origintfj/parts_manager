# Changelog

## Unreleased

- **Categories belong to prefixes** (schema 17). Administrators keep each prefix's list of
  categories under **Part prefixes**; a part's category is chosen from its prefix's list (or
  None) instead of typed. Like prefixes, a category in use cannot be renamed or deleted, only
  deactivated. The upgrade adds the categories parts already have. The catalogue filter lists
  categories as prefix · category. New actions `category` and `remove_category`, and
  `categories` on each prefix in `GET /api/prefixes`. `scripts/categories.py` adds a suggested
  set of categories and assigns existing parts to them (see docs/agents.md).
- **Fixed: Download snapshot failed** once the data folder was over 16 MB, the size of the
  container's `/tmp`; the browser reported the download as unavailable. Snapshots are now
  built in the data folder.
- **3D model and fabrication file types** (schema 16). Attachments can be marked *3D model*
  (STEP, IGES) or *Fabrication file* (STL, 3MF, DXF: what is sent to the maker). *Assembly
  drawing* is now *Drawing*, for mechanical drawings too. Attachment types are now checked by
  the app instead of the schema, so later types need no database upgrade. Uploads can be up
  to 50 MB (was 20 MB).
- WebP attachments open in the browser like PDFs, PNGs and JPEGs.
- **Change history shows a diff.** Removed text is struck through in red and added text is
  green; long text such as notes marks only the changed words. Yes/no settings show as Yes or
  No, and file types by name.
- **Notes stay editable after release.** On a released part, Editors and Administrators can
  open **Edit part** to change the notes; every other field is greyed out and labelled
  *locked*. New action `notes` and `notes` in `allowed`.
- **Fab files from the bare board.** A CEM export now also finds the position file and the
  Gerbers on the parts on the assembly's BOM, normally the bare board (`PCB-…`), so they can
  live on the board instead of on every assembly built from it. There must still be exactly
  one position file between the assembly and its BOM parts. Scripts receive those files in
  `data["attachments"]`, each with a new `part` field, and may copy them. The JLCPCB script
  takes the single Gerbers file from wherever it is, says which in the report, and stops if
  there are two. Upload the new `cem_scripts/jlcpcb.star` as the JLCPCB script.
- **Preview images** (schema 15). Parts can have PNG, JPEG or WebP images, such as 3D renders
  of a board, shown beside the notes with a full-size viewer. One is the main image (**Make
  main**). Images stay editable after release, are copied to new revisions, and are included
  in snapshots. New upload route `POST /api/image`, actions `image_main` and `image_delete`,
  and `images` on part details.
- **PDFs open in the browser.** Clicking a PDF, PNG or JPEG file opens it in a new tab; a
  separate **↓** button downloads it. Only files whose content really is one of those types
  are shown in the browser (`GET /attachment/{id}/view`); everything else is still downloaded.
- **Dark mode** (schema 14). Under **My account → Appearance**, each user chooses *Match
  system* (the default), *Light* or *Dark*; the choice is saved with the account. New action
  `theme`. All colours are now CSS variables. The file type selector on part pages no longer
  stretches across the row.
- **Documentation reorganised** into `docs/` (installation, user guide, data and backups,
  agents, development), with screenshots; `API.md` and `EXPORTS.md` moved to `docs/api.md` and
  `docs/exports.md`. The README is now a short overview.
- Part page: CAD mappings use the full width below the two columns, and the duplicate note
  about editing released CAD mappings is gone. BOM pages wrap long reference designator lists
  instead of pushing the Remove buttons off the page.
- **Parts and BOMs open as pages** in the main window instead of a pop-up. The part page shows
  the summary on top, lifecycle, BOM and CAD mappings beside stock, suppliers and files, and
  folds away where-used, stock history and change history. Forms for adjusting stock, adding
  suppliers and attaching files open from a **+** button. Each page has its own address
  (`#part/<part number>`, `#bom/<id>`), so the browser's Back button, and the **←** link at the
  top, return to where you came from: for example from a BOM line's part back to the BOM.
  Part numbers are real links everywhere (including BOM lines and component totals), so a part
  or BOM can be opened in a new tab with middle-click, Ctrl/Cmd-click or the context menu.
- **Backup snapshot.** Administrators can download a zip of the whole data folder (database,
  attachments and logo) from **Company settings**, while the app is running. Unzip it and use
  its `data` folder in place of the live one to restore. Also available as
  `python3 app.py snapshot <file>` and `GET /snapshot.zip`.
- **CEMs and assembly exports** (schema 13, see docs/exports.md). Administrators add contract
  manufacturers (CEMs) under **CEMs**, each with an export script in Starlark (a small
  Python-like language with no file or network access), kept as numbered versions and tested
  on an assembly before saving. Assemblies list the CEMs that can build them; **Export…**
  checks the BOM against the position file, previews the files and downloads a zip, recorded
  in the change history with the script version and file checksums. Includes a JLCPCB script
  (BOM and CPL in JLCPCB's format, plus the Gerbers). New `POST /api/export`, `GET /api/cem`
  and actions `cem`, `cem_script`, `cem_link`, `cem_unlink`, `attachment_kind`.
  The Docker image now installs `starlark-pyo3`.
- **Supplier entries can be edited** (web: **Edit**; API: `offer` with `id`), logged and
  undoable as `supplier_changed`. An entry can be linked to a CEM, with rotation and X/Y
  placement corrections for that CEM, notes, and a preferred flag.
- **New revisions copy supplier entries**, with their CEM corrections (they used to start with
  none).
- **No database upgrades.** A new database is created whole from `schema.py` (version 13);
  the upgrades for schemas 2–12, legacy BOMs (BOMs not owned by a part) and parts without a
  prefix are removed. Upgrade an older database to 13 with commit 64a64db first. The `bom` action,
  `legacy_id` on `assembly_bom`, `legacy` in `GET /api/where-used`, and the `unassigned` KiCad
  category are gone.
- **File types**: each attachment can be marked Datasheet, Schematic, Gerbers, Position file or
  Assembly drawing (on upload, or afterwards while the part is a draft).
- **Drafter rules revised.** A Drafter works on its own drafts and on drafts an Editor or
  Administrator opens to drafters (new *Allow drafters to edit this part while it is in Draft*
  checkbox, `agent_edit`). It can create new revisions and duplicates of any part. It can no
  longer adjust stock, and changes suppliers only on drafts it works on.
- **Change history** for every part: who changed what and when, with old → new values, for the
  specification, lifecycle, BOM lines, CAD mappings, suppliers and files. Shown in the part
  details and available from `GET /api/history`; a deleted draft's history is kept.
- **Delete files** from a part (Editors, Administrators, and Drafters on drafts they work on).
  Deleted files stay on disk; Administrators can restore them.
- **Delete drafts** that were never released (Editors and Administrators: any; Drafters: their
  own), unless used in a BOM or with stock history. The part number is never reused: the next
  revision skips it.
- **Files are locked on release**, for every role, like the specification: attachments can be
  added, deleted and restored only on drafts. A new revision now starts with copies of the
  current files. (Drafters could previously add files to released parts.)
- **Undo** a single change to a draft from its change history (web: **Undo** button; API: the
  `undo` action). It needs the same permission as making the change, is refused if a later
  change touched the same thing, and is itself logged (undo an undo to redo).
- Log entries now record what undo needs (row ids and the full values of removed suppliers,
  CAD mappings and BOM lines cleared by a CSV import).
- The lifecycle label in the parts catalogue is coloured: Active green, Draft yellow, Obsolete
  grey.
- **Exclude from BOM** checkbox on parts, sent to KiCad as its *Exclude from bill of materials*
  attribute. Each prefix sets the default for its new parts, and BOM CSV imports skip these
  parts with a warning. Schema 11: existing parts and prefixes start included.
- **Released CAD mappings: display settings stay editable.** On a released part, Editors and
  Administrators can change a mapping's value, datasheet, *Exclude from simulation*, preferred
  and enabled settings (web: **Edit** on the mapping; API: `cad_save` with the mapping `id`).
  Its name, symbol, footprint and reference stay locked, and mappings can't be added or
  removed, until a new revision. Changes are logged in the change history but can't be undone
  from it once the part is released. New `allowed.cad_details` and
  `permissions.change_released_cad_details`. A released part's details say so at the top, with
  an *Edit CAD mapping settings* button that jumps to the mappings; there each mapping has an
  **Edit settings** button, and the locked fields are greyed out and labelled *locked*.
- **Super administrator** role (schema 12): everything an Administrator can do, plus any
  change to Active and Obsolete parts and any lifecycle move, including back to Draft, all
  logged in the change history. It can use API tokens like any account. Only super
  administrators grant the role; make the first with `python3 app.py make-superadmin <user>`.
- The KiCad feed now marks the reference designator as visible. It was sent hidden, so
  resetting field visibilities in KiCad's *Update Symbols from Library* hid every reference.
- Fixed: a part that reused a deleted draft's id showed that draft's change history.
- Every part returned by the API, and in the web app's state, includes `allowed`: what the
  current user may do with it. `can_change` now means "may edit the design now", so it is false
  for released parts for every role (it used to be true for Editors and Administrators).
- Schema version 10 (automatic on startup; adds columns and tables, changes no existing data).

- **API for scripts and AI agents** (see API.md): personal API tokens under My account
  (`Authorization: Bearer`), acting with the user's role; `GET /api/me`, `GET /api/prefixes`,
  `GET /api/parts` (search and filters) and `GET /api/parts/{part number or id}` (full details
  including stock, suppliers, attachments, BOM, CAD mappings, where used and revisions).
- Actions and uploads that change a part return the updated part; uploads accept a part number.
- Editing a part or CAD mapping keeps fields that are left out of the request.
- Schema version 9: tokens have a scope (`kicad` or `api`) and record when they were last used.
  Existing tokens stay KiCad tokens.
- New **Drafter** role: can create parts (always Draft) and change only parts they created
  (specification, BOM, CAD mappings, stock, suppliers, attachments, new revision, duplicate,
  CSV import). Drafters cannot release or obsolete parts. Like every role, they see all parts.
- Parts now record who created them (`parts.created_by`, shown as *Created by*). Existing parts
  have no creator. The CSV export gains a `created_by` column.
- Schema version 8 (automatic migration on startup; the `users` table is rebuilt to allow the
  new role, keeping all IDs and data).
- Code tidied and reorganised; behaviour is unchanged apart from the fixes below.
  Part, stock, supplier and BOM-line actions moved from `app.py` to `parts.py`.
- The data folder location can be set with `DATA_PATH` in `.env` (default `./data`).
- Replacing or removing the company logo now deletes the old logo file.
- A missing attachment or logo file now returns "Not found" instead of dropping the
  connection, and unexpected errors on page loads return a 500 error and are logged.
- Database connections are closed after each request.
- Removed the unused HTTP Basic authentication helper.

## 6.2 — Duplicate parts

**Duplicate part** creates a new part number at revision 00 (Draft) from any part.
It pre-fills the specification and copies the BOM and CAD mappings at save time.
Stock, history, supplier entries, lifecycle history and attachments start empty.
No database migration.

## 6.1

- CAD mappings gained **Exclude from simulation** (new mappings default to unchecked;
  existing mappings kept their previous excluded behaviour).
- KiCad token lifetime accepts 0 days for no expiry.

## 6.0 — KiCad integration

Added CAD mappings per part revision and read-only API tokens implementing KiCad's HTTP
library protocol (`cad_mappings` and `api_tokens` tables, schema version 7).

## Earlier versions

User accounts and controlled part numbering, revision lifecycle (Draft → Active →
Obsolete), company name and logo, parts and BOM CSV import, and the unified
"everything is a part" model where any part can have a BOM. These migrations run
automatically on startup when upgrading an older database.
