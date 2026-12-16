# User guide

- [Finding your way around](#finding-your-way-around)
- [Parts and lifecycle](#parts-and-lifecycle)
- [Stock, suppliers and files](#stock-suppliers-and-files)
- [Preview images](#preview-images)
- [Change history and undo](#change-history-and-undo)
- [BOMs and structure](#boms-and-structure)
- [CEM exports](#cem-exports)
- [CSV import and export](#csv-import-and-export)
- [KiCad integration](#kicad-integration)

What you can do depends on your role; see [Users and roles](installation.md#users-and-roles).
Buttons for things your role cannot do are hidden.

**Light or dark:** under **My account → Appearance**, choose *Match system* (the default:
light or dark as set on the device you are using), *Light* or *Dark*. The choice is saved
with your account, so it follows you to other devices.

## Finding your way around

The **Parts catalogue** lists every part with its lifecycle, manufacturer part number,
package and stock. Search matches part numbers, descriptions, manufacturers, parameters and
notes; you can also filter by category, by lifecycle (default: Draft & active) and to parts
below their minimum stock.

Clicking a part number opens the **part page**:

![A part page](images/part-page.png)

- The summary at the top shows the description, manufacturer, MPN, package, supplier part
  numbers, parameters and notes, with **Edit part**, **Duplicate part** and **New revision**.
- On the left: the lifecycle, the BOM and, for assemblies, the CEMs that can build it. On the
  right: stock, suppliers and files. CAD mappings run across the full width below.
- **Where used**, **Stock history** and **Change history** are folded away at the bottom;
  click to open them.
- Forms for adjusting stock, adding suppliers and attaching files open from their **+**
  buttons.

Parts and BOMs open as pages with their own address (`…/#part/RES-000012-00`,
`…/#bom/3`), so you can bookmark them, share the link, and use the browser's Back button. The
**←** link at the top goes back to where you came from: for example from a part on a BOM line
back to the BOM, and from there back to the assembly. Part numbers are ordinary links, so
middle-click, Ctrl/Cmd-click or the browser's context menu open a part in a new tab.

## Parts and lifecycle

**+ Add part** chooses a prefix and allocates the next number at revision `00`. Parts have
manufacturer, manufacturer part number (MPN), description, category, package, parameters,
notes and a minimum stock level. Parameters and locations are free text.

The **category** is chosen from a list that belongs to the part's prefix, for example *Test
point* or *Mounting hole* for `BRD` parts, or left as *None* where the prefix says it all.
Administrators maintain each prefix's categories under **Part prefixes** (open a prefix). The
catalogue's category filter lists them as prefix · category. A category is part of the
specification, so it is locked on release like the rest.
*Exclude from BOM* starts with the prefix's default and can be changed on a draft; it is for
items such as mounting holes, fiducials and logos, which BOM imports skip and KiCad leaves out
of its BOM.

Every part has a lifecycle:

- **Draft** — new parts start here. The specification, BOM, CAD mappings and files can be
  edited.
- **Active** — *Release as Active* locks the specification, BOM, CAD mappings and files. A part
  with a BOM can only be released when every part in its BOM is Active. Editors and
  Administrators can still change a released mapping's value, datasheet, simulation, preferred
  and enabled settings; its name, symbol, footprint and reference stay locked. They can also
  change the part's notes: **Edit part** on a released part greys out and labels the locked
  fields, leaving only the notes. Notes and preview images do not change what is built.
- **Obsolete** — kept with its stock and history, but cannot be added to new BOM lines.

Allowed changes are Draft → Active → Obsolete and Draft → Obsolete (a
[super administrator](installation.md#super-administrators) can make any change). Released
and obsolete parts are never deleted.

Each revision has its own lifecycle. Releasing `-01` does not change `-00`: both stay Active,
and either can be used in BOMs, stocked and chosen in KiCad, until you mark the old one
Obsolete. Assemblies that already use an obsolete revision keep it; a new revision of such an
assembly copies the line but cannot be released until it uses an Active revision instead.

To change a released part, open it and choose **New revision**: this creates the same number
with the next revision (e.g. `-01`) in Draft, copying the specification, BOM, CAD mappings,
supplier entries (with their CEM corrections) and files (each file is copied, so the new
revision can delete or replace it without affecting the released one).
**Duplicate part** instead creates a *new* part number from the same specification (also
copying BOM and CAD mappings, but not stock, suppliers, history or attachments).

A draft that was never released can be deleted with **Delete draft** (Editors and
Administrators: any draft; Drafters: their own). Its BOM, CAD mappings, suppliers and files go
with it. Deletion is refused while the draft is used in any BOM or has any stock or stock
history. Its part number is never used again: deleting `RES-000012-01` leaves a gap, and the
next revision is `-02`. This matters because the draft may already have been placed in a
design (for example through a KiCad token that includes drafts).

## Stock, suppliers and files

- **Stock** — **+ Adjust stock** changes the quantity at a named location by a positive or
  negative amount, with a reason. Stock cannot go negative. Each adjustment is recorded with
  the user and time under **Stock history** (latest 100).
- **Suppliers** — any number of supplier entries with stock code, price, currency and link.
  **Edit** changes an entry. An entry can be linked to a CEM (contract manufacturer), making
  its stock code that CEM's part number, with placement corrections for that CEM (see
  [CEM exports](exports.md)).
- **Datasheets and attachments** — upload files up to 50 MB. Clicking a PDF or image
  opens it in a new browser tab (the browser's viewer has its own download and print
  buttons); **↓** next to it downloads it. Other files download when clicked. Each file
  has a type (Datasheet, Schematic, Gerbers, Position file, Drawing, 3D model such as STEP,
  Fabrication file such as STL, 3MF or DXF, or Other); CEM exports read the position file and
  Gerbers. Files can be added and deleted only while a part is a draft; they are locked on
  release like the specification. **✕** deletes a file; the file is kept on disk, and an
  Administrator can restore it from **Deleted files** while the part is still a draft.

## Preview images

A part can have preview images, for example 3D renders of the top and bottom of a board. They
appear beside the part's notes: the **main image** large, the others small below it. Click
one to view it full size; ← and → (or the arrow keys) step through them, and **Open full
size** opens the image on its own. **+ Add image** adds PNG, JPEG or WebP images (up to 10 MB
each, several at once); **Make main** chooses the image shown first, and **Delete** removes
one. The first image added becomes the main one.

Images do not change what is built, so unlike files they can be changed after a part is
released (by Editors and Administrators; Drafters on drafts they may work on). Changes are
recorded in the change history. A new revision starts with copies of the images.

## Change history and undo

**Change history** lists every change to the part: who, when, and what changed, with removed
text struck through in red and added text in green (long text such as notes shows only the
changed words). It covers the specification, lifecycle, BOM lines, CAD mappings, suppliers,
files and the *open to drafters* setting. The history of a deleted draft is kept (see `GET /api/history` in
the [API reference](api.md)). Stock adjustments have their own history. Changes made before
the change log was added (version 10 of the database) are not listed.

While a part is a draft, **Undo** next to a change reverses that one change, for example a bad
edit by an agent. You need the same permission as for making the change by hand (restoring a
deleted file is for Administrators). If something has changed the same field or row since,
the undo is refused: undo the later change first. Each undo is recorded in the history, and
undoing an undo redoes the change. Creating, deleting, lifecycle changes and stock cannot be
undone, nor can some changes logged before undo was added.

## BOMs and structure

Any Draft part can have a BOM: open the part and choose **Create BOM**, then add lines (part
revision, quantity, reference designators). BOM lines point to an exact part revision, and
each part number links to that part. Nested BOMs are allowed; circular ones are rejected.
**Parts with BOMs** in the sidebar lists all parts that have one.

![A BOM page](images/bom.png)

The BOM page compares the parts needed for a build quantity with stock on hand. For a part
with a BOM it also shows the expanded tree and the flattened component totals.
**Where used** on any part page shows which BOMs include it, optionally through higher-level
assemblies and across all revisions.

## CEM exports

Administrators add the contract manufacturers (CEMs) that assemble boards under **CEMs**,
each with an export script that writes its BOM and placement files. On an assembly part,
**Assembly exports** lists the CEMs that can build it. **Export…** checks the BOM against the
file marked as the position file, shows what will be produced, and downloads a zip. The
position file and Gerbers are normally attached to the bare board on the assembly's BOM, so
one board's files serve every assembly built from it. Each
download is recorded in the part's change history. See [CEM exports](exports.md) for setting
up, the checks, placement corrections and writing scripts. A JLCPCB script is included in
[`cem_scripts/`](../cem_scripts).

## CSV import and export

**Import parts CSV** (sidebar) creates many Draft parts at once. Download the template from
the dialog. Columns:

```csv
prefix,description,manufacturer,manufacturer_pn,supplier,supplier_stock_code,package,parameters,notes
RES,10k resistor,UNI-ROYAL,0603WAF1002T5E,JLCPCB,C25804,0603,10 kΩ; 1%,Example only
```

`prefix` and `description` are required; the prefix must exist and be active.

**Import BOM CSV** (on a Draft part's BOM page) adds lines:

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

**Export catalogue** in the sidebar downloads all parts with total stock as CSV. This is a
convenience export, not a backup; see [Data, backups and upgrades](data-and-backups.md).

## KiCad integration

Parts Manager can act as a KiCad HTTP symbol library, so you can place parts from your
catalogue directly in KiCad schematics.

![Editing a CAD mapping](images/cad-mapping.png)

1. Open a **Draft** part and add a **CAD mapping**: a name, KiCad symbol (e.g. `Device:R`),
   optional footprint (e.g. `Resistor_SMD:R_0603_1608Metric`), value, reference prefix
   (e.g. `R`) and optional datasheet URL. A part can have several mappings.
2. Release the part. Each mapping's name, symbol, footprint and reference are locked with the
   revision; Editors and Administrators can still change its value, datasheet, simulation,
   preferred and enabled settings (**Edit settings**). KiCad copies these into a symbol when it
   is placed, so existing schematics pick up a change only through
   *Update Symbols from Library*.
3. Open **KiCad integration** in the sidebar and create a token. Tick *Include draft parts*
   if you also want drafts in KiCad. Lifetime 0 days means it never expires.
4. **Download the `.kicad_httplib` file straight away** — the token is shown only once.
   Keep the file private; it contains the token.
5. In KiCad: **Preferences → Manage Symbol Libraries**, add the file.

The symbol and footprint libraries named in mappings must be installed in KiCad under the
same nicknames. Tokens are read-only and can only read the catalogue (not stock,
attachments or accounts). Revoke tokens from the same screen. Parts marked *Exclude from BOM*
are sent to KiCad with its *Exclude from bill of materials* attribute set. Of the fields
KiCad receives, only the value and reference are shown on the schematic; the others are
hidden. Obsolete parts disappear from KiCad's chooser but existing designs can still resolve
them.
