"""CSV previews use rolled-back writes; confirmation revalidates under one lock."""

import csv
import hashlib
import io
import json

import history
import permissions

PART_FIELDS = [
    'prefix',
    'description',
    'manufacturer',
    'manufacturer_pn',
    'supplier',
    'supplier_stock_code',
    'package',
    'parameters',
    'notes',
]
BOM_FIELDS = ['part_number', 'quantity', 'references']


def template(kind):
    out = io.StringIO(newline='')
    w = csv.writer(out)
    if kind == 'parts':
        w.writerow(PART_FIELDS)
        w.writerow(
            [
                'RES',
                '10k resistor',
                'UNI-ROYAL',
                '0603WAF1002T5E',
                'JLCPCB',
                'C25804',
                '0603',
                '10 kΩ; 1%',
                'Example only: edit before importing',
            ]
        )
    else:
        w.writerow(BOM_FIELDS)
        w.writerow(['RES-000000-00', 2, 'R1,R2'])
        w.writerow(['CAP-000000-00', 1, 'C1'])
    return out.getvalue()


def parse(kind, text):
    if not isinstance(text, str) or len(text.encode()) > 1024 * 1024:
        raise ValueError('CSV must be UTF-8 and at most 1 MB.')
    fields = PART_FIELDS if kind == 'parts' else BOM_FIELDS
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff'), newline=''), strict=True)
    headers = reader.fieldnames or []
    if len(headers) != len(set(headers)):
        raise ValueError('Duplicate column headers.')
    required = ['prefix', 'description'] if kind == 'parts' else ['part_number', 'quantity']
    if any(x not in headers for x in required):
        raise ValueError('Required columns: ' + ', '.join(required))
    unknown = set(headers) - set(fields)
    if unknown:
        raise ValueError('Unknown columns: ' + ', '.join(sorted(unknown)))
    result = []
    for number, row in enumerate(reader, 2):
        if None in row:
            raise ValueError(f'Row {number}: too many columns; quote values containing commas.')
        if not any(row.values()):
            continue
        result.append((number, {k: (row.get(k) or '').strip() for k in fields}))
        if len(result) > 500:
            raise ValueError('Maximum 500 data rows per import.')
    if not result:
        raise ValueError('CSV has no data rows.')
    return result


