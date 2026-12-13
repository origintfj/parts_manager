"""Runs one CEM export script, in its own process: `python -I sandbox.py`.

Reads {"mode": "run" | "check", "source": ..., "data": ..., "time": seconds} as JSON on stdin and writes
{"result": ...} or {"error": ...} as JSON on stdout. exports.py starts it with a time limit.

Scripts are Starlark (a small Python-like language): they can compute and return values,
nothing else. They have no file, network or process access and cannot import anything;
the only extras are the helper functions below. The memory and CPU limits stop a script
that loops or allocates without end; the parent process kills it if it overruns its time.
"""

import csv
import io
import json
import math
import resource
import sys
import time

MEMORY = 512 * 1024 * 1024
CPU_SECONDS = 20


def number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a number.')
    if not math.isfinite(value):
        raise ValueError(f'{name} must be finite.')
    return float(value)


def fmt(value, places=4):
    """A number with a fixed number of decimal places, e.g. fmt(1.5, 2) == '1.50'.
    Never '-0.00'."""
    places = int(number(places, 'places'))
    if not 0 <= places <= 10:
        raise ValueError('places must be 0–10.')
    text = f'{number(value, "value"):.{places}f}'
    return text[1:] if text.lstrip('-0.') == '' and text.startswith('-') else text


def angle(value):
    """An angle in degrees, normalised to 0 ≤ angle < 360."""
    result = number(value, 'angle') % 360
    return 0.0 if result >= 360 else result


def corrected(placement, part=None):
    """A placement with a supplier entry's corrections applied: returns {x, y, rotation}.

    `rot_offset` is added to the rotation (degrees, counter-clockwise viewed from the top).
    `x_offset`/`y_offset` (mm) are measured on the part as drawn in the footprint editor:
    unrotated, viewed from the top, +Y up. They turn with the part, and their X is mirrored
    for parts on the bottom, which KiCad flips left to right. Positions use the position
    file's own axes (KiCad's: +Y up). Bottom rotations are returned as KiCad gives them;
    a CEM that counts them differently converts them in its script.
    """
    part = part or {}
    rotation = number(placement['rotation'], 'rotation')
    dx = number(part.get('x_offset') or 0, 'x_offset')
    dy = number(part.get('y_offset') or 0, 'y_offset')
    if placement['side'] == 'bottom':
        dx = -dx
    theta = math.radians(rotation)
    x = number(placement['x'], 'x') + dx * math.cos(theta) - dy * math.sin(theta)
    y = number(placement['y'], 'y') + dx * math.sin(theta) + dy * math.cos(theta)
    rot_offset = number(part.get('rot_offset') or 0, 'rot_offset')
    return {'x': round(x, 6), 'y': round(y, 6), 'rotation': angle(rotation + rot_offset)}


def to_csv(rows, delimiter=','):
    """CSV text from a list of rows (lists of values). Quotes only where needed."""
    out = io.StringIO(newline='')
    writer = csv.writer(out, delimiter=delimiter, lineterminator='\r\n')
    for row in rows:
        writer.writerow(['' if v is None else v for v in row])
    return out.getvalue()


HELPERS = {'fmt': fmt, 'angle': angle, 'corrected': corrected, 'csv': to_csv}


def main():
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    request = json.loads(sys.stdin.read())
    try:
        import starlark as sl
    except ImportError:
        print(json.dumps({'error': 'The starlark-pyo3 package is not installed on the server.'}))
        return
    try:
        module = sl.Module()
        for name, function in HELPERS.items():
            module.add_callable(name, function)
        source = request['source']
        if request['mode'] == 'check':
            # Fails to resolve, with Starlark's own message, unless export is defined.
            source += '\n\ndef export_type_check():\n    return type(export)\n'
        sl.eval(module, sl.parse('script.star', source), sl.Globals.standard())
        frozen = module.freeze()
        if request['mode'] == 'check':
            if frozen.call('export_type_check') != 'function':
                raise ValueError('export must be a function: def export(data): ...')
            result = None
        else:
            start = time.monotonic()
            limit = request['time']  # Seconds of evaluation before the script is cancelled.
            options = sl.EvalOptions(check_cancelled=lambda: time.monotonic() - start > limit)
            result = frozen.call_with(options, 'export', request['data']).value
        print(json.dumps({'result': result}))
    except (sl.StarlarkError, ValueError) as e:
        message = str(e)
        if 'error: Evaluation cancelled' in message:
            message = f'The script ran for more than {request["time"]} seconds and was stopped.'
        print(json.dumps({'error': message}))


if __name__ == '__main__':
    main()
