"""Give every part a category from its prefix's list, through the Parts Manager API.

Categories belong to prefixes (Part prefixes in the web app). This script adds a suggested
set of categories, suggests a category for each part from its description, and sets the
categories you approve. Run it with a super administrator's API token: only a super
administrator can change the category of a released or obsolete part.

    export PARTS_URL=http://nas:8085 PARTS_TOKEN=...
    python3 scripts/categories.py seed               # the categories it would add
    python3 scripts/categories.py seed --apply       # add them
    python3 scripts/categories.py suggest > categories.csv
    # Review categories.csv: correct the "category" column, blank means none.
    python3 scripts/categories.py apply categories.csv           # what would change
    python3 scripts/categories.py apply categories.csv --apply   # change it

Every change goes through the normal API, so it is recorded in each part's change history.
`apply` also adds any category in the file that its prefix does not have yet.
"""

import csv
import json
import os
import re
import sys
import urllib.error
import urllib.request

# Suggested categories for each prefix, and the words in a part's description, MPN or
# package that suggest each one (case-insensitive regular expressions, tried in order;
# None matches every part, as a default). Prefixes not listed have no categories.
RULES = {
    'RES': [
        ('Current sense', r'current sense|shunt'),
        ('Resistor array', r'array|network'),
        ('Potentiometer', r'potentiometer|trimmer'),
        ('Chip resistor', None),
    ],
    'CAP': [
        ('Electrolytic', r'electrolytic'),
        ('Polymer', r'polymer'),
        ('Tantalum', r'tantalum'),
        ('Film', r'\bfilm\b'),
        ('Ceramic (MLCC)', None),
    ],
    'IND': [
        ('Ferrite bead', r'ferrite'),
        ('Common-mode choke', r'common.mode|choke'),
        ('RF inductor', r'\bRF\b|\d\s*nH'),
        ('Power inductor', None),
    ],
    'CON': [
        ('Header', r'header|pin strip'),
        ('Power jack', r'barrel|DC jack|power jack'),
        ('Audio jack', r'audio'),
        ('Terminal block', r'terminal'),
        ('USB', r'\bUSB'),
        ('RF', r'\bSMA\b|U\.FL|\bRF\b'),
        ('Wire-to-board', r'JST|wire.to.board|crimp'),
    ],
    'SIC': [
        ('Sensor', r'sensor|RTD|temperature|humidity|accelerometer|to-digital'),
        ('Logic', r'\bgate\b|NOR|NAND|buffer|inverter|flip.flop|logic'),
        ('Analog', r'analog|switch|op.?amp|amplifier|comparator'),
        ('Power conversion', r'buck|boost|LDO|regulator|converter|charger|PMIC'),
        ('Interface', r'UART|RS.?485|\bCAN\b|transceiver|level.shift|interface'),
        ('Wireless', r'Wi.?Fi|Bluetooth|\bBLE\b|radio|wireless'),
    ],
    'UIC': [
        ('Memory', r'flash|EEPROM|memory|SRAM'),
        ('Microcontroller', r'MCU|microcontroller|ESP32|STM32|ATmega|RP2040'),
        ('Programmable logic', r'FPGA|CPLD'),
    ],
    'PIC': [
        ('Memory', r'flash|EEPROM|memory|SRAM'),
        ('Microcontroller', r'MCU|microcontroller|ESP32|STM32|ATmega|RP2040'),
        ('Programmable logic', r'FPGA|CPLD'),
    ],
    'DIO': [
        ('Bridge rectifier', r'bridge'),
        ('TVS / ESD', r'\bTVS\b|\bESD\b'),
        ('Zener', r'zener'),
        ('Schottky', r'schottky'),
        ('Rectifier', r'rectifier'),
        ('Small signal', r'switching|signal'),
    ],
    'FET': [
        ('N-channel MOSFET', r'N.channel|\bNMOS'),
        ('P-channel MOSFET', r'P.channel|\bPMOS'),
    ],
    'LED': [
        ('RGB', r'\bRGB'),
        ('Illumination', r'illumination|power LED|\bCOB\b'),
        ('Indicator', None),
    ],
    'REL': [
        ('Solid-state relay', r'solid.state|\bSSR\b'),
        ('Signal relay', r'signal'),
        ('Power relay', None),
    ],
    'BRD': [
        ('Test point', r'test point'),
        ('Mounting hole', r'mounting hole'),
        ('Fiducial', r'fiducial'),
        ('Logo', r'logo'),
        ('Panel feature', r'mouse bite|mask aligner|panel|v.score'),
        ('Programming footprint', r'tag.connect|programming'),
        ('Antenna', r'antenna'),
    ],
    'SMP': [
        ('Fastener', r'screw|\bnut\b|washer|bolt|rivet|insert'),
        ('Standoff / spacer', r'standoff|spacer'),
        ('Enclosure', r'enclosure|\bbox\b|\bcase\b'),
        ('Thermal', r'heatsink|heat sink|thermal'),
        ('Fan', r'\bfan\b'),
        ('Label', r'label|sticker'),
        ('Light pipe', r'light pipe'),
    ],
    # Custom parts: the process is not in the description, so these are left to you.
    'CMP': [
        ('Machined', r'machined|CNC'),
        ('Sheet metal', r'sheet metal|bent|folded'),
        ('3D printed', r'3D.print|printed'),
        ('Moulded', r'moulded|molded|injection'),
        ('Laser cut', r'laser'),
    ],
    'ASM': [
        ('Cable assembly', r'cable|harness'),
        ('Mechanical assembly', r'mechanical'),
        ('Final product', None),
    ],
}


