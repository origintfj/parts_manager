# Parts Manager HTTP API

This guide is for scripts and AI agents that read and change the parts catalogue without
the web interface. Everything the web interface does is available here. Requests and
responses are JSON over HTTP.

## Quick start

1. An administrator creates a user for the agent (sidebar → **Users** → Add user). For an
   agent that should propose parts but not release them, choose the **Drafter** role.
2. Sign in to the web interface as that user, open **My account**, and under **API tokens**
   create a token. Copy it; it is shown only once.
3. Give the agent the base URL and the token, for example:

   ```bash
   export PARTS_URL=http://nas.home.arpa:8085
   export PARTS_TOKEN=paste-the-token-here
   ```

4. Check it works:

   ```bash
   curl -s -H "Authorization: Bearer $PARTS_TOKEN" "$PARTS_URL/api/me"
   ```

   ```json
   {"id": 4, "username": "parts-agent", "role": "drafter",
    "permissions": {"create_parts": true, "change_parts": "own", "change_lifecycle": false, "admin": false},
    "authenticated_with": "api_token"}
   ```

Every request needs the header `Authorization: Bearer <token>`. Requests that send JSON
also need `Content-Type: application/json`. No cookies or other headers are needed.

## Concepts

- **Part number (IPN)** — allocated by the server as `PRE-NNNNNN-RR`: a three-letter
  prefix, a six-digit number and a two-digit revision, e.g. `RES-000012-00`. You choose the
  prefix; you cannot choose the number. Numbers are never reused. Only drafts can be
  deleted (`delete_part`), and a deleted draft's number stays reserved, leaving a gap.
- **Part id** — the numeric database id. Actions take ids (`id`, `part_id`); look one up from
  a part number with `GET /api/parts/{part number}`.
- **Revision** — each revision of a part number is a separate part with its own id,
  specification, BOM and CAD mappings.
- **Lifecycle** — `draft` → `active` (released) → `obsolete`, or `draft` → `obsolete`.
  Only drafts can be edited: specification, BOM, CAD mappings and attachments are locked on
  release. To change a released part, create a new revision. One exception: on a released
  part, Editors and Administrators may still change a CAD mapping's value, datasheet,
  simulation, preferred and enabled settings (not its name, symbol, footprint or reference). Stock and suppliers can be
  changed in any state. Each revision has its own lifecycle: releasing a new revision leaves
  older ones active (usable in BOMs, stock and KiCad) until each is made obsolete.
- **BOM** — any draft part can have one BOM. Each line points to an exact part revision with a
  quantity and reference designators. Nested BOMs are allowed; cycles are rejected. A part
  with a BOM can only be released when every part in its BOM is active.

## Roles and what the token may do

A token acts as its user, with that user's current role. Disabling the user or revoking
the token stops it immediately.

| Role          | Read | Create parts | Change drafts | Stock | Release / obsolete | Users, prefixes, settings |
| ------------- | ---- | ------------ | ------------- | ----- | ------------------ | ------------------------- |
| Super administrator | all | yes        | all, and released and obsolete parts | yes | yes, in any direction | yes |
| Administrator | all  | yes          | all           | yes   | yes                | yes                       |
| Editor        | all  | yes          | all           | yes   | yes                | no                        |
| Drafter       | all  | yes (draft)  | own, and drafts opened to drafters | no | no      | no                        |
| Read only     | all  | no           | none          | no    | no                 | no                        |

Every user can see every part, including drafts. A Drafter **works on** a draft it created,
or a draft an Editor or Administrator has opened to drafters (`agent_edit: 1`). On those it
may edit the specification, BOM and CAD mappings, add and remove suppliers, add and delete
files; it may delete only drafts it created. Released and obsolete parts it may only read.
It may create a new revision or a duplicate of any part; the new part is its own draft. It never adjusts stock, releases, obsoletes or opens
drafts to drafters. Only Administrators restore deleted files.

A Super administrator (`permissions.change_released_parts: true` in `/api/me`) may make every
change on Active and Obsolete parts that others may make only on drafts, including `undo`
and `delete_part`, and may set `lifecycle` to any other state, including `draft`. Its
changes are logged in the change history as usual.

