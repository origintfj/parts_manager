# Parts Manager v6.2 — duplicate parts

## Upgrade

Stop the project and back up the entire `data` folder while stopped. Replace all application files with this package, keeping your `data` and `.env`. Rebuild the image and recreate the container, then refresh the browser. New module `cad.py` is included in the Dockerfile. No `.env` changes are needed. No manual database edits are needed.

The migration adds CAD mappings and API tokens. Upgrades from earlier versions also apply the existing unified-parts migration. All IDs, numbers, BOMs, stock, accounts, branding and attachments remain intact. Existing numbering counters continue forward. Do not run older application code against the upgraded database; restore the stopped backup to roll back.

## Duplicate parts

Open a part and click **Duplicate part** beside **New revision**. Review the prefilled specification, choose an active prefix, and click **Create duplicate**. Opening or cancelling the form does not reserve a number. Saving creates a new part number at revision 00 in Draft, even if the source is Active or Obsolete. Viewers cannot duplicate parts.

Manufacturer/MPN, description, category, package, parameters, notes and minimum stock are prefilled for editing. The source BOM and CAD mappings are copied at save time, with independent record IDs; BOM lines still reference the same child part revisions. Review copied schematic values, datasheet URLs and BOM contents on the new part after saving. Stock, movement history, supplier entries, lifecycle history and attachments start empty. The original stays unchanged. This differs from **New revision**, which retains the original part number and increments its revision.

No new database migration or configuration changes are required for v6.2. Keep `data` and `.env`, replace the application files, rebuild and recreate the container, and refresh the browser.

## Changes in v6.1

CAD mappings now have an **Exclude from simulation** checkbox. New mappings default to unchecked. Existing mappings retain their previous excluded setting on upgrade, including released mappings. Edit a Draft mapping to change it; released mappings still require a new revision. New revisions copy the setting. For symbols already placed in KiCad, change the symbol property or update from the library with attribute updates enabled; changing the server does not directly edit schematics.

Token lifetime accepts **0 days for no expiry**. The token list displays **Never** and still allows revocation. Existing token expiry dates are unchanged; create a new token and download its connection file if you want a permanent connection. Disabling the owning user still blocks access.

## KiCad integration

1. Open a **Draft** part and scroll to **CAD mappings → Add CAD mapping**.
2. Enter a name, symbol (`Device:R`), optional footprint (`Resistor_SMD:R_0603_1608Metric`), value (`10k`), reference prefix (`R`, without a number), and optional HTTP(S) datasheet URL. These are examples, not automatic library choices.
3. Add other mappings if needed. Each has a stable, never-reused mapping ID and appears as a separate choice in KiCad. One optional preferred mapping is listed first in Parts Manager; it does not force KiCad's selection. Disabled mappings are excluded from the API.
4. Release the part when ready. Mappings are locked with the specification and BOM. A new revision copies all mappings with new IDs so existing designs retain references to the old revision. Existing released parts need a new draft revision to add CAD data.
5. Open **KiCad integration** in the sidebar. Create a named, read-only token with an expiry (default 365 days; 0 means never). Enable draft visibility only if desired. Each user, including viewers, manages their own tokens.
6. Download the `.kicad_httplib` connection file before closing the token screen. The token is shown only once and stored as a hash in the database. A lost connection file requires a new token. Revoke unwanted tokens from the same screen.
7. In KiCad, add that connection file under **Preferences → Manage Symbol Libraries**. Its root URL defaults to your current origin plus `/kicad-api`, for example `http://nas.home.arpa:8085/kicad-api`. Use an address reachable from the workstation. The file contains the token; keep it private. Use HTTPS through your reverse proxy on untrusted networks.

