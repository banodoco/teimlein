"""Reference renderer for the portable Open Timeline subset (OCD-10a).

Invoke as ``python -m open_timeline.render PATH --range 0..144 --out DIR``.
The range is half-open in film frames.  Output frames are numbered
``frame_000000.ppm`` (absolute film frame, zero padded) and the mixed
soundtrack is ``audio.wav``, both written only after every required
placement for the range has resolved, verified and composed in memory.
The output directory must not exist or must be empty; a nonempty
directory is refused before anything is written or deleted.

Local media formats (the only formats this renderer reads):

- A picture member is a file of concatenated binary PPM frames.  Each
  frame is the header ``P6\\n<width> <height>\\n255\\n`` followed by
  ``width * height * 3`` RGB bytes, frames back to back to end of file.
  All frames share one size and their count equals the member extent.
- An audio member is an ordinary RIFF/WAVE file of signed 16-bit stereo
  PCM at the document sample rate, with exactly the member extent in
  samples per channel.

Identity (which member a placement selects) comes from
:mod:`open_timeline.identity`; all time composition comes from
:mod:`open_timeline.clock`.  Picture gaps are black, audio gaps are
silence, audio contributions are summed (then clipped to int16), and a
``gain`` effect scales audio samples.  Anything else required by the
requested range -- a missing or stale member, an unresolved placement,
an unsupported effect or producer claim, a managed locator, or media
outside the document root -- refuses the render before output.

Extension facts under ``teimlein.compose`` are never interpreted by
this renderer (Section 10.2).  When the rendered range contains such
facts, the render still succeeds but carries a loss notice instead of
dropping them silently: ``render_document`` returns them under
``loss_notices`` as Section 10.3-style entries (``path``, ``feature``,
``class``) naming the envelope fields present, and the CLI prints one
notice per ignored envelope to stderr.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import wave
from fractions import Fraction
from io import BytesIO
from pathlib import Path

from . import producers
from .clock import Clock as TimelineClock
from .clock import boundary
from .identity import ABSENT
from .identity import build_index
from .identity import identity_diagnostics
from .identity import parse_document
from .identity import resolve_identity

__all__ = [
    "RenderError",
    "parse_range",
    "read_pcm_wav",
    "read_ppm_frames",
    "render_document",
    "main",
]

_KNOWN_CODES = {
    "AMBIGUOUS_TARGET", "CONFLICTING_SELECTION", "DEFINITION_CONFLICT",
    "DIGEST_MISMATCH", "DUPLICATE_ID", "EXECUTION_DENIED",
    "INVALID_RANGE", "INVALID_SCHEMA", "INVALID_TIME", "MISSING_DIGEST",
    "MISSING_MEDIA", "NESTING_TOO_DEEP", "OUTPUT_EXISTS",
    "PRESERVATION_REQUIRED", "RANGE_EXCEEDS_MEMBER", "REFERENCE_CYCLE", "STALE_BASIS",
    "UNRESOLVED", "UNSUPPORTED_EFFECT", "UNSUPPORTED_PRODUCER",
    "UNSUPPORTED_SEEK",
}

_RANGE_RE = re.compile(r"^([0-9]+)\.\.([0-9]+)$")
_WHITESPACE = b" \t\r\n"


class RenderError(ValueError):
    """A render refusal carrying a stable diagnostic code."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(f"{code}: {message}")


def _fail(code, message):
    raise RenderError(code, message)


def _object_without_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_nonfinite_constant(text):
    raise ValueError(f"non-finite JSON number {text!r}")


def _parse_finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {text!r}")
    return value


def parse_range(text):
    """Parse a half-open ``START..END`` film-frame range."""
    match = _RANGE_RE.match(text) if isinstance(text, str) else None
    if match is None:
        _fail("INVALID_RANGE", f"expected START..END, got {text!r}")
    start, end = int(match.group(1)), int(match.group(2))
    if end <= start:
        _fail("INVALID_RANGE", f"empty or reversed range {text!r}")
    return start, end


def _wrap_clock_errors(fn):
    try:
        return fn()
    except RenderError:
        raise
    except ValueError as exc:
        code = str(exc).split(":", 1)[0].strip()
        if code not in _KNOWN_CODES:
            code = "INVALID_TIME"
        raise RenderError(code, str(exc)) from exc


