"""Explicit producer adapters: the separately called execution path (OCD-10c).

Run a producer only by calling :func:`execute_producer` deliberately,
with a validated document, a placement, an :class:`Admission` the
caller constructs (an allow-list of producer IDs to implementation
paths), and an output directory. Nothing in this module runs at
import, and parsing, formatting, validation, inspection, and the
existing render path never call it: they keep refusing required
producer claims through ``open_timeline.producers`` exactly as before.
:func:`open_timeline.producers.invoke_producer` still always refuses
with ``EXECUTION_DENIED``; this module is the new, separate, explicit
path the card asks for, and without admission it refuses identically.

Wire shape (this freeze's adapter shape, not a contract freeze):

- Request (JSON on the producer subprocess stdin, strict):
  ``{schema_version, producer, placement, geometry{width,height},
  alpha, audio, access, times[], controls, slot_inputs,
  audio_request}``. ``times`` are exact rational wires in frames
  (``{num, den, unit}``); ``controls`` are the declaration defaults
  with the caller's named overrides applied on top; ``slot_inputs``
  maps a declared input slot name to ``{family:"picture", width,
  height, frames}`` (RGB pixel lists) or ``{family:"audio",
  sample_rate, samples}`` (stereo int16 pairs);
  ``audio_request`` is ``{sample_rate, samples_per_frame}`` or null.
- Response (one strict JSON object on stdout): ``{schema_version,
  producer, frames[], audio}`` where each frame is ``{time, width,
  height, channels, pixels}`` in the requested order and ``audio`` is
  ``{sample_rate, samples_per_frame, segments[]}`` (one segment per
  requested time, each starting at ``time * samples_per_frame``
  samples) or null when audio was not requested. Duplicate keys and
  non-finite numbers are rejected on the way in and out.

Execution: ``python3`` for ``.py`` implementations, ``node`` for
``.mjs``, environment containing only ``PATH``, a timeout, working
directory a fresh staging directory, no network use by construction
(adapters pass no network configuration and the example producers use
none; this is not an operating-system sandbox, so admission remains a
deliberate trust decision). The producer starts in its own session
(``start_new_session=True``); on timeout, on exceeding the output
byte bound, and after a normal exit of the direct child the whole
process group is killed (``os.killpg``), so a grandchild the producer
spawned does not survive a successful run. The leader's exit is
detected without reaping it where the platform allows
(``os.waitid`` with ``WNOWAIT``), the group is killed while the
zombie leader still pins its pgid, the leader is only then reaped
with ``wait()``, and group emptiness is polled for about 2 s (see
``_leader_exited`` for the portable fallback). Stdout and stderr
are streamed in bounded chunks and counted against
``_MAX_OUTPUT_BYTES`` as they arrive: bytes beyond the bound are
discarded, never buffered, and the run fails as oversized instead of
waiting for the producer to finish. Output frames are validated in
memory before anything is written, then written as numbered
``frame_NNNNNN.ppm`` (opaque) or ``frame_NNNNNN.pam`` (alpha) files
plus ``audio.wav`` when audio was requested, into an output directory
that must be absent or empty (the renderer's rule).

Diagnostics are Section 11 objects (``stage``, ``code``, ``path``,
``expected``, ``actual``, ``remedy``; no absolute host paths). Codes
come from the Section 11.2 catalogue, with two render precedents from
``open_timeline.render`` for states the catalogue does not name:
``OUTPUT_EXISTS`` and ``INVALID_MEDIA`` (producer process failure).
Wrong output geometry (dimensions, frame count, or channel count) is
``INVALID_RANGE``; a missing implementation file or interpreter is
``MISSING_MEDIA``; malformed or non-strict producer JSON is
``INVALID_SCHEMA``; sequence-only output asked for direct or
out-of-order access is ``UNSUPPORTED_SEEK`` via the shared
``producers.claim_diagnostics`` check.

Decisions
---------
- Admission entries (OCD-10d freeze conditions, Section 9.2): an
  admitted path must be absolute, or be resolved against an explicit
  per-entry ``root``. A bare relative path with no root is refused
  before anything launches; it is never silently resolved against
  the process working directory. With a root, the resolved
  (symlink-followed) implementation path must lie inside the
  resolved root, so a symlink escaping the root is refused while a
  symlink staying inside it is admitted. An optional pinned
  ``sha256`` (bare 64-hex or ``sha256:``-prefixed, normalised to
  bare lowercase hex) is verified against the file bytes before
  execution. Shape errors in the admission object itself keep the
  existing ``INVALID_RANGE`` construction failures; a refused
  resolution, escape, or digest mismatch at execution time is
  ``EXECUTION_DENIED`` at path ``admission`` (Section 9.2: denial
  launches nothing and writes nothing), distinct from the absent-
  admission refusal, which keeps the exact
  ``producers.invoke_producer`` diagnostic.
- Legacy entries stay valid: a plain string/Path value means an
  absolute path with no root and no pin. ``Admission.allow`` gains
  keyword-only ``root`` and ``sha256``; a mapping entry may instead
  be ``{"path": ..., "root": ..., "sha256": ...}`` (``digest``
  accepted as an alias for ``sha256``).
- Timeout, overflow, and a normal exit kill the whole process
  group, not only the producer process. The leader's exit is
  detected without reaping it (``os.waitid`` with ``WNOWAIT`` where
  available; the documented ``poll()`` fallback in
  ``_leader_exited`` otherwise), the group is killed before
  ``wait()`` reaps the leader so its pgid cannot be recycled into
  an unrelated group first, and emptiness is then polled with
  ``os.killpg(pgid, 0)`` for about 2 s. A producer that exits while
  a group grandchild still holds its stdout pipe therefore reports
  the timeout, because the response stream never ended within the
  bound. For a pinned entry the digest is verified on the admitted
  path (fail fast), then the admitted file is copied into a private
  temporary directory (mode ``0o700``, file ``0o500``), the copy is
  hashed and verified against the pin, and the copy is executed:
  swapping the original after staging cannot change what runs, and
  swapping it between the first check and staging is refused. A
  pinned producer therefore runs as a single staged file. This is
  a pin check, not a sandbox, and a deliberate-swap race by a writer
  already trusted with the admitted tree remains admitted trust.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time
import wave
from fractions import Fraction
from pathlib import Path

from . import producers
from .identity import InvalidSchemaError, Rational

__all__ = [
    "AdapterError",
    "Admission",
    "execute_producer",
    "composite_over",
    "compare_frames_at_times",
    "flattening_report",
]

_STAGES = {
    "EXECUTION_DENIED": "operation",
    "INVALID_RANGE": "operation",
    "INVALID_SCHEMA": "structure",
    "INVALID_TIME": "time",
    "MISSING_MEDIA": "operation",
    "OUTPUT_EXISTS": "operation",
    "UNSUPPORTED_PRODUCER": "capability",
    "UNSUPPORTED_SEEK": "capability",
    "INVALID_MEDIA": "operation",
}

_MAX_OUTPUT_BYTES = 64 * 1024 * 1024
_ACCESS_KINDS = producers.ACCESS_KINDS


def _diag(code, path, expected, actual, remedy):
    return {
        "stage": _STAGES.get(code, "operation"),
        "code": code,
        "path": path,
        "expected": copy.deepcopy(expected),
        "actual": copy.deepcopy(actual),
        "remedy": remedy,
    }


class AdapterError(producers.ProducerCapabilityError):
    """An adapter failure carrying one Section 11 diagnostic."""


def _fail(code, path, expected, actual, remedy):
    raise AdapterError(_diag(code, path, expected, actual, remedy))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _wire(amount, unit):
    amount = Fraction(amount)
    return {"num": str(amount.numerator), "den": str(amount.denominator),
            "unit": unit}


def _wire_fraction(value, units, path, code="INVALID_SCHEMA"):
    try:
        return Rational.from_wire(value, path, set(units)).value
    except (InvalidSchemaError, ValueError, TypeError, KeyError) as exc:
        _fail(code, path, f"a rational wire object in {sorted(units)}",
              "malformed rational wire object",
              "correct the operation fields")
        raise AssertionError from exc  # pragma: no cover


def _denied(producer_id):
    """The exact refusal ``producers.invoke_producer`` raises."""
    return AdapterError(_diag(
        "EXECUTION_DENIED", f"extensions/{producers.PRODUCER_EXTENSION_KEY}",
        "explicitly admitted producer execution", producer_id,
        "admit explicitly or do not invoke"))


def _normalise_sha256(value, producer_id):
    """Normalised bare lowercase hex pin, or an admission shape failure."""
    if value is None:
        return None
    text = value if isinstance(value, str) else None
    if text is not None and text.startswith("sha256:"):
        text = text[len("sha256:"):]
    if text is None or len(text) != 64 \
            or any(c not in "0123456789abcdefABCDEF" for c in text):
        _fail("INVALID_RANGE", "admission",
              "a sha256 pin of 64 hexadecimal digits", value,
              "correct the operation fields")
    return text.lower()


def _admission_entry(value, producer_id):
    """(path, root, pinned sha256) for one mapping value."""
    if isinstance(value, dict):
        unknown = set(value) - {"path", "root", "sha256", "digest"}
        if unknown or "path" not in value:
            _fail("INVALID_RANGE", "admission",
                  "an entry {path, root?, sha256?}", value,
                  "correct the operation fields")
        path = value["path"]
        root = value.get("root")
        pins = [v for k, v in value.items() if k in ("sha256", "digest")]
        pinned = None
        for pin in pins:
            normalised = _normalise_sha256(pin, producer_id)
            if pinned is not None and normalised != pinned:
                _fail("INVALID_RANGE", "admission",
                      "one sha256 pin per producer ID", value,
                      "correct the operation fields")
            pinned = normalised
    else:
        path, root, pinned = value, None, None
    if not isinstance(path, (str, Path)) or not str(path):
        _fail("INVALID_RANGE", "admission",
              "a non-empty implementation path", path,
              "correct the operation fields")
    if root is not None and (not isinstance(root, (str, Path))
                              or not str(root)):
        _fail("INVALID_RANGE", "admission",
              "a non-empty admitted root", root,
              "correct the operation fields")
    return Path(path), (Path(root) if root is not None else None), pinned


class Admission:
    """An allow-list of producer IDs to implementation paths.

    Constructed deliberately by the caller, never derived from the
    document: ``Admission({"example.plain": "path/plain.py"})`` or
    ``Admission.allow("example.plain", "path/plain.py")``. A producer
    whose ID is absent, or whose admitted path is not the path this
    object maps it to, is refused before anything launches.

    Each entry is a plain path (absolute, no root, no pin) or an
    object ``{"path": ..., "root": ..., "sha256": ...}``; ``root``
    resolves a relative path and bounds the symlink-followed target,
    and ``sha256`` (or its alias ``digest``) pins the file bytes.
    ``allow`` takes the same ``root``/``sha256`` as keywords.
    """

    def __init__(self, entries=None):
        if entries is None:
            pairs = ()
        elif isinstance(entries, dict):
            pairs = tuple(entries.items())
        elif isinstance(entries, (list, tuple)):
            pairs = tuple(entries)
        else:
            _fail("INVALID_RANGE", "admission",
                  "a mapping of producer IDs to paths", entries,
                  "correct the operation fields")
        mapping, roots, pins = {}, {}, {}
        for pair in pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                _fail("INVALID_RANGE", "admission",
                      "producer ID and path pairs", pair,
                      "correct the operation fields")
            producer_id, value = pair
            if not isinstance(producer_id, str) or not producer_id:
                _fail("INVALID_RANGE", "admission/producer",
                      "a non-empty producer ID", producer_id,
                      "correct the operation fields")
            if producer_id in mapping:
                _fail("INVALID_RANGE", "admission",
                      "one path per producer ID", producer_id,
                      "correct the operation fields")
            path, root, pinned = _admission_entry(value, producer_id)
            mapping[producer_id] = path
            roots[producer_id] = root
            pins[producer_id] = pinned
        self._entries = mapping
        self._roots = roots
        self._sha256 = pins

    @classmethod
    def allow(cls, producer_id, path, *, root=None, sha256=None):
        """An admission admitting exactly one producer implementation.

        ``root`` admits a relative ``path`` under that root (and
        refuses a symlink-followed target outside it); ``sha256``
        pins the implementation bytes before execution.
        """
        entry = {"path": path}
        if root is not None:
            entry["root"] = root
        if sha256 is not None:
            entry["sha256"] = sha256
        return cls({producer_id: entry})

    @property
    def entries(self):
        return dict(self._entries)

    def path_for(self, producer_id):
        return self._entries.get(producer_id)

    def root_for(self, producer_id):
        return self._roots.get(producer_id)

    def sha256_for(self, producer_id):
        return self._sha256.get(producer_id)

    def entry_for(self, producer_id):
        if producer_id not in self._entries:
            return None
        return {"path": self._entries[producer_id],
                "root": self._roots.get(producer_id),
                "sha256": self._sha256.get(producer_id)}

    def __contains__(self, producer_id):
        return producer_id in self._entries

    def __repr__(self):
        return f"Admission({self._entries!r})"


def _resolve_admitted(raw_path, root):
    """Absolute-or-root admission resolution; refusals launch nothing."""
    raw = Path(raw_path).expanduser()
    if root is not None:
        root_path = Path(root).expanduser()
        if not root_path.is_absolute():
            root_path = Path.cwd() / root_path
        candidate = raw if raw.is_absolute() else root_path / raw
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root_path.resolve()):
            _fail("EXECUTION_DENIED", "admission",
                  "an implementation path inside the admitted root",
                  resolved.name, "admit explicitly or do not invoke")
        return resolved
    if not raw.is_absolute():
        _fail("EXECUTION_DENIED", "admission",
              "an absolute implementation path or an explicit "
              "admitted root",
              str(raw), "admit explicitly or do not invoke")
    return raw.resolve()


def _verify_pin(resolved, pinned):
    if pinned is None:
        return
    digest = hashlib.sha256()
    try:
        with open(resolved, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        _fail("MISSING_MEDIA", "admission",
              "an existing producer implementation file", resolved.name,
              "retarget to an existing placement")
    actual = digest.hexdigest()
    if actual != pinned:
        _fail("EXECUTION_DENIED", "admission", f"sha256:{pinned}",
              f"sha256:{actual}", "admit explicitly or do not invoke")


def _stage_verified_copy(resolved, pinned):
    """Copy ``resolved`` into a private directory and verify the copy.

    Returns ``(temporary_directory, staged_path)``; the caller owns
    cleanup of the directory. The directory is mode ``0o700`` and
    the copy ``0o500``, and the pin is checked against the copy, so
    swapping the original after staging cannot change the bytes
    that launch. This is the seam between verification and launch.
    """
    staged_dir = tempfile.TemporaryDirectory(
        prefix="producer-adapter-verified-")
    try:
        os.chmod(staged_dir.name, 0o700)
        staged = Path(staged_dir.name) / resolved.name
        with open(resolved, "rb") as source:
            handle = os.open(staged,
                             os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(handle, "wb") as target:
                shutil.copyfileobj(source, target, 1024 * 1024)
        os.chmod(staged, 0o500)
        _verify_pin(staged, pinned)
    except AdapterError:
        staged_dir.cleanup()
        raise
    except OSError:
        staged_dir.cleanup()
        _fail("MISSING_MEDIA", "admission",
              "an existing producer implementation file", resolved.name,
              "retarget to an existing placement")
    return staged_dir, staged


def _find_use(document, placement):
    if not isinstance(placement, str) or not placement:
        _fail("INVALID_RANGE", "placement", "a placement path", placement,
              "correct the operation fields")
    parts = placement.split("/")
    if len(parts) != 3 or any(not part for part in parts):
        _fail("INVALID_RANGE", "placement",
              "a film/track/item placement path", placement,
              "correct the operation fields")
    film = document.get("film") if isinstance(document, dict) else None
    tracks = film.get("tracks") if isinstance(film, dict) else None
    if isinstance(tracks, list):
        for track in tracks:
            if not isinstance(track, dict) \
                    or track.get("id") != parts[1]:
                continue
            for item in track.get("items") or ():
                if isinstance(item, dict) \
                        and item.get("item_id") == parts[2] \
                        and isinstance(film, dict) \
                        and film.get("id") == parts[0] \
                        and item.get("kind") == "use":
                    return film, track, item
    _fail("MISSING_MEDIA", "placement", "an existing placement", placement,
          "retarget to an existing placement")


def _claim_at(document, film, track, use):
    candidates = [use]
    definition_id = use.get("definition") if isinstance(use, dict) else None
    for definition in document.get("definitions") or ():
        if isinstance(definition, dict) \
                and definition.get("id") == definition_id:
            candidates.append(definition)
            break
    candidates.extend([track, film])
    for node in candidates:
        extensions = node.get("extensions") if isinstance(node, dict) else None
        if isinstance(extensions, dict) \
                and producers.PRODUCER_EXTENSION_KEY in extensions:
            return extensions[producers.PRODUCER_EXTENSION_KEY]
    return None


def _clock(document):
    fps, sample_rate = Fraction(24), 48000
    clock = document.get("clock") if isinstance(document, dict) else None
    if isinstance(clock, dict):
        if "fps" in clock:
            fps = _wire_fraction(clock["fps"], ("frames_per_second",),
                                 "clock/fps")
            if fps <= 0:
                _fail("INVALID_TIME", "clock/fps", "a positive frame rate",
                      _wire(fps, "frames_per_second"),
                      "correct the named time field")
        if "sample_rate" in clock:
            if not _is_int(clock["sample_rate"]) or clock["sample_rate"] <= 0:
                _fail("INVALID_SCHEMA", "clock/sample_rate",
                      "a positive integer sample rate",
                      clock["sample_rate"], "fix the named field")
            sample_rate = clock["sample_rate"]
    return fps, sample_rate


def _normalise_times(values, decl=None, fps=Fraction(24)):
    """Exact local times as Fractions; derive from the declaration if absent."""
    if values is None:
        request = decl.time_request if decl is not None else None
        if not isinstance(request, dict) or "duration" not in request:
            return [Fraction(0)]
        start, count = Fraction(0), None
        if "start" in request:
            raw = _wire_fraction(request["start"],
                                 ("frames", "seconds"), "time_request/start",
                                 code="INVALID_TIME")
            start = raw * fps if request["start"].get("unit") == "seconds" else raw
        raw_duration = _wire_fraction(
            request["duration"], ("frames", "seconds"),
            "time_request/duration", code="INVALID_TIME")
        duration = raw_duration * fps \
            if request["duration"].get("unit") == "seconds" else raw_duration
        if duration.denominator != 1 or duration < 1 or duration > 10000:
            _fail("INVALID_TIME", "time_request/duration",
                  "a positive whole frame count",
                  _wire(duration, "frames"), "correct the named time field")
        count = duration.numerator
        return [start + offset for offset in range(count)]
    if isinstance(values, (int, Fraction)) and not isinstance(values, bool):
        values = [values]
    elif isinstance(values, dict):
        values = [values]
    if not isinstance(values, (list, tuple)) or not values:
        _fail("INVALID_RANGE", "request/times",
              "a non-empty list of local times", values,
              "correct the operation fields")
    times = []
    for index, value in enumerate(values):
        path = f"request/times[{index}]"
        if isinstance(value, bool) or isinstance(value, float):
            _fail("INVALID_TIME", path, "an exact rational local time",
                  value, "correct the named time field")
        elif _is_int(value) or isinstance(value, Fraction):
            amount = Fraction(value)
        elif isinstance(value, dict):
            amount = _wire_fraction(value, ("frames",), path,
                                    code="INVALID_TIME")
        else:
            _fail("INVALID_TIME", path, "an exact rational local time",
                  value, "correct the named time field")
        if amount < 0:
            _fail("INVALID_TIME", path, "a nonnegative local time",
                  _wire(amount, "frames"), "correct the named time field")
        times.append(amount)
    return times


def _normalise_geometry(geometry, slot_inputs):
    if geometry is None:
        for slot in slot_inputs.values():
            if slot.get("family") == "picture":
                return {"width": slot["width"], "height": slot["height"]}
        _fail("INVALID_RANGE", "request/geometry",
              "a picture geometry or a picture slot input", None,
              "correct the operation fields")
    if isinstance(geometry, dict):
        width, height = geometry.get("width"), geometry.get("height")
    elif isinstance(geometry, (list, tuple)) and len(geometry) == 2:
        width, height = geometry
    else:
        _fail("INVALID_RANGE", "request/geometry",
              "{width, height} or [width, height]", geometry,
              "correct the operation fields")
    if not _is_int(width) or not _is_int(height) or width <= 0 or height <= 0:
        _fail("INVALID_RANGE", "request/geometry",
              "positive integer width and height",
              {"width": width, "height": height},
              "correct the operation fields")
    return {"width": width, "height": height}


def _check_pixel(pixel, path, channels):
    if not isinstance(pixel, (list, tuple)) or len(pixel) != channels:
        _fail("INVALID_RANGE", path, f"{channels} integer channels", pixel,
              "correct the operation fields")
    limits = (0, 255) if channels in (3, 4) else (-32768, 32767)
    for channel in pixel:
        if not _is_int(channel) or not limits[0] <= channel <= limits[1]:
            _fail("INVALID_RANGE", path,
                  f"integer channels in [{limits[0]}, {limits[1]}]",
                  pixel, "correct the operation fields")
    return [int(channel) for channel in pixel]


def _normalise_slots(slot_inputs, sample_rate):
    """Validate caller slot inputs and return the request-side form."""
    if slot_inputs is None:
        return {}
    if not isinstance(slot_inputs, dict):
        _fail("INVALID_RANGE", "request/slot_inputs",
              "an object keyed by input slot name", slot_inputs,
              "correct the operation fields")
    normalised = {}
    for name, slot in slot_inputs.items():
        path = f"request/slot_inputs/{name}"
        if not isinstance(name, str) or not name or not isinstance(slot, dict):
            _fail("INVALID_RANGE", path, "a named slot input object", slot,
                  "correct the operation fields")
        family = slot.get("family")
        if family is None and "frames" in slot:
            family = "picture"
        if family is None and "samples" in slot:
            family = "audio"
        if family == "picture":
            unknown = set(slot) - {"family", "width", "height", "frames"}
            if unknown:
                _fail("INVALID_RANGE", path, "picture slot fields",
                      sorted(unknown), "correct the operation fields")
            width, height = slot.get("width"), slot.get("height")
            frames = slot.get("frames")
            if not _is_int(width) or not _is_int(height) \
                    or width <= 0 or height <= 0 \
                    or not isinstance(frames, (list, tuple)) or not frames:
                _fail("INVALID_RANGE", path,
                      "positive width/height and a non-empty frames list",
                      {"width": width, "height": height, "frames": frames},
                      "correct the operation fields")
            checked = []
            for index, frame in enumerate(frames):
                if not isinstance(frame, (list, tuple)) \
                        or len(frame) != width * height:
                    _fail("INVALID_RANGE", f"{path}/frames[{index}]",
                          f"{width * height} pixels", frame,
                          "correct the operation fields")
                checked.append([_check_pixel(pixel,
                                              f"{path}/frames[{index}]", 3)
                                for pixel in frame])
            normalised[name] = {"family": "picture", "width": width,
                                "height": height, "frames": checked}
        elif family == "audio":
            unknown = set(slot) - {"family", "sample_rate", "samples"}
            if unknown:
                _fail("INVALID_RANGE", path, "audio slot fields",
                      sorted(unknown), "correct the operation fields")
            rate, samples = slot.get("sample_rate"), slot.get("samples")
            if not _is_int(rate) or rate != sample_rate \
                    or not isinstance(samples, (list, tuple)) or not samples:
                _fail("INVALID_RANGE", path,
                      f"sample_rate {sample_rate} and non-empty samples",
                      {"sample_rate": rate, "samples": samples},
                      "correct the operation fields")
            normalised[name] = {
                "family": "audio", "sample_rate": rate,
                "samples": [_check_pixel(sample, f"{path}/samples[{i}]", 2)
                            for i, sample in enumerate(samples)]}
        else:
            _fail("INVALID_RANGE", path, "picture or audio slot input",
                  family, "correct the operation fields")
    return normalised


def _strict_loads(text):
    def no_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    def no_nonfinite(token):
        raise ValueError(f"non-finite JSON number {token!r}")

    def finite_float(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {token!r}")
        return value

    return json.loads(text, object_pairs_hook=no_duplicates,
                      parse_constant=no_nonfinite, parse_float=finite_float)


def _check_pixel_values(pixel, path, channels):
    if not isinstance(pixel, list) or len(pixel) != channels:
        _fail("INVALID_RANGE", path, f"{channels} integer channels", pixel,
              "correct the operation fields")
    low, high = (0, 255) if channels in (3, 4) else (-32768, 32767)
    if any(not _is_int(c) or not low <= c <= high for c in pixel):
        _fail("INVALID_RANGE", path,
              f"integer channels in [{low}, {high}]", pixel,
              "correct the operation fields")
    return list(pixel)


def _validate_response(payload, producer_id, times, geometry, alpha,
                       audio, sample_rate, samples_per_frame):
    path = "producer-output"
    if not isinstance(payload, dict):
        _fail("INVALID_SCHEMA", path, "a JSON object", payload,
              "fix the named field")
    allowed = {"schema_version", "producer", "frames", "audio"}
    if set(payload) - allowed or not {"schema_version", "producer",
                                      "frames"} <= set(payload):
        _fail("INVALID_SCHEMA", path,
              "exactly {schema_version, producer, frames, audio?}",
              sorted(payload), "fix the named field")
    if payload["schema_version"] != 0 or isinstance(
            payload["schema_version"], bool):
        _fail("INVALID_SCHEMA", f"{path}/schema_version", 0,
              payload["schema_version"], "fix the named field")
    if payload["producer"] != producer_id:
        _fail("INVALID_SCHEMA", f"{path}/producer", producer_id,
              payload["producer"], "fix the named field")
    frames = payload["frames"]
    width, height = geometry["width"], geometry["height"]
    channels = 4 if alpha else 3
    if not isinstance(frames, list) or len(frames) != len(times):
        _fail("INVALID_RANGE", f"{path}/frames",
              f"{len(times)} frames, one per requested time", frames,
              "correct the operation fields")
    checked_frames = []
    for index, frame in enumerate(frames):
        fpath = f"{path}/frames[{index}]"
        if not isinstance(frame, dict) \
                or set(frame) != {"time", "width", "height", "channels",
                                  "pixels"}:
            _fail("INVALID_SCHEMA", fpath,
                  "{time, width, height, channels, pixels}", frame,
                  "fix the named field")
        moment = _wire_fraction(frame["time"], ("frames",), f"{fpath}/time")
        if moment != times[index]:
            _fail("INVALID_RANGE", f"{fpath}/time", _wire(times[index], "frames"),
                  frame["time"], "correct the operation fields")
        if frame["width"] != width or frame["height"] != height \
                or not _is_int(frame["width"]) or not _is_int(frame["height"]):
            _fail("INVALID_RANGE", fpath,
                  {"width": width, "height": height},
                  {"width": frame["width"], "height": frame["height"]},
                  "correct the operation fields")
        if frame["channels"] != channels:
            _fail("INVALID_RANGE", f"{fpath}/channels", channels,
                  frame["channels"], "correct the operation fields")
        pixels = frame["pixels"]
        if not isinstance(pixels, list) or len(pixels) != width * height:
            _fail("INVALID_RANGE", f"{fpath}/pixels",
                  f"{width * height} pixels", pixels,
                  "correct the operation fields")
        checked_frames.append({
            "index": index, "time": _wire(times[index], "frames"),
            "width": width, "height": height, "channels": channels,
            "pixels": [_check_pixel_values(p, f"{fpath}/pixels", channels)
                       for p in pixels]})
    payload_audio = payload.get("audio")
    checked_audio = []
    if audio:
        if not isinstance(payload_audio, dict) \
                or set(payload_audio) != {"sample_rate",
                                          "samples_per_frame", "segments"}:
            _fail("INVALID_SCHEMA", f"{path}/audio",
                  "{sample_rate, samples_per_frame, segments}", payload_audio,
                  "fix the named field")
        if payload_audio["sample_rate"] != sample_rate \
                or payload_audio["samples_per_frame"] != samples_per_frame:
            _fail("INVALID_RANGE", f"{path}/audio",
                  {"sample_rate": sample_rate,
                   "samples_per_frame": samples_per_frame},
                  {"sample_rate": payload_audio.get("sample_rate"),
                   "samples_per_frame": payload_audio.get("samples_per_frame")},
                  "correct the operation fields")
        segments = payload_audio["segments"]
        if not isinstance(segments, list) or len(segments) != len(times):
            _fail("INVALID_RANGE", f"{path}/audio/segments",
                  f"{len(times)} segments, one per requested time", segments,
                  "correct the operation fields")
        for index, segment in enumerate(segments):
            spath = f"{path}/audio/segments[{index}]"
            if not isinstance(segment, dict) \
                    or set(segment) != {"time", "start_sample", "samples"}:
                _fail("INVALID_SCHEMA", spath,
                      "{time, start_sample, samples}", segment,
                      "fix the named field")
            moment = _wire_fraction(segment["time"], ("frames",),
                                    f"{spath}/time")
            start = _wire_fraction(segment["start_sample"], ("samples",),
                                   f"{spath}/start_sample")
            expected_start = times[index] * samples_per_frame
            if moment != times[index] or start != expected_start:
                _fail("INVALID_RANGE", spath,
                      {"time": _wire(times[index], "frames"),
                       "start_sample": _wire(expected_start, "samples")},
                      {"time": segment["time"],
                       "start_sample": segment["start_sample"]},
                      "correct the operation fields")
            samples = segment["samples"]
            if not isinstance(samples, list) \
                    or len(samples) != samples_per_frame:
                _fail("INVALID_RANGE", f"{spath}/samples",
                      f"{samples_per_frame} samples", samples,
                      "correct the operation fields")
            checked_audio.append({
                "index": index, "time": _wire(times[index], "frames"),
                "start_sample": _wire(expected_start, "samples"),
                "samples": [_check_pixel_values(s, f"{spath}/samples", 2)
                            for s in samples]})
    elif payload_audio is not None:
        _fail("INVALID_SCHEMA", f"{path}/audio", None, payload_audio,
              "fix the named field")
    return checked_frames, checked_audio


def _write_outputs(out_path, frames, audio_segments, alpha, sample_rate):
    out_path.mkdir(parents=True, exist_ok=True)
    files = []
    for frame in frames:
        name = f"frame_{frame['index']:06d}.pam" if alpha \
            else f"frame_{frame['index']:06d}.ppm"
        if alpha:
            header = (f"P7\nWIDTH {frame['width']}\nHEIGHT {frame['height']}\n"
                      f"DEPTH 4\nMAXVAL 255\nTUPLTYPE RGB_ALPHA\nENDHDR\n")
        else:
            header = f"P6\n{frame['width']} {frame['height']}\n255\n"
        raster = bytes(channel for pixel in frame["pixels"]
                       for channel in pixel)
        (out_path / name).write_bytes(header.encode("ascii") + raster)
        files.append(name)
    if audio_segments:
        flat = [sample for segment in audio_segments
                for pair in segment["samples"] for sample in pair]
        with wave.open(str(out_path / "audio.wav"), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(_pack_samples(flat))
        files.append("audio.wav")
    return files


def _pack_samples(flat):
    return struct.pack(f"<{len(flat)}h", *flat) if flat else b""


def _kill_group(proc):
    """Kill the producer's whole process group (its session leader)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass


def _leader_exited(proc):
    """True once the leader exited, without reaping it where possible.

    Detection uses ``os.waitid(os.P_PID, proc.pid, os.WEXITED |
    os.WNOHANG | os.WNOWAIT)``: a non-None result with ``si_pid``
    nonzero means the leader exited, and ``WNOWAIT`` leaves the
    zombie in place, so its pid (and pgid) cannot be recycled until
    the caller kills the group and only then calls ``wait()``.
    Portable fallback: a platform without ``os.waitid``/``WNOWAIT``
    (or where ``waitid`` raises ``OSError``) detects exit with
    ``proc.poll()``, which does reap the leader; on those platforms
    the post-exit ``killpg`` keeps a residual recycled-pgid race
    that cannot be closed without a non-reaping wait.
    """
    if callable(getattr(os, "waitid", None)) and hasattr(os, "WNOWAIT") \
            and hasattr(os, "P_PID") and hasattr(os, "WEXITED") \
            and hasattr(os, "WNOHANG"):
        try:
            info = os.waitid(os.P_PID, proc.pid,
                             os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except OSError:
            return proc.poll() is not None
        return info is not None and info.si_pid != 0
    return proc.poll() is not None


def _wait_group_gone(pgid, timeout=2.0):
    """Poll until the process group is gone (bounded, about 2 s).

    ``os.killpg(pgid, 0)`` raises ``ProcessLookupError`` (ESRCH)
    once no member remains, which ends the poll. ``PermissionError``
    (EPERM) means the group exists but may not be signalled by this
    user, so it is tolerated and polling continues until the bound.
    Runs after the leader has been reaped and sends no delivery
    signal (0 only), so it cannot signal a recycled group.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        except OSError:
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(0.01)


def _run_bounded(command, request_bytes, env, staging, timeout):
    """Run one producer, streaming both pipes against the byte bound.

    Returns ``(returncode, stdout_bytes, overflow, timed_out)`` where
    ``overflow`` names the stream ("stdout" or "stderr") that first
    exceeded ``_MAX_OUTPUT_BYTES``. Bytes past the bound are counted
    and discarded, never buffered. On timeout, on overflow, and
    after a normal exit of the direct child the whole process group
    is killed (SIGKILL, tolerating an already-empty group), so a
    detached grandchild does not outlive a successful run. The
    leader's exit is peeked without reaping (``_leader_exited``), the
    group is killed before ``wait()`` reaps the leader, and group
    emptiness is polled afterwards for about 2 s
    (``_wait_group_gone``).
    """
    proc = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=env, cwd=staging,
        start_new_session=True)
    pgid = proc.pid
    counts = {"stdout": 0, "stderr": 0}
    chunks = {"stdout": [], "stderr": []}
    overflow = []
    lock = threading.Lock()

    def pump(stream, name):
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                with lock:
                    counts[name] += len(chunk)
                    if counts[name] > _MAX_OUTPUT_BYTES:
                        if not overflow:
                            overflow.append(name)
                    else:
                        chunks[name].append(chunk)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def feed():
        try:
            proc.stdin.write(request_bytes)
            proc.stdin.close()
        except (OSError, ValueError):
            pass

    readers = [
        threading.Thread(target=pump, args=(proc.stdout, "stdout"),
                         daemon=True),
        threading.Thread(target=pump, args=(proc.stderr, "stderr"),
                         daemon=True),
    ]
    writer = threading.Thread(target=feed, daemon=True)
    for thread in readers:
        thread.start()
    writer.start()
    deadline = time.monotonic() + float(timeout)
    timed_out = False
    while True:
        if overflow:
            break
        if _leader_exited(proc) \
                and not any(t.is_alive() for t in readers):
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break
        time.sleep(0.01)
    # Killed on every exit path, a normal exit included, before any
    # wait() reaps the leader: _leader_exited peeked with WNOWAIT, so
    # the zombie leader still holds its pid, its pgid cannot have
    # been recycled yet, and an already-empty group (ESRCH) is
    # tolerated inside _kill_group. The portable poll() fallback
    # documented on _leader_exited is the exception: there the
    # leader is already reaped and the residual recycled-pgid race
    # remains. The direct child's exit status is unaffected.
    _kill_group(proc)
    try:
        returncode = proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        # The leader is still unreaped (wait timed out), so this
        # second kill still targets the pinned pgid, not a recycle.
        _kill_group(proc)
        try:
            returncode = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            returncode = proc.poll()
    # The SIGKILL has been delivered and the leader reaped; poll the
    # (now signal-0-only) group until empty, bounded at about 2 s and
    # best effort: a killed grandchild that is a zombie still counts
    # as a member until its adoptive parent reaps it, and after the
    # bound the run returns without error.
    _wait_group_gone(pgid)
    for thread in readers:
        thread.join(timeout=2)
    writer.join(timeout=2)
    return returncode, b"".join(chunks["stdout"]), \
        (overflow[0] if overflow else None), timed_out


def execute_producer(document, placement, admission=None, output_dir=None,
                     *, controls=None, slot_inputs=None, local_times=None,
                     geometry=None, alpha=None, audio=None,
                     access="sequence", timeout=10.0):
    """Run one admitted producer for ``placement`` and write its output.

    ``document`` is the decoded editable view, ``placement`` a
    ``film/track/item`` path whose use (or its definition, track, or
    film) carries the ``vendor.producer`` declaration, ``admission``
    an :class:`Admission` built deliberately by the caller, and
    ``output_dir`` an absent or empty directory. ``controls`` are
    named overrides applied over the declaration defaults;
    ``slot_inputs`` supplies declared input slots; ``local_times``,
    ``geometry``, ``alpha``, and ``audio`` default from the
    declaration and the document clock when omitted. Returns a result
    dict describing the effective controls, frames, and audio
    segments. Raises :class:`AdapterError` with a Section 11
    diagnostic and no output written on any refusal.
    """
    if not isinstance(document, dict):
        _fail("INVALID_SCHEMA", "document", "a JSON object", document,
              "fix the named field")
    if output_dir is None:
        _fail("INVALID_RANGE", "output",
              "an absent or empty output directory", None,
              "correct the operation fields")
    out_path = Path(output_dir)
    film, track, use = _find_use(document, placement)
    claim = _claim_at(document, film, track, use)
    claim_path = f"extensions/{producers.PRODUCER_EXTENSION_KEY}"
    if claim is None:
        raise _denied(None)
    decl = producers.parse_declaration(claim)
    if decl.malformed:
        diags = producers.claim_diagnostics(claim, claim_path, access=access) \
            if access in _ACCESS_KINDS else ()
        if diags:
            raise AdapterError(copy.deepcopy(diags[0]))
        raise AdapterError(_diag(
            "UNSUPPORTED_PRODUCER", claim_path, "no required producer claim",
            claim, "strip the claim for a render claim"))
    producer_id = decl.producer_id
    if producer_id is None:
        raise _denied(None)
    if not isinstance(admission, Admission) \
            or admission.path_for(producer_id) is None:
        raise _denied(producer_id)
    admitted_path = admission.path_for(producer_id)
    resolved = _resolve_admitted(admitted_path,
                                  admission.root_for(producer_id))
    if not resolved.is_file():
        _fail("MISSING_MEDIA", "admission",
              "an existing producer implementation file", resolved.name,
              "retarget to an existing placement")
    pinned = admission.sha256_for(producer_id)
    _verify_pin(resolved, pinned)
    suffix = resolved.suffix.lower()
    if suffix == ".py":
        interpreter = "python3"
    elif suffix == ".mjs":
        interpreter = "node"
    else:
        _fail("INVALID_SCHEMA", "admission",
              "a .py or .mjs producer implementation", suffix,
              "fix the named field")
    executable = shutil.which(interpreter)
    if executable is None:
        _fail("MISSING_MEDIA", "admission",
              f"a {interpreter} executable", interpreter,
              "retarget to an existing placement")
    if out_path.exists() and (not out_path.is_dir()
                               or any(out_path.iterdir())):
        _fail("OUTPUT_EXISTS", "output",
              "an absent or empty output directory",
              "not a directory" if not out_path.is_dir()
              else "nonempty directory",
              "choose an empty output directory")
    if access not in _ACCESS_KINDS:
        _fail("INVALID_RANGE", "request/access",
              " ".join(_ACCESS_KINDS), access, "correct the operation fields")
    if decl.sequence_only and access == "direct":
        diags = producers.claim_diagnostics(claim, claim_path, access="direct")
        raise AdapterError(copy.deepcopy(diags[0]))
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or not math.isfinite(float(timeout)) or timeout <= 0:
        _fail("INVALID_RANGE", "request/timeout",
              "a positive timeout in seconds", timeout,
              "correct the operation fields")
    fps, sample_rate = _clock(document)
    alpha_requested = decl.alpha if alpha is None else alpha
    audio_requested = decl.audio if audio is None else audio
    if not isinstance(alpha_requested, bool):
        _fail("INVALID_RANGE", "request/alpha", "a boolean", alpha,
              "correct the operation fields")
    if not isinstance(audio_requested, bool):
        _fail("INVALID_RANGE", "request/audio", "a boolean", audio,
              "correct the operation fields")
    if alpha_requested and not decl.alpha:
        _fail("UNSUPPORTED_PRODUCER", claim_path,
              "a producer declaration admitting alpha", producer_id,
              "strip the claim for a render claim")
    if audio_requested and not decl.audio:
        _fail("UNSUPPORTED_PRODUCER", claim_path,
              "a producer declaration admitting audio", producer_id,
              "strip the claim for a render claim")
    times = _normalise_times(local_times, decl, fps)
    if decl.sequence_only and any(
            later < earlier for earlier, later in zip(times, times[1:])):
        raise AdapterError(_diag(
            "UNSUPPORTED_SEEK", claim_path,
            "sequential access to a sequence-only producer output",
            [_wire(t, "frames") for t in times],
            "use bounded replay or materialise"))
    samples_per_frame = Fraction(sample_rate) / fps
    if samples_per_frame.denominator != 1:
        _fail("INVALID_TIME", "clock",
              "a whole number of samples per frame",
              {"sample_rate": sample_rate, "fps": _wire(fps, "frames")},
              "correct the named time field")
    samples_per_frame = samples_per_frame.numerator
    if audio_requested:
        for moment in times:
            if (moment * samples_per_frame).denominator != 1:
                _fail("INVALID_TIME", "request/times",
                      "local times landing on whole samples",
                      _wire(moment, "frames"), "correct the named time field")
    slots = _normalise_slots(slot_inputs, sample_rate)
    if decl.inputs:
        unknown = sorted(set(slots) - set(decl.inputs))
        if unknown:
            _fail("INVALID_RANGE", "request/slot_inputs",
                  f"declared input slots {sorted(decl.inputs)}", unknown,
                  "correct the operation fields")
    geo = _normalise_geometry(geometry, slots)
    for name, slot in slots.items():
        if slot["family"] == "picture" \
                and (slot["width"] != geo["width"]
                     or slot["height"] != geo["height"]):
            _fail("INVALID_RANGE", f"request/slot_inputs/{name}",
                  {"width": geo["width"], "height": geo["height"]},
                  {"width": slot["width"], "height": slot["height"]},
                  "correct the operation fields")
    overrides = controls if controls is not None else {}
    if not isinstance(overrides, dict) \
            or any(not isinstance(k, str) for k in overrides):
        _fail("INVALID_RANGE", "request/controls",
              "an object of named control overrides", overrides,
              "correct the operation fields")
    defaults = decl.defaults if isinstance(decl.defaults, dict) else {}
    effective = {**copy.deepcopy(defaults), **copy.deepcopy(overrides)}
    request = {
        "schema_version": 0,
        "producer": producer_id,
        "placement": placement,
        "geometry": geo,
        "alpha": alpha_requested,
        "audio": audio_requested,
        "access": access,
        "times": [_wire(t, "frames") for t in times],
        "controls": effective,
        "slot_inputs": slots,
        "audio_request": {"sample_rate": sample_rate,
                          "samples_per_frame": samples_per_frame}
        if audio_requested else None,
    }
    try:
        request_text = json.dumps(request, ensure_ascii=False,
                                  allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError):
        _fail("INVALID_SCHEMA", "request/controls",
              "finite JSON control values", sorted(overrides, key=str),
              "fix the named field")
    env = {"PATH": os.environ.get("PATH", "")}
    # A pinned entry executes the verified staged copy, never the
    # admitted path re-resolved after hashing; staging re-verifies
    # the copy, so a swap since the check above is refused here.
    staged_dir = None
    exec_path = resolved
    if pinned is not None:
        staged_dir, exec_path = _stage_verified_copy(resolved, pinned)
    command = [executable, str(exec_path)]
    try:
        with tempfile.TemporaryDirectory(prefix="producer-adapter-") as staging:
            returncode, stdout_bytes, overflow, timed_out = _run_bounded(
                command, request_text.encode("utf-8"), env, staging, timeout)
    except OSError:
        _fail("MISSING_MEDIA", "admission",
              f"a runnable {interpreter} executable", resolved.name,
              "retarget to an existing placement")
    finally:
        if staged_dir is not None:
            staged_dir.cleanup()
    if timed_out:
        _fail("INVALID_RANGE", "request/timeout",
              "a producer finishing within the timeout", timeout,
              "correct the operation fields")
    if overflow is not None:
        _fail("INVALID_SCHEMA", "producer-output",
              "a bounded producer response",
              f"oversized {overflow} response", "fix the named field")
    if returncode != 0:
        _fail("INVALID_MEDIA", "producer", "producer exit code 0",
              {"exit_code": returncode if returncode is not None else -1},
              "fix the producer implementation")
    try:
        payload = _strict_loads(stdout_bytes.decode("utf-8"))
    except ValueError as exc:
        _fail("INVALID_SCHEMA", "producer-output",
              "one strict JSON object", str(exc)[:120], "fix the named field")
    frames, audio_segments = _validate_response(
        payload, producer_id, times, geo, alpha_requested, audio_requested,
        sample_rate, samples_per_frame)
    files = _write_outputs(out_path, frames, audio_segments,
                           alpha_requested, sample_rate)
    return {
        "producer": producer_id,
        "placement": placement,
        "times": [_wire(t, "frames") for t in times],
        "geometry": geo,
        "alpha": alpha_requested,
        "audio": audio_requested,
        "access": access,
        "sequence_only": decl.sequence_only,
        "controls": copy.deepcopy(effective),
        "defaults": copy.deepcopy(defaults),
        "named_overrides": sorted(overrides),
        "control_sources": {
            key: "override" if key in overrides else "default"
            for key in effective},
        "frames": frames,
        "audio_segments": audio_segments,
        "audio_file": "audio.wav" if audio_segments else None,
        "files": files,
    }


def _pixels_of(frame):
    if isinstance(frame, dict) and "pixels" in frame:
        return [list(pixel) for pixel in frame["pixels"]]
    if isinstance(frame, (list, tuple)):
        return [list(pixel) for pixel in frame]
    _fail("INVALID_RANGE", "frame", "a frame of pixels", frame,
          "correct the operation fields")


def composite_over(foreground, background):
    """Composite one RGBA frame over one RGB frame, exact integer math.

    Each output channel is ``(fg*alpha + bg*(255-alpha)) // 255``, so
    alpha 0 shows the background and alpha 255 shows the foreground.
    """
    fg_pixels = _pixels_of(foreground)
    bg_pixels = _pixels_of(background)
    if len(fg_pixels) != len(bg_pixels):
        _fail("INVALID_RANGE", "frame", "matching pixel counts",
              {"foreground": len(fg_pixels), "background": len(bg_pixels)},
              "correct the operation fields")
    result = []
    for index, (fg, bg) in enumerate(zip(fg_pixels, bg_pixels)):
        if len(fg) != 4 or len(bg) != 3:
            _fail("INVALID_RANGE", f"frame[{index}]",
                  "RGBA foreground over RGB background pixels", [fg, bg],
                  "correct the operation fields")
        alpha = fg[3]
        if not _is_int(alpha) or not 0 <= alpha <= 255 \
                or any(not _is_int(c) or not 0 <= c <= 255
                       for c in (*fg, *bg)):
            _fail("INVALID_RANGE", f"frame[{index}]",
                  "integer channels in [0, 255]", [fg, bg],
                  "correct the operation fields")
        result.append([(fg[c] * alpha + bg[c] * (255 - alpha)) // 255
                       for c in range(3)])
    return result


def compare_frames_at_times(generated, prerendered, local_times):
    """Compare two frame lists position-by-position at the same local times."""
    if not isinstance(generated, (list, tuple)) \
            or not isinstance(prerendered, (list, tuple)):
        _fail("INVALID_RANGE", "frames", "two frame lists",
              [type(generated).__name__, type(prerendered).__name__],
              "correct the operation fields")
    times = _normalise_times(local_times)
    wires = [_wire(t, "frames") for t in times]
    gen = [_pixels_of(f) for f in generated]
    pre = [_pixels_of(f) for f in prerendered]
    mismatches = []
    for index in range(max(len(gen), len(pre), len(wires))):
        moment = wires[index] if index < len(wires) else None
        g = gen[index] if index < len(gen) else None
        p = pre[index] if index < len(pre) else None
        if g != p:
            mismatches.append({"index": index, "time": moment,
                               "generated": g, "prerendered": p})
    return {"equal": not mismatches, "times": wires,
            "mismatches": mismatches}


def flattening_report(before_controls, after_controls):
    """Which controls a flattened (pre-rendered) input no longer carries.

    A control is lost when the after-run does not carry the same value:
    it is frozen into the flattened pixels instead of remaining a
    live control.
    """
    if not isinstance(before_controls, dict) \
            or not isinstance(after_controls, dict):
        _fail("INVALID_RANGE", "controls", "two control objects",
              [before_controls, after_controls],
              "correct the operation fields")
    lost = sorted(key for key in before_controls
                  if key not in after_controls
                  or after_controls[key] != before_controls[key])
    preserved = sorted(key for key in before_controls if key not in lost)
    added = sorted(key for key in after_controls
                   if key not in before_controls)
    return {"lost": lost, "preserved": preserved, "added": added,
            "before": copy.deepcopy(before_controls),
            "after": copy.deepcopy(after_controls)}