This implements KiCad's v1 HTTP library protocol, documented at https://dev-docs.kicad.org/en/apis-and-binding/http-libraries/. It supplies catalogue metadata and references existing symbol/footprint libraries; it does not distribute those libraries or edit a KiCad design. Install the referenced libraries under the same nicknames on each workstation. References are syntax-checked by Parts Manager; availability and pin/pad compatibility must be checked in KiCad. Attachments continue to work normally but are not exposed through API tokens; use the mapping's datasheet URL for KiCad.

Categories correspond to user-defined part prefixes. Active enabled mappings appear in the chooser; draft mappings require an opted-in token. Obsolete mappings disappear from browsing but remain retrievable by ID for existing designs. All revisions are explicit: the integration never silently substitutes a newer revision. Fields include the exact internal part number, manufacturer, manufacturer part number, lifecycle and mapping name. Multiple supplier entries remain in Parts Manager; no arbitrary supplier is automatically selected for KiCad.

Tokens authorize only GET requests under `/kicad-api/v1/`, using `Authorization: Token <token>`. They cannot access stock, attachments, account settings or app mutation APIs. Revocation, expiry and disabling the owning user block subsequent API requests; re-enabling the user restores otherwise-valid tokens. Browser logout/password changes do not revoke API tokens. KiCad may continue displaying locally cached content until it refreshes; the generated config uses 60-second part and 600-second category cache durations.

The two new database tables are `cad_mappings` (foreign key to the exact `parts.id`) and `api_tokens` (foreign key to `users.id`). Data remains in the same bind-mounted SQLite database. No CAD mappings or tokens are created automatically during upgrade.

## Everything is a part

Every part can have an optional BOM. Open any Draft part to create/open a BOM. Parts without BOM lines are terminal items for flattened requirements, even if an empty BOM record exists. There is no Component/Assembly selector or prefix capability flag. The Parts with BOMs list is a convenience view of BOM owners.

New parts start Draft. Release locks their specification and structure, including an empty BOM. Adding/changing a released BOM requires a new revision; new revisions copy the selected source BOM without copying stock. All direct BOM parts must be Active before release. Draft → Active → Obsolete and Draft → Obsolete are allowed. Obsolete parts keep stock/history and existing references; they cannot be newly added to BOMs. Parts and allocated numbers are never deleted/recycled.

New prefixes allocate `ABC-000000-00`; existing counters are preserved. Prefixes are user-defined three-letter codes. Each BOM line references an exact part revision. Nested structures are allowed; circular references are rejected. Flattened totals expand all subassemblies and do not net off existing subassembly stock. Empty structures count as terminal parts, so the app cannot distinguish an unfinished empty assembly from a basic purchased part.

## New-parts CSV

Use **Import parts CSV** in the sidebar, download the example template, edit its sample rows, select a file and preview.

Columns:

```csv
prefix,description,manufacturer,manufacturer_pn,supplier,supplier_stock_code,package,parameters,notes
RES,10k resistor,Yageo,RC0603FR-0710KL,JLCPCB,C25804,0603,10 kΩ; 1%,Example only
```

`prefix` and `description` are required headers and values. Other columns are optional. Prefixes must already exist and be active; importing does not create mappings. All parts start Draft at revision 00 with automatically assigned numbers. Optional supplier and stock code create an initial supplier record. A supplier name is required when a stock code is supplied. Possible matches on manufacturer/MPN or supplier stock code produce warnings, not automatic merges. Duplicate warnings are included in the preview; confirm only if the new records are intended.

Preview shows provisional part numbers without committing records or consuming numbers. Saving allocates them under a database write transaction. If the result changed since preview (for example, another user allocated a number), saving is rejected and you must preview again.

## BOM CSV

Open a Draft part, create/open its BOM, then choose **Import BOM CSV**. The example template is available in the import dialog.

```csv
part_number,quantity,references
RES-000000-00,2,"R1,R2"
CAP-000000-00,1,C1
```

`part_number` and `quantity` are required. Numbers must exactly match existing revisions. Quantity is a positive whole number. References are optional; quote values containing commas. Duplicate rows for one part are rejected: combine their quantities/references first.

