#!/usr/bin/env python3
"""Plain-Python example producer for ``open_timeline.adapters`` (OCD-10c).

One plain file, standard library only. It reads one strict JSON
request from stdin and writes one strict JSON response to stdout;
it uses no network and writes no files. Run it through adapters with
an explicit Admission -- opening or rendering a document never runs
it. ``js_producer.mjs`` implements the identical algorithm, so equal
requests give equal output byte data (pixels and samples).

Algorithm (integer arithmetic throughout):
- Base pixel: the ``plate`` slot frame at the same request index
  when present, otherwise a generated pattern from the floored local
  frame number and pixel column/row. A present ``wash`` slot frame
  is averaged in per channel with floor division.
- Controls: ``tint`` [r,g,b] added per channel and clamped to
  [0,255] (default [0,0,0]); ``alpha_value`` appended when alpha is
  requested, clamped to [0,255] (default 255); ``audio_offset``
  added to each audio sample, clamped to int16 (default 0).
- Audio per requested time: ``samples_per_frame`` samples starting
  at exact sample ``time * samples_per_frame`` -- the ``score``
  slot sample at that absolute index when present, otherwise
  ``L = ((index*3) % 251) - 125, R = -L`` -- plus ``audio_offset``.
"""

import json
import math
import sys
from fractions import Fraction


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


def _wire(amount, unit):
    amount = Fraction(amount)
    return {"num": str(amount.numerator), "den": str(amount.denominator),
            "unit": unit}


def _clamp(value, low, high):
    return max(low, min(high, value))


def _slot(request, name, family):
    slot = (request.get("slot_inputs") or {}).get(name)
    if isinstance(slot, dict) and slot.get("family") == family:
        return slot
    return None


def produce(request):
    width = request["geometry"]["width"]
    height = request["geometry"]["height"]
    controls = request.get("controls") or {}
    tint = controls.get("tint", [0, 0, 0])
    alpha_value = _clamp(int(controls.get("alpha_value", 255)), 0, 255)
    audio_offset = int(controls.get("audio_offset", 0))
    plate = _slot(request, "plate", "picture")
    wash = _slot(request, "wash", "picture")
    score = _slot(request, "score", "audio")
    alpha = bool(request.get("alpha"))
    frames = []
    for index, time_wire in enumerate(request["times"]):
        moment = _fraction(time_wire)
        frame_number = moment.numerator // moment.denominator
        pixels = []
        for position in range(width * height):
            column, row = position % width, position // width
            if plate is not None and index < len(plate["frames"]):
                base = list(plate["frames"][index][position])
            else:
                base = [(frame_number * 37 + column * 11 + row * 5) % 256,
                        (frame_number * 17 + column * 7 + row * 3) % 256,
                        (frame_number * 29 + column * 13 + row * 2) % 256]
            if wash is not None and index < len(wash["frames"]):
                wash_pixel = wash["frames"][index][position]
                base = [(base[c] + wash_pixel[c]) // 2 for c in range(3)]
            pixel = [_clamp(base[c] + int(tint[c]), 0, 255) for c in range(3)]
            if alpha:
                pixel.append(alpha_value)
            pixels.append(pixel)
        frames.append({"time": time_wire, "width": width, "height": height,
                       "channels": 4 if alpha else 3, "pixels": pixels})
    audio = None
    audio_request = request.get("audio_request")
    if audio_request:
        samples_per_frame = int(audio_request["samples_per_frame"])
        segments = []
        for time_wire in request["times"]:
            start = _fraction(time_wire) * samples_per_frame
            samples = []
            for step in range(samples_per_frame):
                absolute = int(start) + step
                if score is not None and absolute < len(score["samples"]):
                    left, right = score["samples"][absolute]
                else:
                    left = ((absolute * 3) % 251) - 125
                    right = -left
                samples.append([_clamp(left + audio_offset, -32768, 32767),
                                _clamp(right + audio_offset, -32768, 32767)])
            segments.append({"time": time_wire,
                             "start_sample": _wire(int(start), "samples"),
                             "samples": samples})
        audio = {"sample_rate": int(audio_request["sample_rate"]),
                 "samples_per_frame": samples_per_frame,
                 "segments": segments}
    return {"schema_version": 0, "producer": request["producer"],
            "frames": frames, "audio": audio}


def main():
    try:
        request = strict_loads(sys.stdin.read())
        response = produce(request)
        sys.stdout.write(json.dumps(response, allow_nan=False,
                                    separators=(",", ":")) + "\n")
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        print(f"plain_producer: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