def call(method, path, body=None):
    url = os.environ.get('PARTS_URL', '').rstrip('/')
    token = os.environ.get('PARTS_TOKEN', '')
    if not url or not token:
        sys.exit('Set PARTS_URL (e.g. http://nas:8085) and PARTS_TOKEN (an API token).')
    request = urllib.request.Request(
        url + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(request) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            message = json.load(e).get('error', e.reason)
        except ValueError:
            message = e.reason
        raise SystemExit(f'{method} {path}: {e.code} {message}') from None


def prefixes():
    """{code: prefix with its categories} from the API."""
    return {p['code']: p for p in call('GET', '/api/prefixes')}


def all_parts():
    parts, offset = [], 0
    while True:
        page = call('GET', f'/api/parts?lifecycle=all&limit=500&offset={offset}')
        parts += page['parts']
        offset += len(page['parts'])
        if not page['parts'] or offset >= page['total']:
            return parts


def suggestion(part):
    """The category RULES suggest for a part, or its current one if no rule matches."""
    text = ' '.join(part[k] or '' for k in ('description', 'mpn', 'package'))
    for name, pattern in RULES.get(part['prefix'], []):
        if pattern is None or re.search(pattern, text, re.IGNORECASE):
            return name
    return part['category']


def add_categories(wanted, found, apply):
    """Add each (prefix code, category) in `wanted` that the prefix does not have yet."""
    added = 0
    for code, name in sorted(wanted):
        prefix = found.get(code)
        if not prefix:
            raise SystemExit(f'Unknown prefix {code}.')
        if any(c['name'].lower() == name.lower() for c in prefix['categories']):
            continue
        print(f'{"Adding" if apply else "Would add"} category {code} · {name}')
        if apply:
            call(
                'POST',
                '/api/action',
                {'action': 'category', 'prefix_id': prefix['id'], 'name': name},
            )
        added += 1
    return added


def seed(apply):
    found = prefixes()
    wanted = {(code, name) for code, rules in RULES.items() if code in found for name, _ in rules}
    count = add_categories(wanted, found, apply)
    print(f'{count} categories {"added" if apply else "to add"}.')


def suggest():
    out = csv.writer(sys.stdout)
    out.writerow(['ipn', 'lifecycle', 'description', 'current', 'category'])
    for p in all_parts():
        out.writerow([p['ipn'], p['lifecycle'], p['description'], p['category'], suggestion(p)])


def apply_file(path, apply):
    with open(path, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    parts = {p['ipn']: p for p in all_parts()}
    missing = [r['ipn'] for r in rows if r['ipn'] not in parts]
    if missing:
        raise SystemExit('Not found: ' + ', '.join(missing))
    changes = [
        (parts[r['ipn']], r['category'].strip())
        for r in rows
        if r['category'].strip() != parts[r['ipn']]['category']
    ]
    add_categories({(p['prefix'], name) for p, name in changes if name}, prefixes(), apply)
    for part, name in changes:
        print(
            f'{part["ipn"]} ({part["lifecycle"]}): '
            f'{part["category"] or "(none)"} → {name or "(none)"}'
        )
        if apply:
            call('POST', '/api/action', {'action': 'part', 'id': part['id'], 'category': name})
    print(f'{len(changes)} parts {"changed" if apply else "to change"}.')
    # Categories no part will have, and that are not suggested ones: candidates to remove.
    final = {(p['prefix'], p['category'].lower()) for p in parts.values()}
    final -= {(p['prefix'], p['category'].lower()) for p, _ in changes}
    final |= {(p['prefix'], name.lower()) for p, name in changes}
    suggested = {(code, name.lower()) for code, rules in RULES.items() for name, _ in rules}
    for code, prefix in sorted(prefixes().items()):
        for c in prefix['categories']:
            if (code, c['name'].lower()) not in final | suggested:
                print(f'Unused afterwards: {code} · {c["name"]} (delete it under Part prefixes)')
    if not apply:
        print('Nothing was changed. Add --apply to make these changes.')


if __name__ == '__main__':
    args = sys.argv[1:]
    apply = '--apply' in args
    args = [a for a in args if a != '--apply']
    if args == ['seed']:
        seed(apply)
    elif args == ['suggest']:
        suggest()
    elif len(args) == 2 and args[0] == 'apply':
        apply_file(args[1], apply)
    else:
        sys.exit(__doc__)