Every part in a response tells you what *you* may do with it:

- `can_change` — you may edit its design (specification, BOM, CAD mappings) now. False for
  released parts, for everyone except super administrators.
- `allowed` — the full answer: `{"edit", "cad_details", "suppliers", "stock", "attach",
  "delete_attachments", "restore_attachments", "images", "notes", "lifecycle", "share",
  "delete", "revise"}`,
  each `true` or `false`. `share` is changing `agent_edit`; `revise` is creating a new
  revision or duplicate; `cad_details` is changing the value, datasheet, simulation,
  preferred and enabled settings of existing CAD mappings (also after release, for staff);
  `notes` is changing only the notes (also after release, for staff).

Check `allowed` before acting rather than relying on errors. `GET /api/me` describes your
role's permissions in general.

API tokens cannot change passwords or create or revoke tokens; do that in the web interface.

## Responses and errors

Successful requests return `200` with JSON. Actions that change a part return the whole part
as it is afterwards under `"part"` (same shape as `GET /api/parts/{part}`), so there is no
need to fetch it again.

Errors return JSON `{"error": "message"}` with:

| Status | Meaning                                                            |
| ------ | ------------------------------------------------------------------ |
| 400    | Invalid input, or not allowed in the part's state. Read `error`.   |
| 401    | Missing, invalid, expired or revoked token, or disabled user.      |
| 403    | Your role may not do this (e.g. a Drafter changing someone else's draft). |
| 404    | No such endpoint.                                                   |
| 500    | Server problem; check the server logs.                              |

A failed request changes nothing.

## Reading

### `GET /api/me`

Your user, role and permissions (example above).

### `GET /api/prefixes`

```json
[{"id": 1, "code": "RES", "description": "Resistors", "active": 1, "exclude_from_bom": 0,
  "categories": [{"id": 3, "name": "Chip resistor", "active": 1}]}]
```

Use the `id` of an active prefix as `prefix_id` when creating parts. Only administrators can
create prefixes. `exclude_from_bom` is the default for new parts with that prefix. A part's
`category` must be one of its prefix's active `categories` (by name, any case), or blank.

### `GET /api/parts`

Search the catalogue. All parameters are optional:

| Parameter   | Meaning                                                                       |
| ----------- | ----------------------------------------------------------------------------- |
| `search`    | Words that must all appear (case-insensitive) in the part number, MPN, manufacturer, description, category, package, parameters or notes |
| `prefix`    | Prefix code, e.g. `RES`                                                      |
| `lifecycle` | `all` (default), `current` (draft + active), `draft`, `active` or `obsolete` |
| `mine`      | `1` for parts created by you                                                 |
| `limit`     | 1–500, default 100                                                           |
| `offset`    | Skip this many results, default 0                                            |

```bash
curl -s -G -H "Authorization: Bearer $PARTS_TOKEN" "$PARTS_URL/api/parts" \
  --data-urlencode "search=10k 0603" --data-urlencode "lifecycle=current"
```

```json
{"total": 1, "limit": 100, "offset": 0, "parts": [
  {"id": 12, "ipn": "RES-000003-00", "prefix": "RES", "revision": 0, "lifecycle": "active",
   "description": "10k resistor", "manufacturer": "UNI-ROYAL", "mpn": "0603WAF1002T5E",
   "category": "Passives", "package": "0603", "quantity": 400, "minimum": 100,
   "created_by_name": "tom", "agent_edit": 0, "can_change": false,
   "allowed": {"edit": false, "suppliers": false, "stock": false, "attach": true,
               "delete_attachments": false, "restore_attachments": false, "lifecycle": false,
               "share": false, "delete": false, "revise": true}}]}
```

Before creating a part, search by MPN to avoid duplicates.

### `GET /api/parts/{part}`

Everything about one part revision. `{part}` is a part number (case-insensitive) or id.

```bash
curl -s -H "Authorization: Bearer $PARTS_TOKEN" "$PARTS_URL/api/parts/RES-000003-00"
```

Fields: `id`, `ipn`, `prefix`, `prefix_id`, `part_number`, `revision`, `lifecycle`,
`description`, `manufacturer`, `mpn`, `category`, `package`, `parameters`, `notes`, `minimum`,
`exclude_from_bom` (1 if KiCad should leave it out of the BOM), `quantity` (total stock),
`created_by`, `created_by_name`, `agent_edit` (1 if the draft is open to drafters), `can_change`, `allowed`, and:

- `stock` — `[{"location", "quantity"}]`
- `offers` — supplier entries `[{"id", "supplier", "sku", "price", "currency", "url", "cem_id", "cem", "preferred", "rot_offset", "x_offset", "y_offset", "notes"}]`. `cem_id`/`cem` name the CEM whose part number the entry is (or null). The offsets are placement corrections for that CEM (see [CEM exports](exports.md)).
- `attachments` — `[{"id", "name", "kind", "download_url"}]`. `kind` is `""` (other), `datasheet`, `schematic`, `gerbers`, `position`, `drawing`, `model` (3D model, such as STEP) or `fabrication` (files sent to the maker, such as STL, 3MF or DXF).
- `images` — preview images, main image first: `[{"id", "name", "main", "url"}]`
- `cems` — the CEMs that can build this assembly `[{"id", "name", "active"}]`
- `bom` — `null`, or `{"id", "lines": [{"line_id", "part_id", "ipn", "description", "lifecycle", "quantity", "refs"}]}`
- `cad_mappings` — KiCad mappings `[{"id", "label", "symbol", "footprint", "value", "datasheet", "reference", "is_default", "enabled", "exclude_from_sim"}]`
- `used_in` — BOMs that include this part `[{"part_id", "ipn", "lifecycle", "quantity", "refs"}]`
- `revisions` — all revisions of this part number `[{"id", "ipn", "revision", "lifecycle"}]`
- `recent_movements` — latest 20 stock adjustments
- `history` — latest 50 change-log entries, newest first (see `GET /api/history`), each with
  `can_undo` (whether you can undo it now, see the `undo` action) and `undone_by` (the username
  that undid it, or null). Entries that are themselves undos have `details.undo_of`.
- `deleted_attachments` — administrators only: deleted files that can be restored

### Other reads

- `GET /attachment/{id}` — download an attachment (raw bytes). Deleted files return 404
  except to administrators. `GET /attachment/{id}/view` shows a PDF, PNG, JPEG or WebP in the
  browser instead (judged by the file's content); other files are downloaded as usual.
- `GET /image/{id}` — a preview image.
- `GET /api/history?ipn={part number}&limit=100&offset=0` — the change log, newest first.
  Without `ipn` it lists changes to all parts. With `ipn` it includes a deleted draft's history.
  Each entry: `{"id", "part_id", "ipn", "event", "details", "created", "username"}`. Events:
  `created` (details may include `revision_of` or `duplicated_from`), `edited`
  (`details.changes` is `{field: [old, new]}`), `lifecycle`, `deleted`, `supplier_added`,
  `supplier_removed`, `bom_created`, `bom_assigned`, `bom_cleared`, `bom_line_added`,
  `bom_line_changed`, `bom_line_removed`, `cad_added`, `cad_changed`, `cad_removed`,
  `attachment_added`, `attachment_deleted`, `attachment_restored`, `attachment_kind`,
  `image_added`, `image_deleted`, `image_main`,
  `supplier_changed`, `cem_linked`, `cem_unlinked`, `exported` (`details`: `cem`, script
  `version`, and `files` with each `path`, `size` and `sha256`). Stock adjustments are in
  `recent_movements`, not here.
- `GET /api/where-used?id={part id}&all=1` — every assembly that uses the part, through all
  levels (`all=1` includes other revisions of the same number).
- `GET /api/structure?id={part id}&build={quantity}` — the expanded BOM tree and flattened
  totals for building that many, compared with stock.
- `GET /api/cem?id={cem id}` — a CEM with its export script versions and the current script's
  `source`. `GET /api/state` lists all CEMs under `cems`.
- `GET /export.csv` — the whole catalogue as CSV.
- `GET /snapshot.zip` — administrators only: a backup of the whole data folder (database,
  attachments and logo) as a zip containing a `data` folder. See [Data, backups and upgrades](data-and-backups.md).

## Changing: `POST /api/action`

Send a JSON object with an `action` and its fields:

```bash
curl -s -X POST -H "Authorization: Bearer $PARTS_TOKEN" -H "Content-Type: application/json" \
  "$PARTS_URL/api/action" -d '{"action": "part", "prefix_id": 1, "description": "10k resistor"}'
```

Text fields are trimmed and may be up to 10,000 characters (1,000 for CAD mappings). When
editing a part or CAD mapping, fields you leave out keep their current values.

### Parts

| Action      | Fields                                                                | Notes |
| ----------- | --------------------------------------------------------------------- | ----- |
| `part`      | **Create:** `prefix_id` (required), `description`, `manufacturer`, `mpn`, `category`, `package`, `parameters`, `notes`, `minimum` (whole number ≥ 0), `exclude_from_bom` (`1` or `0`; default: the prefix's), optional `supplier` + `sku` to add a first supplier entry | Starts in Draft at revision 00. Returns `id` and `part` (with its new `ipn`). |
| `part`      | **Edit:** `id` plus any of the fields above except `prefix_id`        | Draft only. |
| `notes`     | `id`, `notes`                                                         | Changes only the notes. Like `part` on drafts; editors and administrators can also do it after release. Logged as `edited`. |
| `part`      | `agent_edit`: `1` or `0`, on create or edit                           | Opens the draft to drafters (or closes it). Editors and administrators only. |
| `revision`  | `id` of the part to revise                                            | New draft revision of the same number with the next revision, copying specification, BOM, CAD mappings, supplier entries (with their CEM corrections) and files (not stock). Older revisions keep their own lifecycle. |
| `duplicate` | `source_id`, optional `prefix_id` and any specification field to override | New part number at revision 00, copying specification, BOM and CAD mappings. |
| `lifecycle` | `id`, `lifecycle`: `active` or `obsolete`                             | Editors and administrators only. |
| `delete_part` | `id` of a draft                                                     | Deletes the draft with its BOM, CAD mappings, suppliers and files. Refused if it is used in any BOM or has stock or stock history. Its part number is never reused. Returns `{"ok": true, "deleted": "RES-000012-01"}` (no `part`). |

### Stock and suppliers

| Action         | Fields | Notes |
| -------------- | ------ | ----- |
| `stock`        | `part_id`, `location`, `delta` (non-zero whole number, + adds, − removes), `reason` | Stock cannot go below zero at a location. Recorded with your username. |
| `offer`        | `part_id`, `supplier`, `currency` (e.g. `GBP`), optional `sku`, `price` (decimal ≥ 0, as a string), `url` (http/https), `notes`, `cem_id` (the CEM whose part number `sku` is) and, with `cem_id`: `rot_offset` (degrees, ±360), `x_offset`, `y_offset` (mm, ±100), `preferred` (`1`/`0`). Add `id` to change an existing entry (send all its fields). | Adds or changes a supplier entry. Marking one preferred clears the others for the same CEM. Allowed on released parts, like adding suppliers. |
| `remove_offer` | `id` of the supplier entry | |

### CEMs and exports

| Action        | Fields | Notes |
| ------------- | ------ | ----- |
| `cem`         | `name`, optional `notes`, `active` (`1`/`0`); `id` to edit | Administrators only. Adds or edits a CEM. |
| `cem_script`  | `cem_id`, `source` (Starlark, up to 200 KB) | Administrators only. Checks the script defines `export(data)` and saves it as the next version. |
| `cem_link`    | `part_id`, `cem_id` | Lists the CEM on an assembly. Same permission as changing suppliers. |
| `cem_unlink`  | `part_id`, `cem_id` | |

**`POST /api/export`** runs a CEM's export script for an assembly (see [CEM exports](exports.md)).
Send JSON `{"part": "PCA-000000-00", "cem_id": 1}` to get the zip (`application/zip`), which is
recorded in the part's history. Add `"preview": true` to get, without recording anything,
`{"name", "version", "report", "files": [{"path", "size", "preview"}]}` (`preview` is the start of
each text file). Administrators may add `"source"` to a preview to test an unsaved script. Any
signed-in user may export. If the export cannot run, the response is 400 with `error` and
`problems` (every problem found).

### BOMs

| Action         | Fields | Notes |
| -------------- | ------ | ----- |
| `assembly_bom` | `id` of a draft part | Creates the part's BOM (or returns the existing one). Returns the BOM `id`. |
| `line`         | `bom_id`, `part_id` (the component), `quantity` (≥ 1), optional `refs` (e.g. `R1-R4`) | Adds a line, or replaces quantity and refs if that component is already in the BOM. Obsolete components cannot be added. |
| `remove_line`  | `id` (the `line_id`) | |

### KiCad mappings

| Action       | Fields | Notes |
| ------------ | ------ | ----- |
| `cad_save`   | `part_id`, `label` (name), `symbol` (`Library:Symbol`, e.g. `Device:R`), `reference` (letters, e.g. `R`), optional `footprint` (`Library:Footprint`), `value`, `datasheet` (http/https URL), `is_default`, `enabled` (default true), `exclude_from_sim` (default false). Add `id` to edit an existing mapping. | Draft parts only, except that Editors and Administrators may edit an existing mapping on a released part as long as `label`, `symbol`, `footprint` and `reference` stay the same. Returns the mapping `id`. |
| `cad_remove` | `part_id`, `id` | Draft parts only. |

### Prefixes and categories (administrators)

| Action            | Fields | Notes |
| ----------------- | ------ | ----- |
| `prefix`          | `code` (three letters), `description`, `active`, `exclude_from_bom`; `id` to edit | A prefix in use cannot be renamed. |
| `remove_prefix`   | `id`   | Unused prefixes only. |
| `category`        | `prefix_id`, `name`, `active` (default `1`); `id` to edit | A category in use cannot be renamed or moved to another prefix, only deactivated. A deactivated category stays on its parts but cannot be chosen for others. |
| `remove_category` | `id`   | Unused categories only. |

### Your account

| Action  | Fields | Notes |
| ------- | ------ | ----- |
| `theme` | `theme`: `system`, `light` or `dark` | The web interface's colour theme for your account (every role). `GET /api/state` returns it as `me.theme`. |

## Files: `POST /api/upload`

Attach a file (up to 50 MB) by sending its raw bytes:

```bash
curl -s -X POST -H "Authorization: Bearer $PARTS_TOKEN" --data-binary @datasheet.pdf \
  "$PARTS_URL/api/upload?part_id=RES-000003-00&name=datasheet.pdf"
```

`part_id` may be a part number or id; `name` is the file name shown to users; optional `kind`
sets its type (see `attachments` above). Returns the
attachment `id` and the updated `part`. Draft parts only: files are locked on release (create
a new revision, which starts with copies of the current files).

| Action               | Fields | Notes |
| -------------------- | ------ | ----- |
| `delete_attachment`  | `id` of the attachment | Removes it from the part. The file is kept so an administrator can restore it. |
| `restore_attachment` | `id` of the attachment | Administrators only. |
| `attachment_kind`    | `id`, `kind` | Sets the file's type, for example `position` for the position file that CEM exports read. Draft parts only, like the files. |

## Preview images: `POST /api/image`

Add a preview image (PNG, JPEG or WebP, up to 10 MB), such as a 3D render of a board, by
sending its raw bytes:

```bash
curl -s -X POST -H "Authorization: Bearer $PARTS_TOKEN" --data-binary @top.png \
  "$PARTS_URL/api/image?part_id=PCA-000000-00&name=top.png"
```

Returns the image `id` and the updated `part`. Images do not change what is built, so unlike
files they can be added and removed after release (permission `images`: editors and
administrators on any part, drafters on drafts they may work on). The first image becomes
the part's main image. New revisions start with copies of the images.

| Action         | Fields | Notes |
| -------------- | ------ | ----- |
| `image_main`   | `id` of the image | Makes it the main image, shown first. |
| `image_delete` | `id` of the image | Deletes it. If it was the main image, the oldest remaining one becomes main. |

### Undo

| Action | Fields | Notes |
| ------ | ------ | ----- |
| `undo` | `id` of a change-log entry (from `history`) | Reverses that one change on a draft by applying the opposite action, which needs the same permission as doing it by hand. Refused if the part is no longer a draft, or if something changed the same field or row since (undo that first). The reversal is logged as normal entries with `details.undo_of`; undo one of those to redo. Not undoable: `created`, `deleted`, `lifecycle`, `bom_created`, `bom_assigned`, and some entries logged before undo was added. `bom_cleared` (a CSV replace import) can be undone once the BOM is empty again. |

## Bulk import: `POST /api/import`

Imports CSV text in two steps: preview, then confirm with the preview's digest. Nothing is
saved or numbered until you confirm, and a confirmed import saves everything or nothing.
CSV must be UTF-8, at most 1 MB and 500 rows.

**Parts** — columns `prefix`, `description` (required), `manufacturer`, `manufacturer_pn`,
`supplier`, `supplier_stock_code`, `package`, `parameters`, `notes`:

```json
{"kind": "parts", "csv": "prefix,description,manufacturer,manufacturer_pn\nRES,10k resistor,UNI-ROYAL,0603WAF1002T5E\n"}
```

**BOM** — add `"part_id"` (a draft part you may change) and `"mode"`: `"merge"` (update
matching lines, keep others) or `"replace"`. Columns `part_number`, `quantity` (required),
`references`. Rows for parts with `exclude_from_bom: 1` are skipped, with a warning.

The preview returns `preview`, `errors` (by CSV row), `warnings` (possible duplicates, skipped rows) and
`preview_digest`. If `errors` is empty, send the same request again with
`"confirm": true, "preview_digest": "<digest>"`. If anything changed in between, confirming
fails and you preview again.

## Common tasks

**Find a part, or create it if it doesn't exist**

1. `GET /api/parts?search={mpn}`. If a matching part is found, use it.
2. Otherwise `GET /api/prefixes` and pick the prefix that fits (ask a person if none does).
3. `POST /api/action` `{"action": "part", "prefix_id": …, "description": …, "manufacturer": …, "mpn": …, "package": …, "parameters": …}`.
   The response's `part.ipn` is the new part number.

**Fill in a new part**

- Supplier: `{"action": "offer", "part_id": ID, "supplier": "LCSC", "sku": "C25804", "price": "0.002", "currency": "USD", "url": "https://…"}`
- KiCad: `{"action": "cad_save", "part_id": ID, "label": "Standard", "symbol": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "value": "10k", "reference": "R"}`
- Datasheet: `POST /api/upload?part_id=ID&name=datasheet.pdf`

**Build a BOM for a board**

1. Create the board part (`action: part`), then `{"action": "assembly_bom", "id": BOARD_ID}` → BOM id.
2. For each component, find its id (`GET /api/parts/{part number}` or search) and add
   `{"action": "line", "bom_id": BOM_ID, "part_id": COMPONENT_ID, "quantity": 4, "refs": "R1-R4"}`.
   For many lines, use the BOM CSV import instead.
3. Check it with `GET /api/structure?id=BOARD_ID&build=1`.

**Change a released part**: `{"action": "revision", "id": ID}` creates a draft revision you
can edit; this works for any part. It starts with copies of the part's files.

**Clean up a mistake**: delete a wrong file with `delete_attachment`. Delete a draft you
created by mistake with `delete_part`. Both are recorded in the change history. To reverse
any other change to a draft, `undo` its change-log entry.

**Ready for release**: Drafters cannot release. Tell a person which part numbers are ready;
an Editor or Administrator releases them (components before the assemblies that use them).
