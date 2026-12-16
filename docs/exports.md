# CEM exports and export scripts

A CEM (contract electronic manufacturer, such as JLCPCB) assembles boards. Each one wants
the BOM and placement (pick-and-place) files in its own format. The Parts Manager keeps one
**export script** per CEM. On an assembly part, **Export…** next to a CEM runs that CEM's
script and downloads the result as a zip.

The example for JLCPCB is [`cem_scripts/jlcpcb.star`](../cem_scripts/jlcpcb.star).

## Setting up

1. **Add the CEM** (administrators): **CEMs** in the sidebar, then **+ Add CEM**.
2. **Upload its script.** Open the CEM, paste the script or use **Load from a file**, and press
   **Test script** to try it on an assembly. Then save it with **Save as version N**. Every
   version is kept, and each export records which version it ran.
3. **Link the supplier entries.** Each part needs a supplier entry linked to the CEM (choose it
   under **CEM** when adding or editing the entry), whose supplier part number is the CEM's part
   number (for JLCPCB, the LCSC `C…` number).
4. **Prepare the bare board.** The position file and the Gerbers come from the board layout,
   so they belong on the bare board part (for example `PCB-000000-00`):
   - attach KiCad's position file, for both sides and including parts that are not fitted,
     and set its type to **Position file**;
   - attach the Gerbers zip and set its type to **Gerbers**.
5. **Prepare the assembly.** On the assembly part (for example `PCA-000000-00`):
   - give it its BOM, including the bare board (quantity 1, no designators);
   - under **Assembly exports**, add the CEM.

   The export takes the position file and the Gerbers from the bare board on the BOM, so each
   new revision of the assembly picks up the board it lists. The BOM decides which placements
   are used, so one board's position file serves every assembly built from it. Files can
   also be attached to the assembly itself, but there must be only one position file and one
   Gerbers file between the assembly and its BOM parts.

   Files are locked on release, so a released board's position file and Gerbers, and a
   released assembly's BOM, are frozen.

## The position file

Export it from KiCad as CSV, in millimetres, for both sides, with the same origin as the
Gerbers:

```bash
kicad-cli pcb export pos --format csv --units mm --side both -o board-pos.csv board.kicad_pcb
```

In the PCB editor this is **File → Fabrication Outputs → Component Placement**, with
*CSV*, *Millimeters* and *Single file for both sides*. The export reads the columns `Ref`,
`PosX`, `PosY`, `Rot` and `Side`, plus `Val` and `Package` if present.

## What the export checks

Before the script runs, the Parts Manager checks the following. The script cannot skip these
checks. Every problem found is listed, and nothing is produced until they are fixed.

- The assembly has BOM lines.
- Exactly one position file is marked, on the assembly or on a part on its BOM, and it reads
  correctly.
- No designator appears twice, in the position file or across BOM lines.
- Each BOM line with designators has as many of them as its quantity.
- Every designator in the BOM is in the position file.
- A part with several supplier entries for the CEM has one marked **Preferred**.

Placements that are in the position file but not in the BOM, such as parts that are not
fitted, are left out and listed in the report. BOM lines with no designators, such as the
bare board, are passed to the script but are not placed.

## Placement corrections

A supplier entry linked to a CEM has three corrections for when the CEM's library draws the
part differently from KiCad:

| Field | Meaning |
|---|---|
| **Rotation offset** | Degrees added to KiCad's rotation, counter-clockwise viewed from the top. |
| **X offset**, **Y offset** | Millimetres from KiCad's centre to the CEM's, measured on the part as drawn in KiCad's footprint editor: unrotated, viewed from the top, +Y up. They turn with the part. |

Most parts need none. Corrections are not locked by release, because they describe the CEM's
process rather than the design. Changes are recorded in the part's change history.

## Writing a script

