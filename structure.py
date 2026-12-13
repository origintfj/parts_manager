"""Per-revision part type, structure queries and database-specific branding."""

from collections import defaultdict

import permissions


def settings(c):
    return dict(c.execute('SELECT key,value FROM settings').fetchall())


def configure(c, d, user):
    if not permissions.is_admin(user):
        raise PermissionError('Administrator access required.')
    name = str(d.get('company_name', '')).strip()
    if len(name) > 120:
        raise ValueError('Company name must be at most 120 characters.')
    c.execute(
        "INSERT INTO settings(key,value) VALUES ('company_name',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (name,),
    )
    if d.get('remove_logo'):
        c.execute("DELETE FROM settings WHERE key IN ('logo_file','logo_mime')")
    return {'ok': True}


def logo_mime(data):
    if len(data) > 2 * 1024 * 1024:
        raise ValueError('Logo must be 2 MB or smaller.')
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    raise ValueError('Choose a PNG, JPEG, GIF or WebP image. SVG is not supported.')


def graph(c):
    parts = {r['id']: dict(r) for r in c.execute('SELECT * FROM parts')}
    children = defaultdict(list)
    parents = defaultdict(list)
    for r in c.execute('SELECT l.*,b.assembly_id FROM lines l JOIN boms b ON b.id=l.bom_id'):
        edge = dict(r)
        children[r['assembly_id']].append(edge)
        parents[r['part_id']].append(edge)
    return parts, children, parents


def where_used(c, id, all_revisions=False):
    parts, children, parents = graph(c)
    if id not in parts:
        raise ValueError('Part not found.')
    p = parts[id]
    ids = [id]
    if all_revisions:
        ids = [
            x['id']
            for x in parts.values()
            if x['prefix_id'] == p['prefix_id'] and x['part_number'] == p['part_number']
        ]
    result = []
    stack = [(x, [x], 1) for x in ids]
    while stack:
        current, path, quantity = stack.pop()
        for e in parents[current]:
            parent = e['assembly_id']
            if parent in path:
                raise ValueError('Circular BOM detected.')
            if len(path) > 100 or len(result) > 10000:
                raise ValueError('Structure too large to display all paths.')
            route = [parent] + path
            total = quantity * e['quantity']
            result.append(
                {
                    'assembly_id': parent,
                    'ipn': parts[parent]['ipn'],
                    'lifecycle': parts[parent]['lifecycle'],
                    'depth': len(path),
                    'quantity': str(total),
                    'path': [{'id': i, 'ipn': parts[i]['ipn']} for i in route],
                    'refs': e['refs'],
                }
            )
            stack.append((parent, route, total))
    return {'uses': result}


def explode(c, id, build):
    if build < 1 or build > 1000000:
        raise ValueError('Build quantity must be 1–1000000.')
    parts, children, parents = graph(c)
    if id not in parts:
        raise ValueError('Part not found.')
    totals = defaultdict(int)
    warnings = []
    count = 0

    def visit(current, path, multiplier):
        nonlocal count
        count += 1
        if count > 10000 or len(path) > 100:
            raise ValueError('Structure too large to expand.')
        if current in path:
            raise ValueError('Circular BOM detected.')
        nodes = []
        if not children[current]:
            totals[current] += multiplier
            return nodes
        for e in children[current]:
            child = e['part_id']
            q = multiplier * e['quantity']
            nested = visit(child, path + [current], q)
            nodes.append(
                {
                    'id': child,
                    'ipn': parts[child]['ipn'],
                    'has_bom': bool(children[child]),
                    'lifecycle': parts[child]['lifecycle'],
                    'quantity': e['quantity'],
                    'required': str(q),
                    'refs': e['refs'],
                    'children': nested,
                }
            )
        return nodes

    tree = visit(id, [], build)
    stock = {
        r[0]: r[1] for r in c.execute('SELECT part_id,SUM(quantity) FROM stock GROUP BY part_id')
    }
    flat = [
        {
            'id': i,
            'ipn': parts[i]['ipn'],
            'description': parts[i]['description'],
            'required': str(q),
            'available': stock.get(i, 0),
            'shortage': str(max(0, q - stock.get(i, 0))),
        }
        for i, q in sorted(totals.items(), key=lambda x: parts[x[0]]['ipn'])
    ]
    return {'tree': tree, 'flat': flat, 'warnings': sorted(set(warnings))}