def read_ppm_frames(data):
    """Read concatenated binary PPM frames. Returns ``(w, h, frames)``."""
    if not isinstance(data, (bytes, bytearray)):
        _fail("INVALID_MEDIA", "PPM data must be bytes")
    data = bytes(data)
    pos = 0
    size = len(data)
    frames = []
    dims = None

    def token():
        nonlocal pos
        while pos < size:
            char = data[pos]
            if char in _WHITESPACE:
                pos += 1
            elif char == 0x23:  # '#' starts a header comment
                while pos < size and data[pos] not in b"\r\n":
                    pos += 1
            else:
                break
        start = pos
        while pos < size and data[pos] not in _WHITESPACE:
            pos += 1
        return data[start:pos]

    while True:
        magic = token()
        if not magic:
            break
        if magic != b"P6":
            _fail("INVALID_MEDIA", "picture member is not binary PPM (P6)")
        try:
            width = int(token())
            height = int(token())
            maxval = int(token())
        except ValueError:
            _fail("INVALID_MEDIA", "malformed PPM header")
        if width <= 0 or height <= 0 or maxval != 255:
            _fail("INVALID_MEDIA", "PPM needs positive size and maxval 255")
        # Exactly one whitespace byte separates the header from the raster.
        if pos >= size:
            _fail("INVALID_MEDIA", "truncated PPM raster")
        if data[pos:pos + 2] == b"\r\n":
            pos += 2
        else:
            pos += 1
        raster = width * height * 3
        if size - pos < raster:
            _fail("INVALID_MEDIA", "truncated PPM raster")
        if dims is None:
            dims = (width, height)
        elif dims != (width, height):
            _fail("INVALID_MEDIA", "PPM frames in one member differ in size")
        frames.append(data[pos:pos + raster])
        pos += raster
    if not frames:
        _fail("INVALID_MEDIA", "picture member holds no frames")
    return dims[0], dims[1], frames


def read_pcm_wav(data):
    """Read a stereo signed-16-bit PCM WAV. Returns ``(rate, samples)``.

    ``samples`` is a flat interleaved tuple ``(L0, R0, L1, R1, ...)``.
    """
    try:
        with wave.open(BytesIO(bytes(data)), "rb") as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            rate = wav.getframerate()
            frames = wav.getnframes()
            comptype = wav.getcomptype()
            raw = wav.readframes(frames)
    except (wave.Error, EOFError, struct.error) as exc:
        _fail("INVALID_MEDIA", f"audio member is not a readable WAV: {exc}")
    if channels != 2 or width != 2 or comptype != "NONE":
        _fail("INVALID_MEDIA", "audio member must be stereo 16-bit PCM WAV")
    if len(raw) != frames * 4:
        _fail("INVALID_MEDIA", "truncated WAV sample data")
    return rate, struct.unpack(f"<{frames * 2}h", raw)


def _integer_extent(member, key):
    extent = member.extent.value
    if extent.denominator != 1 or extent <= 0:
        _fail("INVALID_TIME", f"{key}: member extent must be a positive integer")
    return extent.numerator


def _member_path(root, member, key):
    locator = member.locator
    if locator.startswith("managed:"):
        _fail("UNSUPPORTED_PRODUCER",
              f"{key}: managed locator {locator!r} has no resolver here")
    if locator.startswith("/") or "\\" in locator or "://" in locator \
            or ".." in locator.split("/"):
        _fail("INVALID_SCHEMA", f"{key}: locator {locator!r} is not document-relative")
    candidate = root / locator
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        _fail("EXECUTION_DENIED", f"{key}: locator escapes the document root")
    if not candidate.is_file():
        _fail("MISSING_MEDIA", f"{key}: no file for locator {locator!r}")
    return candidate


def _gain(effects, family, where):
    """Exact gain product of enabled gain effects; refuse unsupported kinds."""
    if effects is ABSENT or effects is None:
        return Fraction(1)
    gain = Fraction(1)
    for effect in effects:
        if effect.kind != "gain":
            _fail("UNSUPPORTED_EFFECT",
                  f"{where}: effect {effect.id!r} kind {effect.kind!r} is unsupported")
        if family != "audio":
            _fail("UNSUPPORTED_EFFECT",
                  f"{where}: gain effect {effect.id!r} is audio-only")
        if effect.family != "audio":
            _fail("UNSUPPORTED_EFFECT",
                  f"{where}: gain effect {effect.id!r} is not an audio effect")
        if effect.enabled:
            gain *= effect.value.value
    return gain


def _check_producer_claims(objects, where):
    # The one shared capability check lives in open_timeline.producers:
    # only the exact vendor.producer entry carrying an explicit boolean
    # ``required: true`` is a required claim (Sections 9-10), recognised
    # identically by validation. Optional data under any other name, or
    # without that boolean, is preserved extension data and never
    # blocks a render.
    diags = producers.node_diagnostics(objects, where)
    if diags:
        _fail(diags[0]["code"],
              f"{where}: producer claim "
              f"{producers.PRODUCER_EXTENSION_KEY!r} is unsupported")


