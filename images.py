"""Preview images on parts, such as 3D renders of a board.

Unlike files, images do not change what is built, so they stay editable after release
(permission 'images'). Each part has at most one main image, shown first; the first image
added becomes the main one. Stored files live in the data folder's `images/` folder.
"""

import secrets

import history

MAX_IMAGE = 10 * 1024 * 1024


def kind(data):
    """The image type from the file's content (not its name), or None."""
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def mime(data):
    """The type of an uploaded image, or ValueError."""
    if len(data) > MAX_IMAGE:
        raise ValueError('Images must be 10 MB or smaller.')
    found = kind(data)
    if not found:
        raise ValueError('Choose a PNG, JPEG or WebP image.')
    return found


def listing(c, part_id):
    """A part's images, main first."""
    return [
        {**dict(r), 'url': f'/image/{r["id"]}'}
        for r in c.execute(
            'SELECT id,name,main FROM images WHERE part_id=? ORDER BY main DESC,id', (part_id,)
        )
    ]


def add(c, user, part_id, name, data, stored):
    """Record an uploaded image whose bytes app.py has written to `stored`."""
    kind = mime(data)
    main = not c.execute('SELECT 1 FROM images WHERE part_id=? AND main=1', (part_id,)).fetchone()
    image_id = c.execute(
        'INSERT INTO images(part_id,name,stored,mime,main) VALUES (?,?,?,?,?)',
        (part_id, name, stored, kind, int(main)),
    ).lastrowid
    history.log(c, part_id, user, 'image_added', id=image_id, name=name, size=len(data))
    return image_id


def find(c, d):
    row = c.execute('SELECT * FROM images WHERE id=?', (int(d['id']),)).fetchone()
    if not row:
        raise ValueError('Image not found.')
    return row


def delete(c, d, user):
    """Remove an image. If it was the main one, the oldest remaining image takes over."""
    row = find(c, d)
    c.execute('DELETE FROM images WHERE id=?', (row['id'],))
    if row['main']:
        c.execute(
            'UPDATE images SET main=1 WHERE id=(SELECT MIN(id) FROM images WHERE part_id=?)',
            (row['part_id'],),
        )
    history.log(c, row['part_id'], user, 'image_deleted', id=row['id'], name=row['name'])
    # app.py removes the stored file once the deletion is committed.
    return {'ok': True, 'remove_images': [row['stored']]}


def make_main(c, d, user):
    row = find(c, d)
    if not row['main']:
        c.execute('UPDATE images SET main=0 WHERE part_id=?', (row['part_id'],))
        c.execute('UPDATE images SET main=1 WHERE id=?', (row['id'],))
        history.log(c, row['part_id'], user, 'image_main', id=row['id'], name=row['name'])
    return {'ok': True}


def copy(c, old_id, new_id):
    """Give a new revision the same images. Returns [[source, copy]] stored names for
    app.py to copy, so deleting an image from one revision leaves the other's."""
    copies = []
    for r in c.execute(
        'SELECT name,stored,mime,main FROM images WHERE part_id=? ORDER BY id', (old_id,)
    ).fetchall():
        stored = secrets.token_hex(24)
        c.execute(
            'INSERT INTO images(part_id,name,stored,mime,main) VALUES (?,?,?,?,?)',
            (new_id, r['name'], stored, r['mime'], r['main']),
        )
        copies.append([r['stored'], stored])
    return copies
