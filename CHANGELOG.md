# Changelog

## Unreleased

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
