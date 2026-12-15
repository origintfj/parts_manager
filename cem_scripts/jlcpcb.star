# JLCPCB assembly export for the Parts Manager (see docs/exports.md).
#
# Produces, in one zip:
#   <assembly>_BOM_JLCPCB.csv   Comment, Designator, Footprint, JLCPCB Part #
#   <assembly>_CPL_JLCPCB.csv   Designator, Mid X, Mid Y, Layer, Rotation
#   <assembly>_gerbers.zip      the Gerbers file, from the assembly or its bare board, unchanged
#   export-report.txt           what was left out or corrected
# The column headers and value formats follow JLCPCB's sample BOM and CPL files
# (Sample-BOM_JLCSMT.xlsx and Sample-CPL_JLCSMT.xlsx from jlcpcb.com/help).
#
# Each BOM part needs a supplier entry linked to this CEM whose supplier part number is
# its JLCPCB/LCSC part number (C followed by digits). Its rotation and X/Y offsets correct
# the placement where JLCPCB's library draws the part differently from KiCad.

# Fail rather than export a BOM line with no JLCPCB part number.
REQUIRE_PART_NUMBERS = True

# Bottom-side rotations: JLCPCB views bottom parts through the board, so a KiCad rotation
# r becomes 180 - r (the convention of the widely used kicad-jlcpcb-tools plugin), and a
# rotation offset turns the other way. Check bottom parts in JLCPCB's placement preview.
MIRROR_BOTTOM_ROTATION = True


def number_text(value):
    """Rotation as JLCPCB's sample writes it: whole degrees without decimals."""
    text = fmt(value, 2)
    if text.endswith(".00"):
        text = text[:-3]
    return text


def export(data):
    ipn = data["assembly"]["ipn"]
    cem = data["cem"]["name"]
    report = []
    missing = []

    bom = [["Comment", "Designator", "Footprint", "JLCPCB Part #"]]
    part_for_ref = {}
    for line in data["lines"]:
        if not line["refs"]:
            continue  # Not placed, e.g. the bare board; the checks' notes list it.
        part = line["cem_part"]
        sku = part["sku"].strip() if part else ""
        if not sku:
            missing.append(line["ipn"])
        for ref in line["refs"]:
            part_for_ref[ref] = part
        bom.append([line["value"], ",".join(line["refs"]), line["footprint"] or line["package"], sku])

    if missing and REQUIRE_PART_NUMBERS:
        fail("No %s part number for: %s. Add a supplier entry linked to %s with the JLCPCB part number." % (cem, ", ".join(missing), cem))
    for ipn_missing in missing:
        report.append("%s has no JLCPCB part number; JLCPCB will ask about it." % ipn_missing)

    cpl = [["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]]
    for p in data["placements"]:
        part = part_for_ref.get(p["ref"])
        moved = corrected(p, part)
        rot_offset = part["rot_offset"] if part else 0
        if p["side"] == "bottom" and MIRROR_BOTTOM_ROTATION:
            rotation = angle(180 - p["rotation"] - rot_offset)
        else:
            rotation = moved["rotation"]
        if part and (part["rot_offset"] or part["x_offset"] or part["y_offset"]):
            report.append("%s (%s): corrected by rotation %s°, X %s mm, Y %s mm." % (
                p["ref"], p["ipn"], number_text(part["rot_offset"]), fmt(part["x_offset"], 3), fmt(part["y_offset"], 3)))
        cpl.append([
            p["ref"],
            fmt(moved["x"], 4) + "mm",
            fmt(moved["y"], 4) + "mm",
            "Top" if p["side"] == "top" else "Bottom",
            number_text(rotation),
        ])

    files = [
        {"path": ipn + "_BOM_JLCPCB.csv", "text": csv(bom)},
        {"path": ipn + "_CPL_JLCPCB.csv", "text": csv(cpl)},
    ]
    gerbers = [a for a in data["attachments"] if a["kind"] == "gerbers"]
    if len(gerbers) > 1:
        fail("More than one Gerbers file: %s. Keep one, normally on the bare board." % ", ".join(
            ["%s on %s" % (a["name"], a["part"]) for a in gerbers]))
    if gerbers:
        files.append({"path": ipn + "_gerbers.zip", "attachment": gerbers[0]["id"]})
        report.append("Gerbers: %s from %s." % (gerbers[0]["name"], gerbers[0]["part"]))
    else:
        report.append("No Gerbers file on %s or its bare board, so none is included." % ipn)

    report.insert(0, "%s for %s: %d BOM lines, %d placements." % (ipn, cem, len(bom) - 1, len(cpl) - 1))
    files.append({"path": "export-report.txt", "text": "\n".join(data["notes"] + report) + "\n"})
    return {"files": files, "report": report}
