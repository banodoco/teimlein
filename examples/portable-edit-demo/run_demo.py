#!/usr/bin/env python3
"""OCD-9c: demonstrate the portable edit without Astrid.

This is a dated demonstration for Plan 129 card OCD-9c (route N), not
the OCD-12 conformance milestone and not a product OTIO writer or
profile reader.  It runs the existing ``open_timeline`` tools as
subprocesses from a fresh temporary directory, by hand and through the
client, then rebuilds the result with a second, independent JSON
reader, renders it, plants a wrong target, builds Section 5 OTIO
profile documents by hand inside this demo file, and passes malformed
documents through the strict text reader.

Run it from the repository root:

    python3 examples/portable-edit-demo/run_demo.py
    python3 examples/portable-edit-demo/run_demo.py --skip-otio
    python3 examples/portable-edit-demo/run_demo.py --workdir /tmp/demo

Standard library only, plus stock ``opentimelineio`` for the OTIO
comparisons (step 8).  When ``opentimelineio`` is not installed the
OTIO step is recorded as skipped, never as passed.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
from fractions import Fraction
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BASIS_PATH = REPO_ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
TRIM_OPS_PATH = REPO_ROOT / "corpus" / "cafe" / "ops" / "trim.json"
TINY_PATH = REPO_ROOT / "examples" / "tiny.json"

# Section 6.1 probe media geometry used by the render step.  The
# corpus media/*.json files are descriptors, not renderable bytes, so
# the demo generates the documented synthetic plate/score bytes in
# its temporary directory and rewrites only locator/digest fields.
PLATE_WIDTH = 4
PLATE_HEIGHT = 3
PROBE_FRAMES = (71, 72, 131, 132, 143)

_U2_MARKER = '"item_id": "u2"'
_U2_DURATION_RE = re.compile(r'("duration": \{\s*\n\s*"num": ")72(")')


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_command(argv, *, cwd, env):
    """Run one subprocess; return command, exit code, timing, output."""
    started = time.perf_counter()
    proc = subprocess.run(
        [str(part) for part in argv],
        cwd=str(cwd), env=env, capture_output=True, text=True,
        timeout=180,
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    return {
        "command": [str(part) for part in argv],
        "exit_code": proc.returncode,
        "elapsed_ms": elapsed_ms,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def subprocess_env():
    """Environment for tool subprocesses: repo on PYTHONPATH, temp cwd."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(REPO_ROOT) + (
        os.pathsep + existing if existing else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


# ---------------------------------------------------------------------------
# Hand edit (step 2): one plain-text substitution, scoped to u2
# ---------------------------------------------------------------------------

def hand_edit_text(text: str) -> str:
    """Change C0/picture/u2 duration 72 -> 60 by text substitution.

    The search starts at the unique ``u2`` item marker, so the
    identical 72-frame duration on ``u1`` is not touched.  Raises
    ``ValueError`` unless exactly one substitution is made.
    """
    if text.count(_U2_MARKER) != 1:
        raise ValueError("expected exactly one u2 item marker")
    start = text.index(_U2_MARKER)
    head, tail = text[:start], text[start:]
    edited_tail, count = _U2_DURATION_RE.subn(r"\g<1>60\g<2>", tail, count=1)
    if count != 1:
        raise ValueError("u2 duration 72 not found after the u2 marker")
    return head + edited_tail


# ---------------------------------------------------------------------------
# Independent second reader (step 5): json module + documented S4 fields
# ---------------------------------------------------------------------------

def _wire_fraction(wire):
    return Fraction(int(wire["num"]), int(wire["den"]))


def _whole(fr):
    return int(fr) if fr.denominator == 1 else float(fr)


def independent_reader(path):
    """Decode a view with ``json`` only and derive S4/S6.3 facts.

    Deliberately uses no ``open_timeline`` code: document identity,
    clock, film duration, track items and sequential placement ranges
    are read from the documented Section 4 fields, and the trailing
    gap is derived per Section 6.3 (film duration minus the track's
    authored sum, on that track alone).
    """
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    fps = _wire_fraction(doc["clock"]["fps"])
    sample_rate = doc["clock"]["sample_rate"]
    film_duration = doc["film"]["duration"]

    def to_native(wire, family):
        value = _wire_fraction(wire)
        if wire["unit"] == "seconds":
            return value * (fps if family == "picture" else sample_rate)
        if wire["unit"] == "samples":
            return value
        # frames
        return value if family == "picture" else value * sample_rate / fps

    tracks = []
    for track in doc["film"]["tracks"]:
        family = track["family"]
        cursor = Fraction(0)
        items = []
        for item in track["items"]:
            duration = to_native(item["duration"], family)
            items.append({
                "item_id": item["item_id"],
                "kind": item["kind"],
                "duration": _whole(duration),
                "film_range": [_whole(cursor), _whole(cursor + duration)],
            })
            cursor += duration
        declared = to_native(film_duration, family)
        trailing = None
        if cursor < declared:
            trailing = {
                "item_id": "gap/trailing",
                "duration": _whole(declared - cursor),
                "film_range": [_whole(cursor), _whole(declared)],
            }
        tracks.append({
            "track_id": track["id"],
            "family": family,
            "items": items,
            "authored_sum": _whole(cursor),
            "declared": _whole(declared),
            "trailing_gap": trailing,
        })
    picture = next(t for t in tracks if t["track_id"] == "picture")
    u2 = next(i for i in picture["items"] if i["item_id"] == "u2")
    return {
        "document_id": doc["document_id"],
        "schema_version": doc["schema_version"],
        "profile_id": doc["profile_id"],
        "otio_version": doc["otio_version"],
        "film_id": doc["film"]["id"],
        "film_duration_frames": _whole(_wire_fraction(film_duration))
        if film_duration["unit"] == "frames" else None,
        "tracks": tracks,
        "picture_u2": u2,
        "picture_trailing_gap": picture["trailing_gap"],
    }


# ---------------------------------------------------------------------------
# Semantic diff (step 4): normalised view diff, rational-aware
# ---------------------------------------------------------------------------