def _fallback_picture_dims(document, root):
    """Canvas size from the first verifiable picture member, if needed.

    A range covering only picture gaps still renders black frames at the
    plate size, so a slice agrees with the same frames sliced from a
    full render.  Members that cannot be read or verified are skipped;
    with none available the caller falls back to a 1x1 canvas.
    """
    for definition in document.definitions:
        for member in definition.members:
            if member.family != "picture" or member.locator.startswith("managed:"):
                continue
            candidate = root / member.locator
            resolved = candidate.resolve()
            if not resolved.is_relative_to(root) or not candidate.is_file():
                continue
            data = candidate.read_bytes()
            if "sha256:" + hashlib.sha256(data).hexdigest() != member.digest:
                continue
            try:
                width, height, _frames = read_ppm_frames(data)
            except RenderError:
                continue
            return width, height
    return None


def _segment_sources(segment, lo, hi):
    """Yield ``(position, source_index)`` for quantised parent positions."""
    start, _end = segment.parent.boundaries()
    if segment.speed == 1:
        source = math.floor(segment.source.start + (lo - start))
        for position in range(lo, hi):
            yield position, source
            source += 1
    else:
        current = segment.source.start + (lo - start) * segment.speed
        for position in range(lo, hi):
            yield position, math.floor(current)
            current += segment.speed