Scripts are written in [Starlark](https://github.com/bazelbuild/starlark/blob/master/spec.md),
a small language that looks like Python. A script can only compute and return values: it
cannot read or write files, use the network or import anything. It runs in a separate process
with a 15-second time limit and a memory limit, so the server is safe whatever an uploaded
script contains. Unlike Python, Starlark has no `while` loops, no recursion and no classes,
and `%` formatting has no precision (use `fmt`). `fail("message")` stops the export and shows
the message.

A script defines `export(data)` and returns:

```python
{
    "files": [
        {"path": "BOM.csv", "text": "…"},                    # a text file the script writes
        {"path": "gerbers.zip", "attachment": 47},           # an attachment, copied unchanged
        {"path": "gerbers/top.gtl", "attachment": 47, "member": "board-F_Cu.gtl"},  # one file from a zip attachment
        {"path": "extra.zip", "zip": [ … more entries … ]},  # a zip inside the zip
    ],
    "report": ["Lines shown before downloading", …],          # optional
}
```

Paths can contain folders (`a/b.csv`) but cannot start with `/` or contain `..`, `\` or `:`.
An export is limited to 500 files and 100 MB. Attachments must be the assembly's own files,
or fab files (Gerbers and position files) of parts on its BOM: the ones listed in
`data["attachments"]`.

### `data`

```python
{
    "assembly": {"ipn": "PCA-000000-00", "description": "…", "revision": 0, "lifecycle": "draft"},
    "cem": {"name": "JLCPCB"},
    "lines": [                        # BOM lines, by part number
        {
            "ipn": "RES-000002-00", "description": "10kΩ 1% Resistor",
            "manufacturer": "YAGEO", "mpn": "RC0402FR-0710KL", "package": "0402",
            "value": "10k",            # the default CAD mapping's value, else the part number
            "footprint": "R_0402_1005Metric",   # its footprint, without the library name
            "quantity": 3, "refs": ["R1", "R3", "R6"],
            "cem_part": {              # the entry to use (the preferred one), or None
                "supplier": "JLCPCB", "sku": "C60490", "price": "", "currency": "USD", "url": "",
                "preferred": 0, "rot_offset": 0.0, "x_offset": 0.0, "y_offset": 0.0, "notes": "",
            },
            "cem_parts": [ … ],       # every entry for this CEM, preferred first
        },
    ],
    "placements": [                   # the position file's rows that are in the BOM
        {"ref": "R1", "ipn": "RES-000002-00", "value": "10k", "package": "R_0402_1005Metric",
         "x": 187.5, "y": -154.5, "rotation": 0.0, "side": "top"},   # "top" or "bottom"; mm, degrees
    ],
    "attachments": [                  # the assembly's files, then its BOM parts' fab files
        {"id": 47, "name": "gerbers.zip", "kind": "gerbers", "part": "PCB-000000-00",
         "members": ["board-F_Cu.gtl", …]},   # part: the part the file is attached to
    ],                                # kind: "", datasheet, schematic, gerbers, position, drawing, model, fabrication
    "notes": ["…"],                   # the checks' notes, e.g. placements left out
}
```

### Helper functions

| Function | Returns |
|---|---|
| `fmt(number, places)` | The number as text with a fixed number of decimals, e.g. `fmt(1.5, 3)` is `"1.500"`. |
| `angle(degrees)` | The angle normalised to 0 ≤ angle < 360. |
| `corrected(placement, cem_part)` | `{"x", "y", "rotation"}`: the placement with the entry's corrections applied (`cem_part` may be `None`). The X offset is mirrored for bottom parts. The rotation is KiCad's plus the offset, so a CEM that counts bottom rotations differently converts them itself (see the JLCPCB script). |
| `csv(rows)` | CSV text from a list of rows (lists of values), quoting only where needed. |

### JLCPCB specifics

The JLCPCB script follows JLCPCB's sample files:

- **BOM:** `Comment, Designator, Footprint, JLCPCB Part #`, with designators separated by commas.
- **CPL:** `Designator, Mid X, Mid Y, Layer, Rotation`, with positions such as `95.0518mm`,
  layer `Top`/`Bottom`, and rotation in degrees counter-clockwise.

For bottom parts it reports the rotation as 180 − KiCad's rotation, the convention of the
widely used kicad-jlcpcb-tools plugin, and turns rotation offsets the other way. Check
bottom parts in JLCPCB's placement preview. If they come out wrong, set
`MIRROR_BOTTOM_ROTATION = False` at the top of the script, or adjust it.
