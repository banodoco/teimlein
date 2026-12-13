"""Generate the renderable Cafe example media deterministically (UF-2).

Reads the Cafe basis document at ``corpus/cafe/inputs/basis.json``,
synthesises real media bytes for every member, rewrites each locator
and digest (and any pin digest claim) to match, and writes
``cafe.json`` plus the media files beside this script:

- picture members: concatenated binary PPM frames (``P6`` header per
  frame, solid 4x3 colour per frame; frame ``n`` of the ``k``-th
  picture member is ``n + 1`` in channel ``k``), matching the member
  frame extent;
- the audio member: stereo signed 16-bit PCM WAV at 48000 Hz with
  exactly the member sample extent, left sample ``(n % 257) - 128``
  and right sample its negation.

Running this script again reproduces byte-identical outputs.  The
corpus inputs are never modified.  Standard library only.
"""

from __future__ import annotations

import copy
import hashlib
import json
import struct
import sys
import wave
from fractions import Fraction
from io import BytesIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
WIDTH, HEIGHT = 4, 3
FILENAMES = {"A": "cafe-a.ppm", "B": "cafe-b.ppm", "S": "score-s.wav"}


def _extent(wire):
    value = Fraction(int(wire["num"]), int(wire["den"]))
    assert value.denominator == 1 and value > 0, wire
    return int(value)


def _ppm_bytes(channel, count):
    header = f"P6\n{WIDTH} {HEIGHT}\n255\n".encode("ascii")
    chunks = []
    for n in range(count):
        pixel = [0, 0, 0]
        pixel[channel] = (n + 1) % 256
        chunks.append(header + bytes(pixel) * (WIDTH * HEIGHT))
    return b"".join(chunks)


def _wav_bytes(count):
    buffer = BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(48000)
        handle.writeframes(b"".join(
            struct.pack("<hh", (n % 257) - 128, 128 - (n % 257))
            for n in range(count)))
    return buffer.getvalue()


def build(source=SOURCE, out_dir=HERE):
    """Write ``cafe.json`` and its media under ``out_dir``; return the doc."""
    doc = copy.deepcopy(
        json.loads(Path(source).read_text(encoding="utf-8")))
    media_dir = Path(out_dir) / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    picture_channel = 0
    digest_by_member = {}
    for definition in doc["definitions"]:
        for member in definition["members"]:
            if "frames" in member:
                data = _ppm_bytes(picture_channel, _extent(member["frames"]))
                picture_channel += 1
            else:
                data = _wav_bytes(_extent(member["samples"]))
            filename = FILENAMES.get(member["id"],
                                     f"{member['id'].lower()}.bin")
            (media_dir / filename).write_bytes(data)
            member["locator"] = f"media/{filename}"
            member["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
            digest_by_member[(definition["id"], member["id"])] = \
                member["digest"]
    for track in doc["film"]["tracks"]:
        for item in track["items"]:
            for pin in item.get("pins") or []:
                key = (pin.get("definition"), pin.get("member"))
                if pin.get("digest") and key in digest_by_member:
                    pin["digest"] = digest_by_member[key]
    (Path(out_dir) / "cafe.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return doc


def main(argv=None):
    build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