def run(c, d, user, mutate):
    kind = d.get('kind')
    commit = d.get('confirm') is True
    if kind not in ('parts', 'bom'):
        raise ValueError('Choose parts or BOM import.')
    try:
        records = parse(kind, d.get('csv', ''))
    except csv.Error as e:
        raise ValueError('Malformed CSV: ' + str(e)) from e
    c.execute('BEGIN IMMEDIATE')
    errors = []
    warnings = []
    preview = []
    seen = set()
    bom = None
    baseline = []
    try:
        if kind == 'bom':
            if d.get('mode') not in ('merge', 'replace'):
                raise ValueError('Choose merge or replace.')
            owner = c.execute('SELECT * FROM parts WHERE id=?', (int(d['part_id']),)).fetchone()
            if not owner or not permissions.unlocked(user, owner):
                raise ValueError('BOM import requires a draft part.')
            bom = mutate(c, {'action': 'assembly_bom', 'id': owner['id']}, user)['id']
            baseline = [
                tuple(r)
                for r in c.execute(
                    'SELECT part_id,quantity,refs FROM lines WHERE bom_id=? ORDER BY part_id',
                    (bom,),
                )
            ]
            if d['mode'] == 'replace':
                cleared = [
                    dict(r)
                    for r in c.execute(
                        'SELECT p.ipn AS part,l.quantity,l.refs FROM lines l '
                        'JOIN parts p ON p.id=l.part_id WHERE bom_id=? ORDER BY p.ipn',
                        (bom,),
                    )
                ]
                c.execute('DELETE FROM lines WHERE bom_id=?', (bom,))
                history.log(
                    c,
                    owner['id'],
                    user,
                    'bom_cleared',
                    reason='CSV import (replace)',
                    lines=cleared,
                )
        for number, row in records:
            c.execute('SAVEPOINT csv_row')
            try:
                if kind == 'parts':
                    prefix = c.execute(
                        'SELECT id FROM part_prefixes WHERE code=? AND active=1',
                        (row['prefix'].upper(),),
                    ).fetchone()
                    if not prefix:
                        raise ValueError('Unknown or inactive prefix: ' + row['prefix'])
                    if not row['description']:
                        raise ValueError('Description is required.')
                    if (
                        row['manufacturer_pn']
                        and c.execute(
                            'SELECT 1 FROM parts WHERE lower(manufacturer)=lower(?) AND lower(mpn)=lower(?)',
                            (row['manufacturer'], row['manufacturer_pn']),
                        ).fetchone()
                    ):
                        warnings.append(
                            f'Row {number}: manufacturer/MPN matches an existing or earlier imported part.'
                        )
                    if (
                        row['supplier_stock_code']
                        and c.execute(
                            'SELECT 1 FROM offers WHERE lower(supplier)=lower(?) AND sku=?',
                            (row['supplier'], row['supplier_stock_code']),
                        ).fetchone()
                    ):
                        warnings.append(f'Row {number}: supplier stock code is already in use.')
                    values = {
                        **row,
                        'action': 'part',
                        'prefix_id': prefix[0],
                        'mpn': row['manufacturer_pn'],
                        'sku': row['supplier_stock_code'],
                    }
                    id = mutate(c, values, user)['id']
                    p = c.execute(
                        'SELECT ipn,description,lifecycle FROM parts WHERE id=?', (id,)
                    ).fetchone()
                    preview.append({'row': number, **dict(p)})
                else:
                    p = c.execute(
                        'SELECT id,exclude_from_bom FROM parts WHERE ipn=?', (row['part_number'],)
                    ).fetchone()
                    if not p:
                        raise ValueError('Part revision not found: ' + row['part_number'])
                    if p['exclude_from_bom']:
                        warnings.append(
                            f'Row {number}: {row["part_number"]} is marked Exclude from BOM, '
                            'so it was skipped.'
                        )
                    elif p[0] in seen:
                        raise ValueError(
                            'Duplicate part in CSV; combine quantity/references into one row.'
                        )
                    else:
                        seen.add(p[0])
                        mutate(
                            c,
                            {
                                'action': 'line',
                                'bom_id': bom,
                                'part_id': p[0],
                                'quantity': row['quantity'],
                                'refs': row['references'],
                            },
                            user,
                        )
                c.execute('RELEASE csv_row')
            except (ValueError, KeyError, OverflowError) as e:
                c.execute('ROLLBACK TO csv_row')
                c.execute('RELEASE csv_row')
                errors.append({'row': number, 'error': str(e)})
        if kind == 'bom':
            preview = [
                dict(r)
                for r in c.execute(
                    'SELECT p.ipn,l.quantity,l.refs FROM lines l JOIN parts p ON p.id=l.part_id WHERE bom_id=? ORDER BY p.ipn',
                    (bom,),
                )
            ]
        payload = {'preview': preview, 'warnings': warnings, 'errors': errors}
        digest = hashlib.sha256(
            json.dumps({'result': payload, 'baseline': baseline}, sort_keys=True).encode()
        ).hexdigest()
        if commit:
            if errors:
                raise ValueError('Import contains errors. Nothing was saved; preview again.')
            if d.get('preview_digest') != digest:
                raise ValueError(
                    'The result has changed since preview. Preview again before saving.'
                )
            c.commit()
            return {**payload, 'saved': True, 'count': len(records), 'bom_id': bom}
        c.rollback()
        return {**payload, 'saved': False, 'preview_digest': digest}
    except Exception:
        c.rollback()
        raise