def _normalise(value):
    """Canonical JSON-like value with rationals as exact tuples."""
    if isinstance(value, dict):
        if set(value) == {"num", "den", "unit"}:
            return ("__rational__", _wire_fraction(value), value["unit"])
        return {key: _normalise(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_normalise(item) for item in value]
    return value


def _diff_into(before, after, path, out):
    if _normalise(before) == _normalise(after):
        return
    if isinstance(before, dict) and isinstance(after, dict) \
            and not (set(before) == {"num", "den", "unit"}
                     and set(after) == {"num", "den", "unit"}):
        for key in sorted(set(before) | set(after)):
            _diff_into(before.get(key), after.get(key),
                       f"{path}/{key}" if path else key, out)
        return
    if isinstance(before, list) and isinstance(after, list):
        def by_id(items):
            if items and all(isinstance(i, dict)
                             and isinstance(i.get("item_id"), str)
                             for i in items):
                return {i["item_id"]: n for n, i in enumerate(items)}
            return None

        old_ids, new_ids = by_id(before), by_id(after)
        if old_ids is not None and new_ids is not None:
            for item_id in sorted(set(old_ids) | set(new_ids)):
                old = before[old_ids[item_id]] if item_id in old_ids else None
                new = after[new_ids[item_id]] if item_id in new_ids else None
                index = old_ids.get(item_id, new_ids.get(item_id))
                _diff_into(old, new, f"{path}[{index}]", out)
            return
        for index in range(max(len(before), len(after))):
            _diff_into(before[index] if index < len(before) else None,
                       after[index] if index < len(after) else None,
                       f"{path}[{index}]", out)
        return
    entry = {"path": path}
    if before is not None:
        entry["before"] = copy.deepcopy(before)
    if after is not None:
        entry["after"] = copy.deepcopy(after)
    out.append(entry)


def semantic_diff(before_doc, after_doc):
    """Normalised diff of two decoded views (paths, before, after)."""
    out = []
    _diff_into(before_doc, after_doc, "", out)
    return out


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Render preparation (step 6): Section 6.1 synthetic probe media
# ---------------------------------------------------------------------------

_media_cache = {}


def _plate_bytes(frame_count):
    key = ("plate", frame_count)
    if key not in _media_cache:
        header = f"P6\n{PLATE_WIDTH} {PLATE_HEIGHT}\n255\n".encode("ascii")
        _media_cache[key] = b"".join(
            header + bytes((n + 1, 0, 0)) * (PLATE_WIDTH * PLATE_HEIGHT)
            for n in range(frame_count))
    return _media_cache[key]


def _wav_bytes(sample_count, sample_rate=48000):
    key = ("wav", sample_count, sample_rate)
    if key not in _media_cache:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(b"".join(
                struct.pack("<hh", (n % 257) - 128, -((n % 257) - 128))
                for n in range(sample_count)))
        _media_cache[key] = buffer.getvalue()
    return _media_cache[key]


def prepare_render_document(source_path, dest_dir):
    """Copy a view into ``dest_dir`` with generated probe media.

    Only each member's ``locator`` and ``digest`` change (to the
    generated Section 6.1 bytes); every authored timing/identity
    field is copied verbatim, so the render exercises the same edit.
    """
    dest = Path(dest_dir)
    media_dir = dest / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    doc = load_json(source_path)
    for definition in doc["definitions"]:
        for member in definition["members"]:
            if "frames" in member:
                data = _plate_bytes(int(member["frames"]["num"]))
                filename = f"{member['id']}.ppm"
            else:
                data = _wav_bytes(int(member["samples"]["num"]),
                                  member.get("sample_rate", 48000))
                filename = f"{member['id']}.wav"
            (media_dir / filename).write_bytes(data)
            member["locator"] = f"media/{filename}"
            member["digest"] = "sha256:" + sha256_hex(data)
    doc_path = dest / "document.json"
    doc_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return doc_path


def read_solid_frame(path):
    """Decode one rendered PPM frame; return ((r,g,b), pixel_count)."""
    raw = Path(path).read_bytes()
    header, _, raster = raw.partition(b"\n255\n")
    magic, dims = header.split(b"\n")
    if magic != b"P6":
        raise ValueError(f"{path}: not a P6 frame")
    width, height = (int(part) for part in dims.split())
    if len(raster) != width * height * 3:
        raise ValueError(f"{path}: raster has {len(raster)} bytes")
    pixel = raster[:3]
    if raster != pixel * (width * height):
        raise ValueError(f"{path}: frame is not one solid colour")
    return tuple(pixel), width * height


def wav_pcm_sha256(path):
    with wave.open(str(path), "rb") as handle:
        params = handle.getparams()
        frames = handle.readframes(handle.getnframes())
    return {
        "channels": params.nchannels,
        "sample_width": params.sampwidth,
        "sample_rate": params.framerate,
        "samples_per_channel": len(frames) // (2 * params.sampwidth),
        "pcm_sha256": sha256_hex(frames),
        "pcm_first": list(struct.unpack_from("<hh", frames, 0)),
        "pcm_last": list(struct.unpack_from("<hh", frames, len(frames) - 4)),
    }


# ---------------------------------------------------------------------------
# OTIO profile mapping (step 8): hand-built per contract Section 5.
# Demo-local code only -- nothing here is added to open_timeline/.
# Selection covered: local pin, then family default.  The café
# documents carry no other selection records; the mapper refuses
# (rather than guessing) if one appears.
# ---------------------------------------------------------------------------

def _fps(doc):
    return _wire_fraction(doc["clock"]["fps"])


def _to_timeline_frames(doc, wire):
    """Exact timeline-frame amount for a wire rational (Section 5.3)."""
    value = _wire_fraction(wire)
    if wire["unit"] == "seconds":
        return value * _fps(doc)
    if wire["unit"] == "samples":
        return value * _fps(doc) / doc["clock"]["sample_rate"]
    return value


def _to_native(doc, wire, family):
    """Exact amount in the family's native unit (frames or samples)."""
    value = _wire_fraction(wire)
    if family == "picture":
        return value * _fps(doc) if wire["unit"] == "seconds" else value
    if wire["unit"] == "seconds":
        return value * doc["clock"]["sample_rate"]
    if wire["unit"] == "frames":
        return value * doc["clock"]["sample_rate"] / _fps(doc)
    return value


def _from_native_to_frames(doc, value, family):
    if family == "audio":
        return value * _fps(doc) / doc["clock"]["sample_rate"]
    return value


def _otio_time(doc, frames):
    return {"OTIO_SCHEMA": "RationalTime.1",
            "rate": float(_fps(doc)), "value": float(frames)}


def _otio_range(doc, start_frames, duration_frames):
    return {"OTIO_SCHEMA": "TimeRange.1",
            "start_time": _otio_time(doc, start_frames),
            "duration": _otio_time(doc, duration_frames)}


def _otio_node(schema, name, data=None, **fields):
    node = {"OTIO_SCHEMA": schema, "name": name, "source_range": None,
            "effects": [], "markers": [], "enabled": True, "color": None,
            "metadata": {} if data is None else {"p": data}}
    node.update(fields)
    return node


def _resolve_member(doc, item, track):
    """(definition, revision, member) for a use: pin, else default."""
    for record in item.get("selections") or []:
        raise ValueError(f"demo mapper: unsupported selection {record!r}")
    if doc["film"].get("selections"):
        raise ValueError("demo mapper: unsupported document selections")
    pins = [p for p in item.get("pins") or []
            if p.get("family") == track["family"]]
    if pins:
        distinct = {(p["definition"], p["revision"], p["member"]) for p in pins}
        if len(distinct) != 1:
            raise ValueError("CONFLICTING_SELECTION")
        pin = pins[0]
        return pin["definition"], pin["revision"], pin["member"]
    for default in doc["defaults"]:
        if (default["definition"] == item["definition"]
                and default["family"] == track["family"]):
            return default["definition"], default["revision"], default["member"]
    return None


def _body_definition(doc, definition_id, revision):
    for defn in doc["definitions"]:
        if defn["id"] == definition_id and defn["revision"] == revision:
            return defn
    return None


def _composed_envelope(doc, item, track, key):
    """Source envelope (start, duration) in timeline frames (S5.3)."""
    defn = _body_definition(doc, key[0], key[1])
    family = track["family"]
    cursor = Fraction(0)
    segments = []
    for clip in defn["body"]["items"]:
        span = _to_native(doc, clip["duration"], family)
        if clip["kind"] == "clip":
            lo = max(_to_native(doc, item["in"], family), cursor)
            hi = min(_to_native(doc, item["in"], family)
                     + _to_native(doc, item["duration"], family)
                     * _wire_fraction(item["speed"]), cursor + span)
            if lo < hi:
                start = _to_native(doc, clip["in"], family) \
                    + (lo - cursor) * _wire_fraction(clip["speed"])
                end = _to_native(doc, clip["in"], family) \
                    + (hi - cursor) * _wire_fraction(clip["speed"])
                segments.append((start, end))
        cursor += span
    if not segments:
        raise ValueError("RANGE_EXCEEDS_MEMBER")
    start = _from_native_to_frames(doc, min(s for s, _ in segments), family)
    end = _from_native_to_frames(doc, max(e for _, e in segments), family)
    return start, end - start


def _external_reference(doc, key, member):
    definition, revision, _member_id = key
    if member is None:
        return {"OTIO_SCHEMA": "MissingReference.1", "metadata": {},
                "name": "", "available_range": None,
                "available_image_bounds": None}
    data = {"definition": definition, "revision": revision,
            "member_id": member["id"], "digest": member["digest"]}
    for field in ("frames", "samples", "sample_rate"):
        if field in member:
            data[field] = copy.deepcopy(member[field])
    extent = member["samples"] if "samples" in member else member["frames"]
    return {"OTIO_SCHEMA": "ExternalReference.1", "name": "",
            "target_url": member["locator"],
            "available_image_bounds": None,
            "available_range": _otio_range(
                doc, Fraction(0), _to_timeline_frames(doc, extent)),
            "metadata": {"p": data}}


def _profile_clip(doc, item, members, key, window):
    if key is None:
        ref = {"OTIO_SCHEMA": "MissingReference.1", "metadata": {},
               "name": "", "available_range": None,
               "available_image_bounds": None}
    else:
        ref = _external_reference(doc, key, members.get(key))
    active = key[2] if key is not None else "DEFAULT_MEDIA"
    if ref["OTIO_SCHEMA"] == "MissingReference.1":
        active = "DEFAULT_MEDIA"
        window = (Fraction(0), _to_timeline_frames(doc, item["duration"]))
    return _otio_node(
        "Clip.2", item.get("name", item["item_id"]), copy.deepcopy(item),
        source_range=_otio_range(doc, *window),
        media_references={active: ref}, active_media_reference_key=active)


def build_otio_profile(doc):
    """Build the Section 5 profile document dict for one café view."""
    doc = copy.deepcopy(doc)
    members = {(d["id"], d["revision"], m["id"]): m
               for d in doc["definitions"] for m in d["members"]}

    def film_track_node(track):
        data = {k: copy.deepcopy(v) for k, v in track.items() if k != "items"}
        data["track_id"] = data.pop("id")
        children = []
        authored = Fraction(0)
        for item in track["items"]:
            authored += _to_timeline_frames(doc, item["duration"])
            if item["kind"] == "gap":
                gap_data = copy.deepcopy(item)
                gap_data["derived"] = item.get("derived", False)
                children.append(_otio_node(
                    "Gap.1", item["item_id"], gap_data,
                    source_range=_otio_range(
                        doc, Fraction(0),
                        _to_timeline_frames(doc, item["duration"]))))
            else:
                key = _resolve_member(doc, item, track)
                if key is None:
                    children.append(_profile_clip(
                        doc, item, members, None,
                        (Fraction(0),
                         _to_timeline_frames(doc, item["duration"]))))
                else:
                    children.append(_profile_clip(
                        doc, item, members, key,
                        _composed_envelope(doc, item, track, key)))
        declared = _to_timeline_frames(doc, doc["film"]["duration"])
        if authored < declared:
            children.append(_otio_node(
                "Gap.1", "gap/trailing",
                {"item_id": "gap/trailing", "kind": "gap", "derived": True},
                source_range=_otio_range(doc, Fraction(0), declared - authored)))
        return _otio_node(
            "Track.1", data["track_id"], data,
            kind="Video" if track["family"] == "picture" else "Audio",
            children=children)

    tracks = [_otio_node("Stack.1", "tracks", None,
                         children=[film_track_node(t)
                                   for t in doc["film"]["tracks"]])]
    film = doc["film"]
    film_data = {"film_id": film["id"], "duration": copy.deepcopy(film["duration"]),
                 "defaults": copy.deepcopy(doc["defaults"])}
    for optional in ("selections", "extensions"):
        if optional in film:
            film_data[optional] = copy.deepcopy(film[optional])
    timeline = {"OTIO_SCHEMA": "Timeline.1", "name": film["id"],
                "metadata": {"p": film_data}, "global_start_time": None,
                "tracks": tracks[0]}
    children = [timeline]
    for defn in doc["definitions"]:
        body_items = defn["body"]["items"]
        family = "picture" if "frames" in defn["members"][0] else "audio"
        body_children = []
        for item in body_items:
            if item["kind"] == "gap":
                gap_data = copy.deepcopy(item)
                gap_data["derived"] = False
                body_children.append(_otio_node(
                    "Gap.1", item["item_id"], gap_data,
                    source_range=_otio_range(
                        doc, Fraction(0),
                        _to_timeline_frames(doc, item["duration"]))))
            else:
                key = (defn["id"], defn["revision"], item["member"])
                window = (_to_timeline_frames(doc, item["in"]),
                          _to_timeline_frames(doc, item["duration"])
                          * _wire_fraction(item["speed"]))
                body_children.append(
                    _profile_clip(doc, item, members, key, window))
        body_track = _otio_node(
            "Track.1", "", None,
            kind="Video" if family == "picture" else "Audio",
            children=body_children)
        stack_data = {k: copy.deepcopy(v) for k, v in defn.items()
                      if k not in ("id", "body")}
        stack_data["definition"] = defn["id"]
        children.append(_otio_node(
            "Stack.1", f"{defn['id']}@{defn['revision']}", stack_data,
            children=[body_track]))
    collection_data = {
        "schema_version": doc["schema_version"],
        "profile_id": doc["profile_id"],
        "otio_version": doc["otio_version"],
        "document_id": doc["document_id"],
        "clock": copy.deepcopy(doc["clock"]),
    }
    if "title" in doc:
        collection_data["title"] = doc["title"]
    return {"OTIO_SCHEMA": "SerializableCollection.1",
            "metadata": {"p": collection_data},
            "name": doc.get("title", doc["document_id"]),
            "children": children}


class ProfileMetadataMissing(ValueError):
    """A required metadata.p node is absent (demo diagnosis)."""

    def __init__(self, path):
        super().__init__(f"missing metadata.p at {path}")
        self.path = path


def _meta_p(node, path):
    metadata = node.get("metadata") if isinstance(node, dict) else None
    if not isinstance(metadata, dict) or "p" not in metadata:
        raise ProfileMetadataMissing(path)
    return copy.deepcopy(metadata["p"])


def _recover_items(track_node, path):
    items = []
    for index, child in enumerate(track_node.get("children") or []):
        data = _meta_p(child, f"{path}/children[{index}]")
        if data.get("derived") is True:
            continue  # derived trailing gap: not authored data (S5.2)
        if data.get("kind") == "gap":
            data.pop("derived", None)
        items.append(data)
    return items


def reconstruct_view(profile):
    """Recover the view from metadata.p + child order (Section 5.2).

    Raises :class:`ProfileMetadataMissing` naming the first node
    whose required ``metadata.p`` is absent.
    """
    doc = _meta_p(profile, "collection")
    timeline_node = profile["children"][0]
    film = _meta_p(timeline_node, "children[0]")
    defaults = film.pop("defaults")
    film_id = film.pop("film_id")
    film["tracks"] = []
    for index, track_node in enumerate(
            timeline_node["tracks"].get("children") or []):
        track = _meta_p(track_node, f"children[0]/tracks/children[{index}]")
        track["id"] = track.pop("track_id")
        track["items"] = _recover_items(
            track_node, f"children[0]/tracks/children[{index}]")
        film["tracks"].append(track)
    film["id"] = film_id
    doc["defaults"] = defaults
    doc["film"] = film
    doc["definitions"] = []
    for index, stack in enumerate(profile["children"][1:], start=1):
        defn = _meta_p(stack, f"children[{index}]")
        defn["id"] = defn.pop("definition")
        body_track = stack["children"][0]
        defn["body"] = {"items": _recover_items(
            body_track, f"children[{index}]/children[0]")}
        doc["definitions"].append(defn)
    return doc


def _profile_nodes(profile):
    """Yield (path, node, requires_p) for every profile node."""
    yield "collection", profile, True
    timeline = profile["children"][0]
    yield "children[0]", timeline, True
    yield "children[0]/tracks", timeline["tracks"], False
    for ti, track in enumerate(timeline["tracks"].get("children") or []):
        tpath = f"children[0]/tracks/children[{ti}]"
        yield tpath, track, True
        for ci, child in enumerate(track.get("children") or []):
            cpath = f"{tpath}/children[{ci}]"
            yield cpath, child, True
            for rkey, ref in (child.get("media_references") or {}).items():
                yield (f"{cpath}/media_references[{rkey}]", ref,
                       ref.get("OTIO_SCHEMA") == "ExternalReference.1")
    for si, stack in enumerate(profile["children"][1:], start=1):
        spath = f"children[{si}]"
        yield spath, stack, True
        body = stack["children"][0]
        yield f"{spath}/children[0]", body, False
        for ci, child in enumerate(body.get("children") or []):
            cpath = f"{spath}/children[0]/children[{ci}]"
            yield cpath, child, True
            for rkey, ref in (child.get("media_references") or {}).items():
                yield (f"{cpath}/media_references[{rkey}]", ref,
                       ref.get("OTIO_SCHEMA") == "ExternalReference.1")


def _leaf_diffs(expected, actual, path, out):
    if isinstance(expected, float) and isinstance(actual, (int, float)):
        if float(actual).hex() != expected.hex():
            out.append({"path": path, "expected": expected, "actual": actual})
        return
    if type(expected) is not type(actual):
        # JSON numbers: int 24 and float 24.0 are the same binary64.
        if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
            if float(actual).hex() != float(expected).hex():
                out.append({"path": path, "expected": expected,
                            "actual": actual})
            return
        out.append({"path": path, "expected": expected, "actual": actual})
        return
    if isinstance(expected, dict):
        for key in sorted(set(expected) | set(actual)):
            _leaf_diffs(expected.get(key), actual.get(key),
                        f"{path}/{key}", out)
        return
    if isinstance(expected, list):
        if len(expected) != len(actual):
            out.append({"path": path, "expected": expected, "actual": actual})
            return
        for index, (old, new) in enumerate(zip(expected, actual)):
            _leaf_diffs(old, new, f"{path}[{index}]", out)
        return
    if expected != actual:
        out.append({"path": path, "expected": expected, "actual": actual})


def diagnose_profile(profile):
    """Demo Section 5.2 checker: missing metadata.p / native mismatch.

    Returns a list of diagnostics.  An empty list means the native
    duplicates agree with a fresh projection from ``metadata.p``.
    This is a prototype diagnosis for the demo, not the future
    profile reader: it does not resolve placements or run the
    Section 7 stages.
    """
    diagnostics = []
    for path, node, requires in _profile_nodes(profile):
        if requires:
            metadata = node.get("metadata") if isinstance(node, dict) else None
            if not isinstance(metadata, dict) or "p" not in metadata:
                diagnostics.append({
                    "code": "INVALID_SCHEMA", "kind": "missing-metadata-p",
                    "path": path, "expected": "metadata.p present",
                    "actual": "metadata.p absent",
                    "remedy": "restore metadata.p or refuse as profile reader",
                })
    if diagnostics:
        return diagnostics
    reconstructed = reconstruct_view(profile)
    expected_profile = build_otio_profile(reconstructed)
    diffs = []
    _leaf_diffs(expected_profile, profile, "", diffs)
    for diff in diffs:
        diagnostics.append({
            "code": "INVALID_SCHEMA", "kind": "native-mismatch",
            "path": diff["path"], "expected": diff["expected"],
            "actual": diff["actual"],
            "remedy": "recompute native projection from metadata.p",
        })
    return diagnostics


def stock_readback(path):
    """Open a profile file with stock OTIO; summarise what it sees."""
    import opentimelineio as otio

    obj = otio.adapters.read_from_file(str(path), adapter_name="otio_json")
    timeline = obj[0]
    tracks = []
    for track in timeline.tracks:
        items = []
        cursor = 0.0
        for child in track:
            source_range = child.source_range
            duration = float(source_range.duration.value) \
                if source_range else None
            items.append({
                "type": type(child).__name__,
                "name": child.name,
                "source_start": float(source_range.start_time.value)
                if source_range else None,
                "source_duration": duration,
                "cumulative_start": cursor,
                "active_media_reference_key":
                    getattr(child, "active_media_reference_key", None),
            })
            if duration is not None:
                cursor += duration
        tracks.append({
            "name": track.name, "kind": track.kind,
            "duration": float(track.duration().value),
            "items": items,
        })
    stacks = []
    for stack in list(obj)[1:]:
        body_track = stack[0]
        stacks.append({
            "name": stack.name,
            "track_kind": body_track.kind,
            "items": [{
                "type": type(child).__name__, "name": child.name,
                "source_start": float(child.source_range.start_time.value)
                if child.source_range else None,
                "source_duration": float(child.source_range.duration.value)
                if child.source_range else None,
                "active_media_reference_key":
                    getattr(child, "active_media_reference_key", None),
            } for child in body_track],
        })
    return {
        "type": type(obj).__name__,
        "name": obj.name,
        "children": [{"type": type(child).__name__, "name": child.name}
                     for child in obj],
        "timeline_name": timeline.name,
        "timeline_duration": float(timeline.duration().value),
        "tracks": tracks,
        "stacks": stacks,
    }


def stock_roundtrip_profile(path):
    """Read with stock OTIO, write back to a string, parse as JSON."""
    import opentimelineio as otio

    obj = otio.adapters.read_from_file(str(path), adapter_name="otio_json")
    text = otio.adapters.write_to_string(obj, adapter_name="otio_json")
    return json.loads(text)


# ---------------------------------------------------------------------------
# Orchestration (steps 1-9)
# ---------------------------------------------------------------------------

def _picture_at(inspect_result):
    for entry in inspect_result["contributors"]:
        if entry.get("track_id") == "picture":
            return entry
    return None


def _parse_json_stdout(result):
    try:
        return json.loads(result["stdout"])
    except (json.JSONDecodeError, TypeError):
        return None


def run_demo(workdir=None, *, include_otio=True, log=print):
    """Run steps 1-9 in a fresh directory; return a report dict."""
    started = time.perf_counter()
    owns_workdir = workdir is None
    work = Path(tempfile.mkdtemp(prefix="portable-edit-demo-")) \
        if owns_workdir else Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    env = subprocess_env()
    steps = []
    checks = {}

    def record(step, name, detail, result=None):
        entry = {"step": step, "name": name, "detail": detail}
        if result is not None:
            entry["exit_code"] = result["exit_code"]
            entry["elapsed_ms"] = result["elapsed_ms"]
            entry["command"] = result["command"]
        steps.append(entry)
        log(f"[{step}] {name}: {detail}"
            + (f" (exit {result['exit_code']}, "
               f"{result['elapsed_ms']} ms)" if result else ""))
        return entry

    def tool(*args):
        return run_command([sys.executable, "-m", *args], cwd=work, env=env)

    astrid = shutil.which("astrid") or shutil.which("Astrid")
    record(0, "clean-environment",
           f"no Astrid on PATH (checked astrid/Astrid: {astrid!r}); "
           f"workdir {work}")

    # Step 1: fresh copy of the basis.
    basis = work / "basis.json"
    shutil.copyfile(BASIS_PATH, basis)
    basis_doc = load_json(basis)
    record(1, "copy-basis",
           f"copied corpus/cafe/inputs/basis.json "
           f"({basis.stat().st_size} bytes, sha256 {sha256_hex(basis.read_bytes())[:16]}...)")

    # Step 2: hand edit, validate, inspect probe frames.
    hand_text = hand_edit_text(BASIS_PATH.read_text(encoding="utf-8"))
    hand = work / "hand.json"
    hand.write_text(hand_text, encoding="utf-8")
    hand_doc = load_json(hand)
    validate = tool("open_timeline.text", "validate", str(hand), "--json")
    validate_body = _parse_json_stdout(validate) or {}
    checks["hand_valid"] = validate["exit_code"] == 0 and validate_body.get("valid") is True
    record(2, "hand-edit-validate",
           f"u2 duration 72->60 by text substitution; valid={validate_body.get('valid')}",
           validate)
    inspected = {}
    inspect_ok = True
    for frame in PROBE_FRAMES:
        res = tool("open_timeline.inspect", str(hand), "--at", str(frame), "--json")
        body = _parse_json_stdout(res) or {}
        entry = _picture_at(body)
        inspected[frame] = {
            "placement": entry.get("placement") if entry else None,
            "kind": entry.get("kind") if entry else None,
            "source_index": entry.get("source_index") if entry else None,
            "fill": entry.get("fill") if entry else None,
            "film_range": entry.get("film_range") if entry else None,
        }
        step_name = f"inspect-{frame}"
        if res["exit_code"] != 0:
            inspect_ok = False
        record(step_name, "inspect", f"frame {frame}: {inspected[frame]}", res)
    expected_inspect = {
        71: ("C0/picture/u1", 95), 72: ("C0/picture/u2", 24),
        131: ("C0/picture/u2", 83),
    }
    for frame, (placement, source) in expected_inspect.items():
        if inspected[frame]["placement"] != placement \
                or inspected[frame]["source_index"] != source:
            inspect_ok = False
    for frame in (132, 143):
        if inspected[frame]["placement"] != "C0/picture/gap/trailing" \
                or inspected[frame]["fill"] != "black":
            inspect_ok = False
    checks["inspect_expected"] = inspect_ok

    # Step 3: repeat through the client CLI.
    client = work / "client.json"
    shutil.copyfile(basis, client)
    edit_res = tool("open_timeline.edit", str(client),
                    "--ops", str(TRIM_OPS_PATH), "--json")
    edit_body = _parse_json_stdout(edit_res) or {}
    client_doc = load_json(client) if client.exists() else {}
    checks["client_applied"] = edit_res["exit_code"] == 0 \
        and edit_body.get("status") == "applied"
    changed_ids = (edit_body.get("results") or [{}])[0].get("changed_ids", [])
    client_patch = (edit_body.get("patch") or [])
    record(3, "client-edit",
           f"status={edit_body.get('status')} changed_ids={changed_ids}",
           edit_res)

    # Step 4: semantic equality and scope (no broad rewrite).
    hand_diff = semantic_diff(basis_doc, hand_doc)
    client_diff = semantic_diff(basis_doc, client_doc)
    checks["semantic_equal"] = hand_diff == client_diff == client_patch
    checks["scoped_only_u2"] = (
        [entry["path"] for entry in client_diff]
        == ["film/tracks[0]/items[1]/duration"]
        and set(changed_ids) == {"C0/picture/u2", "C0/picture/gap/trailing"})
    basis_lines = basis.read_text(encoding="utf-8").splitlines()
    client_lines = client.read_text(encoding="utf-8").splitlines()
    differing = sum(1 for a, b in zip(basis_lines, client_lines) if a != b) \
        + abs(len(basis_lines) - len(client_lines))
    record(4, "semantic-equal",
           f"hand_diff={hand_diff} client_diff_equal={client_diff == hand_diff} "
           f"patch_equal={client_patch == hand_diff} "
           f"basis->client differing lines={differing} "
           f"hand_bytes_equal_client={hand.read_bytes() == client.read_bytes()}")

    # Step 5: second independent reader.
    second = independent_reader(client)
    second_hand = independent_reader(hand)
    checks["second_reader_ok"] = (
        second == second_hand
        and second["picture_u2"]["duration"] == 60
        and second["picture_u2"]["film_range"] == [72, 132]
        and second["picture_trailing_gap"]["duration"] == 12
        and second["picture_trailing_gap"]["film_range"] == [132, 144]
        and second["film_duration_frames"] == 144)
    record(5, "second-reader",
           f"u2={second['picture_u2']} trailing={second['picture_trailing_gap']} "
           f"film={second['film_duration_frames']}")

    # Step 6: render hand result (and basis, for the score comparison).
    render_detail = {}
    render_ok = True
    score_untouched = False
    for label, source in (("result", hand), ("basis", basis)):
        doc_path = prepare_render_document(source, work / f"render-{label}")
        out_dir = work / f"render-{label}-out"
        res = tool("open_timeline.render", str(doc_path),
                   "--range", "0..144", "--out", str(out_dir))
        frames = {}
        for frame in PROBE_FRAMES:
            frame_path = out_dir / f"frame_{frame:06d}.ppm"
            frames[frame] = read_solid_frame(frame_path)[0] \
                if frame_path.exists() else None
        black_tail = all(
            read_solid_frame(out_dir / f"frame_{f:06d}.ppm")[0] == (0, 0, 0)
            for f in range(132, 144)) if out_dir.exists() else False
        render_detail[label] = {
            "exit_code": res["exit_code"], "elapsed_ms": res["elapsed_ms"],
            "frames": {str(k): v for k, v in frames.items()},
            "black_132_143": black_tail,
            "audio": wav_pcm_sha256(out_dir / "audio.wav")
            if (out_dir / "audio.wav").exists() else None,
        }
        if res["exit_code"] != 0:
            render_ok = False
        record(6, f"render-{label}",
               f"frames={frames} black_132_143={black_tail}", res)
    score_untouched = (
        render_detail["result"]["audio"] is not None
        and render_detail["basis"]["audio"] is not None
        and render_detail["result"]["audio"]["pcm_sha256"]
        == render_detail["basis"]["audio"]["pcm_sha256"]
        and render_detail["result"]["audio"]["samples_per_channel"] == 288000)
    render_ok = render_ok and render_detail["result"]["black_132_143"] \
        and render_detail["result"]["frames"]["131"] == (84, 0, 0) \
        and render_detail["result"]["frames"]["132"] == (0, 0, 0) \
        and render_detail["basis"]["frames"]["143"] == (96, 0, 0)
    checks["render_ok"] = render_ok
    checks["score_untouched"] = score_untouched
    record(6, "score-untouched",
           f"result_sha={render_detail['result']['audio']['pcm_sha256'][:16]} "
           f"basis_sha={render_detail['basis']['audio']['pcm_sha256'][:16]} "
           f"equal={score_untouched}")

    # Step 7: planted wrong target (7a) and stale basis (7b, 7c).
    trim_request = load_json(TRIM_OPS_PATH)
    wrong_ops = copy.deepcopy(trim_request)
    wrong_ops["operations"][0]["target"] = "C0/picture/u1"
    wrong_ops["expected_reads"] = [{
        "path": "film/tracks[0]/items[0]/duration",
        "value": {"num": "72", "den": "1", "unit": "frames"}}]
    wrong_ops_path = work / "wrong-target-ops.json"
    wrong_ops_path.write_text(json.dumps(wrong_ops), encoding="utf-8")
    wrong_doc_path = work / "wrong-target.json"
    shutil.copyfile(basis, wrong_doc_path)
    wrong_before = sha256_hex(wrong_doc_path.read_bytes())
    wrong_res = tool("open_timeline.edit", str(wrong_doc_path),
                     "--ops", str(wrong_ops_path), "--json")
    wrong_body = _parse_json_stdout(wrong_res) or {}
    wrong_changed = (wrong_body.get("results") or [{}])[0].get("changed_ids", [])
    wrong_patch = wrong_body.get("patch") or []
    wrong_caught = wrong_patch != hand_diff and wrong_body.get("status") == "applied" \
        and "C0/picture/u1" in wrong_changed
    record("7a", "wrong-target-u1",
           f"client_status={wrong_body.get('status')} changed_ids={wrong_changed} "
           f"patch={wrong_patch} demo_caught={wrong_caught} "
           f"file_changed={sha256_hex(wrong_doc_path.read_bytes()) != wrong_before}",
           wrong_res)

    stale_ops = copy.deepcopy(trim_request)
    stale_ops["operations"][0]["expected_duration"] = {
        "num": "60", "den": "1", "unit": "frames"}
    stale_ops_path = work / "stale-ops.json"
    stale_ops_path.write_text(json.dumps(stale_ops), encoding="utf-8")
    stale_doc_path = work / "stale.json"
    shutil.copyfile(basis, stale_doc_path)
    stale_before = stale_doc_path.read_bytes()
    stale_res = tool("open_timeline.edit", str(stale_doc_path),
                     "--ops", str(stale_ops_path), "--json")
    stale_body = _parse_json_stdout(stale_res) or {}
    stale_diags = ((stale_body.get("results") or [{}])[0].get("diagnostics") or [])
    checks["stale_refused_untouched"] = (
        stale_res["exit_code"] == 1
        and stale_body.get("status") == "refused"
        and stale_body.get("patch") is None
        and any(d.get("code") == "STALE_BASIS" for d in stale_diags)
        and stale_doc_path.read_bytes() == stale_before)
    record("7b", "stale-expected-duration",
           f"status={stale_body.get('status')} diagnostics={stale_diags} "
           f"untouched={stale_doc_path.read_bytes() == stale_before}", stale_res)

    replay_before = client.read_bytes()
    replay_res = tool("open_timeline.edit", str(client),
                      "--ops", str(TRIM_OPS_PATH), "--json")
    replay_body = _parse_json_stdout(replay_res) or {}
    replay_ok = replay_res["exit_code"] == 1 \
        and replay_body.get("status") == "refused" \
        and client.read_bytes() == replay_before
    checks["replay_refused_untouched"] = replay_ok
    record("7c", "replay-trim",
           f"status={replay_body.get('status')} untouched={client.read_bytes() == replay_before}",
           replay_res)
    checks["wrong_target_caught"] = bool(wrong_caught and checks["stale_refused_untouched"])

    # Step 8: OTIO comparisons, kept separate from the view steps.
    otio_detail = {"included": include_otio, "available": False}
    if include_otio:
        try:
            import opentimelineio  # noqa: F401
            otio_detail["available"] = True
            otio_detail["version"] = opentimelineio.__version__
        except ImportError:
            otio_detail["available"] = False
    if include_otio and otio_detail["available"]:
        otio_started = time.perf_counter()
        profiles = {}
        readbacks = {}
        for label, source_doc in (("basis", basis_doc), ("result", hand_doc),
                                  ("tiny", load_json(TINY_PATH))):
            profile = build_otio_profile(source_doc)
            path = work / f"{label}.otio"
            path.write_text(json.dumps(profile, ensure_ascii=False, indent=2),
                            encoding="utf-8")
            profiles[label] = path
            readbacks[label] = stock_readback(path)
            track_summary = [
                (t["name"], t["kind"], t["duration"],
                 [(i["name"], i["source_duration"],
                   i["active_media_reference_key"]) for i in t["items"]])
                for t in readbacks[label]["tracks"]]
            record("8a", f"otio-stock-{label}",
                   f"timeline={readbacks[label]['timeline_duration']} "
                   f"tracks={track_summary} "
                   f"stacks={[s['name'] for s in readbacks[label]['stacks']]}")
        result_picture = readbacks["result"]["tracks"][0]
        basis_picture = readbacks["basis"]["tracks"][0]
        checks["otio_stock_ok"] = (
            [i["source_duration"] for i in basis_picture["items"]] == [72.0, 72.0]
            and [i["source_duration"] for i in result_picture["items"]]
            == [72.0, 60.0, 12.0]
            and result_picture["items"][2]["type"] == "Gap"
            and readbacks["result"]["tracks"][1]["duration"] == 144.0
            and readbacks["result"]["timeline_duration"] == 144.0)
        otio_detail["readbacks"] = readbacks

        # 8b: preserved intent through metadata.p, incl. stock round-trip.
        roundtrip_ok = True
        roundtrip_detail = {}
        for label, source_doc in (("basis", basis_doc), ("result", hand_doc),
                                  ("tiny", load_json(TINY_PATH))):
            direct = load_json(profiles[label])
            direct_ok = reconstruct_view(direct) == source_doc \
                and diagnose_profile(direct) == []
            via_stock = stock_roundtrip_profile(profiles[label])
            stock_ok = reconstruct_view(via_stock) == source_doc
            roundtrip_detail[label] = {"direct": direct_ok, "stock_roundtrip": stock_ok}
            roundtrip_ok = roundtrip_ok and direct_ok and stock_ok
            record("8b", f"otio-preserved-{label}",
                   f"direct={direct_ok} stock_roundtrip={stock_ok}")
        checks["otio_metadata_roundtrip"] = roundtrip_ok
        otio_detail["metadata_roundtrip"] = roundtrip_detail

        # 8ci: native-only trim (range changed, metadata.p untouched).
        native_profile = load_json(profiles["result"])
        u2_clip = native_profile["children"][0]["tracks"]["children"][0]["children"][1]
        u2_clip["source_range"]["duration"]["value"] = 48.0
        native_path = work / "native-only.otio"
        native_path.write_text(json.dumps(native_profile, ensure_ascii=False),
                               encoding="utf-8")
        native_stock = stock_readback(native_path)
        native_diags = diagnose_profile(native_profile)
        native_preserved = reconstruct_view(native_profile) == hand_doc
        checks["native_only_detected"] = bool(native_diags) and native_preserved
        otio_detail["native_only"] = {
            "stock_picture_duration": native_stock["tracks"][0]["duration"],
            "diagnostics": native_diags,
            "original_preserved_by_metadata": native_preserved,
        }
        record("8ci", "otio-native-only-trim",
               f"stock_picture_duration={native_stock['tracks'][0]['duration']} "
               f"diagnostics={native_diags} preserved={native_preserved}")

        # 8cii: stripped pin -- metadata.p removed from the pinned clip.
        stripped_profile = build_otio_profile(load_json(TINY_PATH))
        pinned_clip = stripped_profile["children"][0]["tracks"]["children"][0]["children"][0]
        pin_before = copy.deepcopy(pinned_clip["metadata"]["p"].get("pins"))
        pinned_clip["metadata"] = {}
        stripped_path = work / "stripped.otio"
        stripped_path.write_text(json.dumps(stripped_profile, ensure_ascii=False),
                                 encoding="utf-8")
        stripped_stock = stock_readback(stripped_path)
        stripped_diags = diagnose_profile(stripped_profile)
        try:
            reconstruct_view(stripped_profile)
            stripped_recovered = True
        except ProfileMetadataMissing:
            stripped_recovered = False
        checks["stripped_pin_detected"] = bool(stripped_diags) \
            and not stripped_recovered
        otio_detail["stripped_pin"] = {
            "pin_before": pin_before,
            "stock_clips": stripped_stock["tracks"][0]["items"],
            "diagnostics": stripped_diags,
            "recovered": stripped_recovered,
            "undetectable_without_profile_reader":
                "stock reader shows name/range/active key only; the pin, "
                "its digest claim, speed, in-point and definition are gone",
        }
        record("8cii", "otio-stripped-pin",
               f"pin_before={pin_before} diagnostics={[d['path'] for d in stripped_diags]} "
               f"recovered={stripped_recovered} "
               f"stock_u1={stripped_stock['tracks'][0]['items'][0]}")
        otio_detail["elapsed_ms"] = round(
            (time.perf_counter() - otio_started) * 1000, 1)
        record("8", "otio-total",
               f"elapsed_ms={otio_detail['elapsed_ms']}")
    elif include_otio:
        record("8", "otio",
               "SKIPPED: opentimelineio not installed (install 0.18.1 "
               "into a throwaway venv to run this step)")
    else:
        record("8", "otio", "SKIPPED: --skip-otio")

    # Step 9: strict reader refuses duplicate keys and NaN.
    strict_detail = {}
    strict_ok = True
    dup_text = BASIS_PATH.read_text(encoding="utf-8").replace(
        '"schema_version": 0,', '"schema_version": 0, "schema_version": 0,', 1)
    nan_text = BASIS_PATH.read_text(encoding="utf-8").replace(
        '"sample_rate": 48000', '"sample_rate": NaN', 1)
    for label, text in (("duplicate-key", dup_text), ("nan", nan_text)):
        path = work / f"strict-{label}.json"
        path.write_text(text, encoding="utf-8")
        res = tool("open_timeline.text", "validate", str(path), "--json")
        body = _parse_json_stdout(res) or {}
        diags = body.get("diagnostics") or []
        ok = res["exit_code"] == 1 and any(
            d.get("code") == "INVALID_SCHEMA" for d in diags)
        strict_ok = strict_ok and ok
        strict_detail[label] = {"exit_code": res["exit_code"],
                                "diagnostics": diags}
        record(9, f"strict-{label}",
               f"refused={ok} diagnostics={diags}", res)
    checks["strict_refused"] = strict_ok

    core_checks = [
        "hand_valid", "inspect_expected", "client_applied", "semantic_equal",
        "scoped_only_u2", "second_reader_ok", "render_ok", "score_untouched",
        "wrong_target_caught", "stale_refused_untouched",
        "replay_refused_untouched", "strict_refused",
    ]
    otio_checks = ["otio_stock_ok", "otio_metadata_roundtrip",
                   "native_only_detected", "stripped_pin_detected"]
    report = {
        "workdir": str(work),
        "kept_workdir": not owns_workdir,
        "astrid_on_path": astrid,
        "steps": steps,
        "checks": checks,
        "core_passed": all(checks.get(name) for name in core_checks),
        "core_checks": core_checks,
        "otio_checks": otio_checks,
        "otio": otio_detail,
        "inspected": {str(k): v for k, v in inspected.items()},
        "hand_diff": hand_diff,
        "client_patch": client_patch,
        "changed_ids": changed_ids,
        "basis_to_client_differing_lines": differing,
        "hand_bytes_equal_client": hand.read_bytes() == client.read_bytes(),
        "second_reader": second,
        "render": render_detail,
        "wrong_target": {
            "client_status": wrong_body.get("status"),
            "changed_ids": wrong_changed,
            "patch": wrong_patch,
            "demo_caught": bool(wrong_caught),
        },
        "strict": strict_detail,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    }
    if otio_detail["available"]:
        report["otio_passed"] = all(checks.get(name) for name in otio_checks)
    log(f"[summary] core_passed={report['core_passed']} "
        f"otio={'passed' if report.get('otio_passed') else 'skipped/failed'} "
        f"total={report['elapsed_ms']} ms workdir={work}")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="portable-edit-demo",
        description="OCD-9c portable-edit demonstration (no Astrid).")
    parser.add_argument("--workdir", default=None,
                        help="use this directory instead of a fresh temp dir")
    parser.add_argument("--skip-otio", action="store_true",
                        help="skip the stock-OTIO comparisons (step 8)")
    args = parser.parse_args(argv)
    report = run_demo(args.workdir, include_otio=not args.skip_otio)
    if not report["core_passed"]:
        return 1
    if report["otio"]["included"] and report["otio"]["available"] \
            and not report.get("otio_passed"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