def render_document(document_path, out_dir, frame_range=None):
    """Render ``document_path`` over a half-open frame range into ``out_dir``.

    Returns a summary dict.  Raises :class:`RenderError` before writing
    anything when required media or operations are unsupported.
    """
    out_path = Path(out_dir)
    if out_path.exists():
        if not out_path.is_dir():
            _fail("OUTPUT_EXISTS", f"output {str(out_path)!r} is not a directory")
        if any(out_path.iterdir()):
            _fail("OUTPUT_EXISTS",
                  f"output directory {str(out_path)!r} is not empty")
    path = Path(document_path)
    if not path.is_file():
        _fail("MISSING_MEDIA", f"document {str(path)!r} does not exist")
    root = path.resolve().parent
    try:
        raw = json.loads(path.read_text(encoding="utf-8"),
                         object_pairs_hook=_object_without_duplicate_keys,
                         parse_constant=_reject_nonfinite_constant,
                         parse_float=_parse_finite_float)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        _fail("INVALID_SCHEMA", f"cannot read document JSON: {exc}")
    if not isinstance(raw, dict):
        _fail("INVALID_SCHEMA", "document must be a JSON object")
    try:
        document = parse_document(raw)
    except RenderError:
        raise
    except ValueError as exc:
        code = getattr(exc, "code", "INVALID_SCHEMA")
        _fail(code if code in _KNOWN_CODES else "INVALID_SCHEMA", str(exc))
    diags = identity_diagnostics(document)
    if diags:
        first = diags[0]
        _fail(first.code, f"{first.path}: {first.remedy}")
    clock = _wrap_clock_errors(lambda: TimelineClock.from_wire(raw["clock"]))
    index = build_index(document)
    film_duration = raw["film"]["duration"]
    duration_frames = _wrap_clock_errors(
        lambda: boundary(clock.native(film_duration, "picture")))
    if frame_range is None:
        start, end = 0, duration_frames
    else:
        start, end = frame_range
        if type(start) is not int or type(end) is not int:
            _fail("INVALID_RANGE", "range bounds must be integers")
    if start < 0 or end <= start or end > duration_frames:
        _fail("INVALID_RANGE",
              f"range {start}..{end} is outside the film [0, {duration_frames})")
    samples_per_frame = Fraction(clock.sample_rate, 1) / clock.fps
    sample_start = boundary(Fraction(start) * samples_per_frame)
    sample_end = boundary(Fraction(end) * samples_per_frame)

    raw_definitions = {(d["id"], d["revision"]): d for d in raw["definitions"]}
    cache = {}

    def load_member(resolution, key):
        cache_key = (resolution.definition, resolution.revision, resolution.member)
        if cache_key in cache:
            return cache[cache_key]
        member = index.member(*cache_key)
        if member is None:
            _fail("UNRESOLVED", f"{key}: selected member does not exist")
        file_path = _member_path(root, member, key)
        data = file_path.read_bytes()
        actual = "sha256:" + hashlib.sha256(data).hexdigest()
        if actual != member.digest:
            _fail("DIGEST_MISMATCH",
                  f"{key}: member bytes digest {actual} != recorded {member.digest}")
        if member.family == "picture":
            extent = _integer_extent(member, key)
            width, height, frames = read_ppm_frames(data)
            if len(frames) != extent:
                _fail("INVALID_MEDIA",
                      f"{key}: PPM holds {len(frames)} frames, member declares {extent}")
            loaded = ("picture", (width, height), frames)
        else:
            extent = _integer_extent(member, key)
            rate, samples = read_pcm_wav(data)
            if rate != clock.sample_rate or member.sample_rate != clock.sample_rate:
                _fail("INVALID_MEDIA",
                      f"{key}: WAV rate {rate} != clock rate {clock.sample_rate}")
            if len(samples) != extent * 2:
                _fail("INVALID_MEDIA",
                      f"{key}: WAV holds {len(samples) // 2} samples, member declares {extent}")
            loaded = ("audio", rate, samples)
        cache[cache_key] = loaded
        return loaded

    picture_out = [None] * (end - start)
    picture_dims = None
    audio_mix = [0] * max(0, (sample_end - sample_start) * 2)
    _check_producer_claims([raw, raw.get("film", {})], "document")

    # Loss notices for teimlein.compose facts in the rendered range.
    # Presence (and envelope field names) only: values are never
    # interpreted, so rendering is unchanged (Section 10.2).
    loss_notices = []
    _loss_seen = set()

    def _note_compose(path, owner):
        if path in _loss_seen or not isinstance(owner, dict):
            return
        extensions = owner.get("extensions")
        if not isinstance(extensions, dict) \
                or "teimlein.compose" not in extensions:
            return
        _loss_seen.add(path)
        value = extensions["teimlein.compose"]
        fields = sorted(value) if isinstance(value, dict) else []
        loss_notices.append({
            "path": path,
            "feature": "teimlein.compose",
            "class": "export-only",
            "fields": fields,
            "note": "ignored by the reference renderer; extension "
                    "values are not interpreted (Section 10.2)",
        })

    _note_compose("film/extensions/teimlein.compose", raw.get("film", {}))

    for track_index, (raw_track, track) in enumerate(
            zip(raw["film"]["tracks"], document.film.tracks)):
        family = track.family
        placements = _wrap_clock_errors(
            lambda rt=raw_track: clock.track(rt, film_duration))
        request_lo, request_hi = (start, end) if family == "picture" \
            else (sample_start, sample_end)
        if any(placement.kind == "use" and placement.status == "output"
               and placement.parent.boundaries()[0] < request_hi
               and request_lo < placement.parent.boundaries()[1]
               for placement in placements):
            _note_compose(
                f"film/tracks[{track_index}]/extensions/teimlein.compose",
                raw_track)
        for placement in placements:
            if placement.kind != "use" or placement.status != "output":
                continue
            lo, hi = placement.parent.boundaries()
            if hi <= request_lo or lo >= request_hi:
                continue
            path_name = f"{document.film.id}/{track.id}/{placement.item_id}"
            identity_placement = index.placement(path_name)
            if identity_placement is None:
                _fail("MISSING_MEDIA", f"{path_name}: placement not indexed")
            resolution = resolve_identity(index, identity_placement)
            if resolution.status != "resolved":
                _fail(resolution.code or "UNRESOLVED",
                      f"{path_name}: placement is unresolved")
            definition = index.definition_revision(
                resolution.definition, resolution.revision)
            raw_definition = raw_definitions.get(
                (resolution.definition, resolution.revision))
            if definition is None or raw_definition is None:
                _fail("UNRESOLVED", f"{path_name}: selected revision does not exist")
            raw_member = next(
                (m for m in raw_definition["members"]
                 if m["id"] == resolution.member), None)
            if raw_member is None:
                _fail("UNRESOLVED", f"{path_name}: selected member does not exist")
            extent_wire = raw_member["frames"] if family == "picture" \
                else raw_member["samples"]
            composition = _wrap_clock_errors(
                lambda p=placement, rd=raw_definition, ew=extent_wire:
                clock.compose(p, rd["body"], ew))
            raw_use = raw_use_index = None
            for item_index, item in enumerate(raw_track["items"]):
                if item["item_id"] == placement.item_id:
                    raw_use, raw_use_index = item, item_index
                    break
            _note_compose(
                f"film/tracks[{track_index}]/items[{raw_use_index}]"
                "/extensions/teimlein.compose", raw_use)
            _note_compose(
                f"definitions/{resolution.definition}@{resolution.revision}"
                "/extensions/teimlein.compose", raw_definition)
            _check_producer_claims(
                [raw_track, raw_use, raw_definition], path_name)
            use_gain = _gain(identity_placement.use.effects, family, path_name)
            _kind, media_info, media = load_member(resolution, path_name)
            clips = {item.item_id: item for item in definition.body.items
                     if item.kind == "clip"}
            raw_clips = {item["item_id"]: item
                         for item in raw_definition["body"]["items"]}
            raw_clip_index = {item["item_id"]: index for index, item
                              in enumerate(raw_definition["body"]["items"])}
            for segment in composition.segments:
                if not segment.output:
                    continue
                seg_lo, seg_hi = segment.parent.boundaries()
                inter_lo = max(seg_lo, request_lo)
                inter_hi = min(seg_hi, request_hi)
                if inter_hi <= inter_lo:
                    continue
                _note_compose(
                    f"definitions/{resolution.definition}@"
                    f"{resolution.revision}/body/items"
                    f"[{raw_clip_index.get(segment.clip_id)}]"
                    "/extensions/teimlein.compose",
                    raw_clips.get(segment.clip_id))
                _check_producer_claims(
                    [raw_clips.get(segment.clip_id)],
                    f"{path_name}/{segment.clip_id}")
                clip = clips.get(segment.clip_id)
                clip_gain = _gain(
                    clip.effects if clip is not None else ABSENT,
                    family, f"{path_name}/{segment.clip_id}")
                gain = use_gain * clip_gain
                if family == "picture":
                    if picture_dims is None:
                        picture_dims = media_info
                    elif picture_dims != media_info:
                        _fail("INVALID_MEDIA",
                              f"{path_name}: picture sizes differ across members")
                    for position, source in _segment_sources(
                            segment, inter_lo, inter_hi):
                        if source < 0 or source >= len(media):
                            _fail("RANGE_EXCEEDS_MEMBER",
                                  f"{path_name}: source frame {source} outside member")
                        picture_out[position - start] = media[source]
                else:
                    for position, source in _segment_sources(
                            segment, inter_lo, inter_hi):
                        if source < 0 or source * 2 + 1 >= len(media):
                            _fail("RANGE_EXCEEDS_MEMBER",
                                  f"{path_name}: source sample {source} outside member")
                        left = media[source * 2]
                        right = media[source * 2 + 1]
                        if gain != 1:
                            left = int(left * gain)
                            right = int(right * gain)
                        offset = (position - sample_start) * 2
                        audio_mix[offset] += left
                        audio_mix[offset + 1] += right

    if picture_dims is None:
        picture_dims = _fallback_picture_dims(document, root)
    width, height = picture_dims if picture_dims is not None else (1, 1)
    black = bytes(width * height * 3)
    frames = [frame if frame is not None else black for frame in picture_out]
    clipped = [max(-32768, min(32767, value)) for value in audio_mix]

    out_path.mkdir(parents=True, exist_ok=True)
    written = []
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    for offset, frame in enumerate(frames):
        frame_path = out_path / f"frame_{start + offset:06d}.ppm"
        frame_path.write_bytes(header + frame)
        written.append(frame_path)
    audio_path = out_path / "audio.wav"
    with wave.open(str(audio_path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(clock.sample_rate)
        wav.writeframes(struct.pack(f"<{len(clipped)}h", *clipped))
    return {
        "frames": written,
        "audio": audio_path,
        "range": (start, end),
        "width": width,
        "height": height,
        "sample_rate": clock.sample_rate,
        "samples_per_channel": sample_end - sample_start,
        "loss_notices": loss_notices,
        "loss_report": list(loss_notices),
    }


def main(argv=None):
    """CLI entry point: ``render PATH [--range START..END] [--out DIR]``."""
    parser = argparse.ArgumentParser(
        prog="open-timeline render",
        description="Render a portable-subset document to PPM frames and WAV.")
    parser.add_argument("path", help="document .json path")
    parser.add_argument("--range", dest="range", default=None,
                        metavar="START..END",
                        help="half-open film-frame range (default: whole film)")
    parser.add_argument("--out", dest="out", default="out",
                        help="output directory (default: out)")
    args = parser.parse_args(argv)
    try:
        frame_range = parse_range(args.range) if args.range is not None else None
        summary = render_document(args.path, args.out, frame_range)
    except RenderError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"INVALID_SCHEMA: {exc}", file=sys.stderr)
        return 1
    for notice in summary.get("loss_notices", []):
        fields = ", ".join(notice.get("fields") or []) or "none"
        print(f"loss: {notice['path']} {notice['feature']} ignored by "
              f"renderer (fields: {fields}); {notice['note']}",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
