#!/usr/bin/env python3
"""Mink performer producer for ``open_timeline.adapters`` (OCD-10d).

One plain file, standard library only. It reads one strict JSON
request from stdin and writes one strict JSON response to stdout;
it uses no network and writes no files. Run it only through adapters
with an explicit Admission -- opening or rendering a document never
runs it. The declared output is seekable (not sequence-only): the
performer pose is a pure function of the exact local time, so any
single time, in any order, gives the agreed frame.

Controls (declaration defaults overridden by named caller controls):

- ``trajectory``: ``{space: "canvas-normalized",
  interpolation: "ease-in-out", points: [{time, position}, ...]}``.
  ``time`` is a rational wire in frames (local time); ``position``
  is ``[x, y]`` rational wires in percent where the unit is
  ``"percent"`` (100 is the canvas edge). Between neighbouring
  points the segment fraction ``u`` (exact rational) is eased with
  the smoothstep ``3u^2 - 2u^3`` per coordinate. Before the first
  point and after the last point the end position holds.
- ``cues``: ``[{time, duration, action}, ...]`` rational wires in
  frames. A cue is active on the half-open interval
  ``[time, time + duration)``. Actions are this producer's private
  grammar: ``"wave"`` selects the wave pose; ``"jump"`` selects the
  jump pose and lifts the sprite one sprite-height upward. If cues
  overlap, jump beats wave beats idle. An unknown action fails the
  producer visibly (exit 2), never silently idles.
- ``size_percent``: sprite box edge as a percentage of the canvas
  edge, per axis: ``max(1, floor(edge * size_percent / 100))``
  (25 with a 16x12 canvas gives a 4x3 sprite).

Placement (integer arithmetic after the exact position): the
centre column is ``floor(x_percent * width / 100 + 1/2)`` (ties
toward the later pixel), likewise for rows; the box extends
``sprite_width // 2`` columns left of the centre and
``sprite_height // 2`` rows above it, clipped to the canvas. A
jump lifts the box by ``sprite_height`` rows.

Pixels: inside the box at pose ``p`` (0 idle, 1 wave, 2 jump) the
colour is sprite-sheet frame ``p`` at the same canvas pixel when a
``sprites`` slot input supplies that frame, otherwise the
procedural pose pattern: idle ``[190 + 10*checker, 80, 60]``,
wave ``[60, 190 + 10*checker, 80]``, jump
``[60, 80, 190 + 10*checker]`` where ``checker`` is 1 when
``(column + row)`` is odd. Outside the box the pixel is
``[0, 0, 0]``. Alpha, when requested, is 255 inside the box and 0
outside; the ``sprites`` slot is optional.
"""

import json
import math
import sys
from fractions import Fraction

_ACTIONS = {"wave": 1, "jump": 2}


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


def _position_at(points, moment):
    """Exact canvas-normalized percent position at local ``moment``."""
    if moment <= points[0][0]:
        return points[0][1]
    if moment >= points[-1][0]:
        return points[-1][1]
    for index in range(len(points) - 1):
        start_time, start_pos = points[index]
        end_time, end_pos = points[index + 1]
        if start_time <= moment < end_time:
            span = end_time - start_time
            if span <= 0:
                raise ValueError("trajectory points are not increasing")
            u = (moment - start_time) / span
            eased = 3 * u * u - 2 * u * u * u
            return tuple(a + (b - a) * eased
                         for a, b in zip(start_pos, end_pos))
    return points[-1][1]


def _pose_at(cues, moment):
    pose = 0
    for start, duration, action in cues:
        if start <= moment < start + duration:
            pose = max(pose, _ACTIONS[action])
    return pose


def _procedural(pose, column, row):
    checker = 10 if (column + row) % 2 else 0
    if pose == 1:
        return [60, 190 + checker, 80]
    if pose == 2:
        return [60, 80, 190 + checker]
    return [190 + checker, 80, 60]


def produce(request):
    width = request["geometry"]["width"]
    height = request["geometry"]["height"]
    controls = request.get("controls") or {}
    trajectory = controls.get("trajectory") or {}
    if trajectory.get("space") != "canvas-normalized" \
            or trajectory.get("interpolation") != "ease-in-out":
        raise ValueError("unsupported trajectory space or interpolation")
    points = [(_fraction(point["time"]),
               (_fraction(point["position"][0]),
                _fraction(point["position"][1])))
              for point in trajectory["points"]]
    if not points:
        raise ValueError("trajectory has no points")
    cues = []
    for cue in controls.get("cues") or ():
        if cue["action"] not in _ACTIONS:
            raise ValueError(f"unknown cue action {cue['action']!r}")
        cues.append((_fraction(cue["time"]), _fraction(cue["duration"]),
                     cue["action"]))
    size = _fraction(controls["size_percent"]) \
        if isinstance(controls.get("size_percent"), dict) \
        else Fraction(controls.get("size_percent", 25))
    sprite_w = max(1, (width * size) // 100)
    sprite_h = max(1, (height * size) // 100)
    sprites = (request.get("slot_inputs") or {}).get("sprites")
    if sprites is not None and sprites.get("family") != "picture":
        sprites = None
    alpha = bool(request.get("alpha"))
    frames = []
    for time_wire in request["times"]:
        moment = _fraction(time_wire)
        pose = _pose_at(cues, moment)
        x_percent, y_percent = _position_at(points, moment)
        centre_col = math.floor(x_percent * width / 100 + Fraction(1, 2))
        centre_row = math.floor(y_percent * height / 100 + Fraction(1, 2))
        left = centre_col - sprite_w // 2
        top = centre_row - sprite_h // 2
        if pose == 2:
            top -= sprite_h
        sheet = sprites["frames"][pose] \
            if sprites is not None and pose < len(sprites["frames"]) else None
        pixels = []
        for position in range(width * height):
            column, row = position % width, position // width
            inside = left <= column < left + sprite_w \
                and top <= row < top + sprite_h
            if inside:
                pixel = list(sheet[position]) if sheet is not None \
                    else _procedural(pose, column, row)
                if alpha:
                    pixel.append(255)
            else:
                pixel = [0, 0, 0, 0] if alpha else [0, 0, 0]
            pixels.append(pixel)
        frames.append({"time": time_wire, "width": width, "height": height,
                       "channels": 4 if alpha else 3, "pixels": pixels})
    return {"schema_version": 0, "producer": request["producer"],
            "frames": frames, "audio": None}


def main():
    try:
        request = strict_loads(sys.stdin.read())
        response = produce(request)
        sys.stdout.write(json.dumps(response, allow_nan=False,
                                    separators=(",", ":")) + "\n")
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        print(f"mink_producer: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
