#!/usr/bin/env python3
"""Village world producer for ``open_timeline.adapters`` (OCD-10d).

One plain file, standard library only. It reads one strict JSON
request from stdin and writes one strict JSON response to stdout;
it uses no network and writes no files. Run it only through adapters
with an explicit Admission -- opening or rendering a document never
runs it. The declared output is sequence-only: adapters refuse a
direct or out-of-order seek with ``UNSUPPORTED_SEEK`` and the caller
must request the world frames in order (bounded replay from the
start of the occurrence). The timeline controls the occurrence, the
camera binding, and the world-time mapping: requested times are
world times in frames (the placement's body time, which for the
window occurrence starts at its ``in`` of 4s = frame 96); the
producer itself keeps no state between requests.

Controls: ``camera`` names the bound view. ``"street-approach"``
and ``"cafe-window"`` are admitted; any other camera fails the
producer visibly (exit 2), never a fabricated view. There are no
input slots.

Pixels at world frame ``n = floor(world_time)``, column ``c``,
row ``r`` (all values bounded by construction):

- ``street-approach``: sky rows 0..5 are
  ``[80 + 10r, 120 + 5r, 180]``; ground rows 6..11 are
  ``[90, 90, 90]`` with centre dashes ``[220, 200, 60]`` at columns
  7 and 8 when ``(r + n // 24) % 2 == 0``; a tram pixel
  ``[200, 60, 60]`` at column ``(n // 24) % width`` on rows 8..11
  overrides the ground.
- ``cafe-window``: the wall is ``[120, 90, 70]``; the window
  rectangle (columns 2..13, rows 2..9) is
  ``[200 - 5c, 150 - 5r, 90]``; a reflection ``[240, 240, 230]``
  crosses it where ``(c - r + n // 24) % 8 == 0``; mullions
  ``[60, 50, 40]`` at column 7 and row 5 of the window override
  the reflection. The reflection moves with world time, so the
  world-time mapping is visible in the pixels.

Output is opaque RGB only; requesting alpha is refused by adapters
at the capability stage before this file runs.
"""

import json
import math
import sys
from fractions import Fraction

_CAMERAS = ("street-approach", "cafe-window")


def _no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _no_nonfinite(token):
    raise ValueError(f"non-finite JSON number {token!r}")


def _finite(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {token!r}")
    return value


def strict_loads(text):
    return json.loads(text, object_pairs_hook=_no_duplicates,
                      parse_constant=_no_nonfinite, parse_float=_finite)


def _fraction(wire):
    return Fraction(int(wire["num"]), int(wire["den"]))


def _street(n, column, row, width):
    if row <= 5:
        return [80 + 10 * row, 120 + 5 * row, 180]
    pixel = [90, 90, 90]
    if column in (7, 8) and (row + n // 24) % 2 == 0:
        pixel = [220, 200, 60]
    if row >= 8 and column == (n // 24) % width:
        pixel = [200, 60, 60]
    return pixel


def _cafe(n, column, row):
    if 2 <= column <= 13 and 2 <= row <= 9:
        pixel = [200 - 5 * column, 150 - 5 * row, 90]
        if (column - row + n // 24) % 8 == 0:
            pixel = [240, 240, 230]
        if column == 7 or row == 5:
            pixel = [60, 50, 40]
        return pixel
    return [120, 90, 70]


def produce(request):
    width = request["geometry"]["width"]
    height = request["geometry"]["height"]
    controls = request.get("controls") or {}
    camera = controls.get("camera")
    if camera not in _CAMERAS:
        raise ValueError(f"unknown camera {camera!r}")
    frames = []
    for time_wire in request["times"]:
        moment = _fraction(time_wire)
        n = math.floor(moment)
        pixels = []
        for position in range(width * height):
            column, row = position % width, position // width
            if camera == "street-approach":
                pixels.append(_street(n, column, row, width))
            else:
                pixels.append(_cafe(n, column, row))
        frames.append({"time": time_wire, "width": width, "height": height,
                       "channels": 3, "pixels": pixels})
    return {"schema_version": 0, "producer": request["producer"],
            "frames": frames, "audio": None}


def main():
    try:
        request = strict_loads(sys.stdin.read())
        response = produce(request)
        sys.stdout.write(json.dumps(response, allow_nan=False,
                                    separators=(",", ":")) + "\n")
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        print(f"world_producer: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