- **Merge:** imported rows replace quantity/references for matching existing lines; unmentioned lines stay unchanged. Quantities are not added together.
- **Replace:** the imported rows replace all current lines. Preview shows the complete resulting BOM before confirmation.

Missing/obsolete newly selected parts, invalid quantities, released/obsolete parent parts and cycles block import. The current BOM is rechecked when saving, including changes made after preview. If it changed, preview again.

Both flows use UTF-8 comma-delimited CSV (BOM accepted), up to 1 MB and 500 data rows. Unknown/duplicate headers are rejected. The templates contain example data, not automatically valid records for your database. Row errors refer to CSV record positions starting at 2 after the header. Correct all errors before confirming. The entire import saves in one transaction or nothing; a failed import does not leave partial records or consume numbers. Existing ordinary part/BOM entry remains available.

## Inventory, purchasing and structure

Parts support manufacturer/MPN, multiple supplier stock codes/links/prices, notes, parameters and attachments up to 20 MB. Categories/parameters/manufacturers/locations are free text. Signed stock adjustments require a reason and identify the logged-in user; negative quantities are rejected. History is retained, with the latest 100 movements shown per part.

Where used shows direct parent parts and optionally higher-level paths or uses of all revisions. Nested BOMs are expandable. Flattened requirements sum repeated terminal parts across paths. Structure traversal is bounded at 100 levels/10000 entries, returning an explicit error if exceeded. Legacy unassigned project BOMs remain available for assignment from a Draft part.

## Login, roles and configuration

The in-app login page uses server-side sessions. Log out and Switch user revoke the current session and return to login. Sessions last 12 hours; password changes invalidate them. Username is always required, even for a blank-password account. Same-origin browser tabs share the login. Roles are Administrator, Editor and Read only; administrators manage users, prefixes and company settings. CSV saves are available only to administrators/editors.

Keep the following optional settings in `.env`:

```dotenv
PASSWORD_MIN_LENGTH=12
ALLOW_EMPTY_PASSWORDS=false
SESSION_COOKIE_SECURE=false
```

Blank passwords are allowed only when explicitly enabled. Nonblank passwords still obey the minimum. Existing credentials are not rewritten by policy changes. Use the explicit empty-password checkbox to clear a saved password; a blank admin edit field otherwise keeps it unchanged. Changing APP_USER/APP_PASSWORD only affects initial account bootstrap, not existing users.

For direct `http://nas.home.arpa:8085`, leave secure cookies false. Set true for HTTPS-only use behind the NAS reverse proxy; the proxy should preserve the public Host header. Keep direct HTTP within your trusted network. The container runs as the configured NAS UID/GID (1030:100 defaults), with a portable `./data:/data` bind mount. It does not chown the NAS folder at startup.

## Branding and backup

Company settings stores the company name and logo reference in SQLite; logos are under `data/branding/`. PNG/JPEG/GIF/WebP up to 2 MB are supported. Replaced logo files remain on disk; the database reference selects the displayed image. Uploaded attachments live in `data/attachments/` and SQLite in `data/parts.sqlite3`.

Stop the project before backing up the full `data` folder, including any WAL/SHM files. Keep `.env` and source files separately. CSV catalogue export is not a complete backup. Preserve the NAS ownership on restore.

## Validation

Run `python -m unittest discover -q`. All 25 tests passed, covering sessions, roles, policy, inventory, lifecycle, structures, branding, CSV imports, CAD revision locking/copying, duplicate-part independence/permissions/transaction rollback, token isolation/revocation/expiry and KiCad API lifecycle filtering. An actual v5 → v6 upgrade preserved every existing table row and passed foreign-key checks and repeated startup. JavaScript syntax checks passed. The v6 → v6.1 migration also preserved released CAD settings and existing token expiry. Browser interaction, live KiCad integration and Docker/NAS deployment remain unverified in this environment.
