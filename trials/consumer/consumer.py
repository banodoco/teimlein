"""Independent minimal reader/editor for the OCD-11 consumer trial.

Written ONLY from ``spec/contract.md`` and the published docs
(``docs/COMPATIBILITY.md``, ``docs/VERSIONING.md``,
``docs/RELEASE-CHECKLIST.md``, ``README.md`` and ``examples/``).
It imports nothing from the reference implementation and copies no
code from it. Standard library only.

What it implements, by contract section:

- Section 1 frozen versions: reject anything else (``INVALID_SCHEMA``).
- Section 3.1 wire rationals as exact :class:`fractions.Fraction`.
- Section 6.1 exact native-unit conversion and one quantisation per
  shared boundary (nearest, ties toward later time).
- Section 6.3 per-track sequential windows and one derived trailing
  gap per track whose authored sum is short of the film duration.
- Section 6.4 one nested level: film use -> definition body clips.
- Section 6.5 effective status (item, else track/body, else output).
- Section 7 definition indexing by ``(definition, revision)`` before
  resolution; identical vs conflicting duplicates distinguished.
- Section 8 selection precedence pin > local > composition >
  document > default, no fall-through, no clamping, digest claims.
- Section 8.4 resolver result shape.
- Section 9/10 capability scan: effect kinds other than ``gain``
  are ``UNSUPPORTED_EFFECT``; a required producer claim in an
  ``extensions`` object is ``UNSUPPORTED_PRODUCER``. The recognised
  claim shape is the exact ``vendor.producer`` key carrying boolean
  ``required: true`` (see SCORECARD finding UF-5: the contract does
  not name this key/shape, so this one recognition rule had to be
  taken from the shipped example/test surface, not the spec text).
- Section 5 stock OTIO outline: parse an OTIO JSON profile with no
  ``metadata.p`` interpretation at all, reporting only what native
  fields carry (names, kinds, float durations, media references).

It deliberately does not implement: media access, digest-of-bytes
verification (recorded digests are reported, bytes are never read),
producer execution, rendering, OTIO profile reading, or batch
application. Batch requests are built by the run script and applied
only by the documented CLI, as a user would.
"""

from __future__ import annotations

import json
import math
import re
from fractions import Fraction
from pathlib import Path

__all__ = [
    "ConsumerError",
    "load_view",
    "rat",
    "wire",
    "to_native",
    "quantise",
    "index_definitions",
    "definition_conflicts",
    "resolve_all",
    "track_windows",
    "body_segments",
    "source_at",
    "predict_picture",
    "effective_status",
    "capability_scan",
    "outline",
    "stock_otio_outline",
    "structural_identity",
]

PROFILE_ID = "provisional.open-timeline/otio-profile@0"
OTIO_VERSION = "0.18.1"
_INT_RE = re.compile(r"^-?(0|[1-9][0-9]*)$")
_UNIT_FOR_FAMILY = {"picture": "frames", "audio": "samples"}


class ConsumerError(ValueError):
    """A consumer-side refusal carrying a Section 11 code."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(f"{code}: {message}")


# ---------------------------------------------------------------------------
# Section 3.1 rationals and Section 6.1 native conversion
# ---------------------------------------------------------------------------

def rat(wire):
    """Exact Fraction for one Section 3.1 rational object."""
    if not isinstance(wire, dict) or set(wire) != {"num", "den", "unit"}:
        raise ConsumerError("INVALID_SCHEMA", f"rational shape: {wire!r}")
    num, den = wire["num"], wire["den"]
    if not (isinstance(num, str) and isinstance(den, str)
            and _INT_RE.match(num or " ") and _INT_RE.match(den or " ")):
        raise ConsumerError("INVALID_SCHEMA", f"rational grammar: {wire!r}")
    if num == "-0" or den == "0":
        raise ConsumerError("INVALID_SCHEMA", f"rational value: {wire!r}")
    if den.startswith("-"):
        raise ConsumerError("INVALID_SCHEMA", f"negative denominator: {wire!r}")
    value = Fraction(int(num), int(den))
    return value


def wire(value, unit):
    """Wire rational for an exact Fraction (reduced, positive den)."""
    value = Fraction(value)
    return {"num": str(value.numerator), "den": str(value.denominator),
            "unit": unit}


def _fps(doc):
    return rat(doc["clock"]["fps"])


def _sample_rate(doc):
    return int(doc["clock"]["sample_rate"])


def to_native(wire_value, family, doc):
    """Convert one item time to its track/body native unit (Section 6.1)."""
    unit = wire_value["unit"]
    value = rat(wire_value)
    fps = _fps(doc)
    rate = _sample_rate(doc)
    if family == "picture":
        if unit == "frames":
            return value
        if unit == "seconds":
            return value * fps
    else:  # audio, native samples per channel
        if unit == "samples":
            return value
        if unit == "seconds":
            return value * rate
        if unit == "frames":
            return value * rate / fps
    raise ConsumerError("INVALID_SCHEMA",
                        f"unit {unit!r} not valid for {family} items")


def quantise(value):
    """Quantise one shared boundary: nearest native unit, ties later."""
    return math.floor(Fraction(value) + Fraction(1, 2))


def _member_family(member):
    return "picture" if "frames" in member else "audio"


def _member_extent_native(member, family, doc):
    key = "frames" if family == "picture" else "samples"
    if key not in member:
        return None
    return to_native(member[key], family, doc)


# ---------------------------------------------------------------------------
# Loading and Section 1 / Section 7 indexing
# ---------------------------------------------------------------------------

def load_view(source):
    """Load one editable view (path or dict); check frozen versions."""
    if isinstance(source, dict):
        doc = source
    else:
        doc = json.loads(Path(source).read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ConsumerError("INVALID_SCHEMA", "document must be an object")
    if doc.get("schema_version") != 0 or isinstance(doc.get("schema_version"), bool):
        raise ConsumerError("INVALID_SCHEMA",
                            f"schema_version {doc.get('schema_version')!r} != 0")
    if doc.get("profile_id") != PROFILE_ID:
        raise ConsumerError("INVALID_SCHEMA",
                            f"profile_id {doc.get('profile_id')!r}")
    if doc.get("otio_version") != OTIO_VERSION:
        raise ConsumerError("INVALID_SCHEMA",
                            f"otio_version {doc.get('otio_version')!r}")
    return doc


def definition_conflicts(doc):
    """Duplicated (definition, revision) keys (Section 7).

    Returns one entry per duplicated key: identical when every body
    under the key is deep-equal, else conflicting.
    """
    by_key = {}
    for i, defn in enumerate(doc["definitions"]):
        by_key.setdefault((defn["id"], defn["revision"]), []).append((i, defn))
    conflicts = []
    for (def_id, revision), entries in by_key.items():
        if len(entries) < 2:
            continue
        bodies = [entry for _, entry in entries]
        identical = all(body == bodies[0] for body in bodies[1:])
        conflicts.append({
            "definition": def_id,
            "revision": revision,
            "kind": "identical_duplicate" if identical else "conflicting_duplicate",
            "paths": [f"definitions[{i}]" for i, _ in entries],
            "count": len(entries),
        })
    return conflicts


def index_definitions(doc):
    conflicts = definition_conflicts(doc)
    if conflicts:
        first = conflicts[0]
        raise ConsumerError(
            "DEFINITION_CONFLICT",
            f"{first['kind']} for ({first['definition']}, {first['revision']})")
    return {(d["id"], d["revision"]): d for d in doc["definitions"]}


def _defaults_map(doc):
    """(definition, family) -> default record; differing dup conflicts."""
    result = {}
    for record in doc.get("defaults", []):
        key = (record["definition"], record["family"])
        if key in result and result[key] != record:
            raise ConsumerError(
                "CONFLICTING_SELECTION",
                f"two differing defaults for {key[0]}/{key[1]}")
        result[key] = record
    return result


# ---------------------------------------------------------------------------
# Section 6.3 track windows, Section 6.4 body segments, Section 6.5 status
# ---------------------------------------------------------------------------

def effective_status(item, track_or_body_status=None):
    """First explicit status on the item, else parent, else output."""
    if item is not None and item.get("status") is not None:
        return item["status"]
    if track_or_body_status is not None:
        return track_or_body_status
    return "output"


def track_windows(doc):
    """Sequential windows per track plus one derived trailing gap each.

    Returns dicts: placement, track_id, track_index, family, item_id,
    kind (use/gap/gap-trailing), start/end (quantised native ints),
    status (effective), item (raw authored item or None for derived).
    """
    windows = []
    for track_index, track in enumerate(doc["film"]["tracks"]):
        family = track["family"]
        duration_native = to_native(doc["film"]["duration"], family, doc) \
            if not (family == "audio"
                    and doc["film"]["duration"]["unit"] == "samples") \
            else rat(doc["film"]["duration"])
        total = Fraction(0)
        for item in track["items"]:
            length = to_native(item["duration"], family, doc)
            start = quantise(total)
            total += length
            end = quantise(total)
            placement = f"{doc['film']['id']}/{track['id']}/{item['item_id']}"
            windows.append({
                "placement": placement,
                "track_id": track["id"],
                "track_index": track_index,
                "family": family,
                "item_id": item["item_id"],
                "kind": item["kind"],
                "start": start,
                "end": end,
                "status": effective_status(item, track.get("status")),
                "item": item,
            })
        if total > duration_native:
            raise ConsumerError(
                "INVALID_TIME",
                f"track {track['id']} items overrun the film duration")
        if total < duration_native:
            windows.append({
                "placement": f"{doc['film']['id']}/{track['id']}/gap/trailing",
                "track_id": track["id"],
                "track_index": track_index,
                "family": family,
                "item_id": "gap/trailing",
                "kind": "gap-trailing",
                "start": quantise(total),
                "end": quantise(duration_native),
                "status": effective_status(None, track.get("status")),
                "item": None,
            })
    return windows


def body_segments(doc, definition):
    """Body items of one definition revision with body-native windows."""
    members = {m["id"]: m for m in definition["members"]}
    family = _member_family(definition["members"][0]) if definition["members"] else None
    segments = []
    total = Fraction(0)
    for item in definition["body"]["items"]:
        length = to_native(item["duration"], family, doc)
        start = total
        total += length
        segments.append({
            "item": item,
            "item_id": item["item_id"],
            "kind": item["kind"],
            "member": item.get("member"),
            "start": quantise(start),
            "end": quantise(total),
            "start_exact": start,
            "end_exact": total,
            "in_native": to_native(item["in"], family, doc) if "in" in item else None,
            "speed": rat(item["speed"]) if "speed" in item else None,
            "family": family,
            "members": members,
        })
    return segments


def _use_window(doc, window):
    """(body-window start, body-window end) exact for one use window."""
    item = window["item"]
    family = window["family"]
    in_native = to_native(item["in"], family, doc)
    length_native = to_native(item["duration"], family, doc)
    speed = rat(item["speed"])
    return in_native, in_native + length_native * speed, speed


def source_at(doc, window, position):
    """Source mapping at one parent-native position (Section 6.1).

    `position` is an int in the track native unit (film frame for
    picture, sample for audio). Returns dict with clip_id, member,
    source_index (floor of mapped source at the position start), and
    local (body position string form of the exact Fraction), or None
    when the position is outside the use or inside a body gap.
    """
    if window["kind"] != "use" or not (window["start"] <= position < window["end"]):
        return None
    item = window["item"]
    family = window["family"]
    index = index_definitions(doc)
    # The definition revision matters for the body; resolve it first.
    result = _resolve_one(doc, index, _defaults_map(doc), window)
    if result["status"] != "resolved":
        return {"placement": window["placement"], "status": "unresolved",
                "code": result.get("code"), "clip_id": None, "member": None,
                "source_index": None}
    definition = index[(result["definition"], result["revision"])]
    in_native, _body_end, use_speed = _use_window(doc, window)
    body_pos = in_native + Fraction(position - window["start"]) * use_speed
    for seg in body_segments(doc, definition):
        local = body_pos
        in_clip = (Fraction(seg["start"]) <= local < Fraction(seg["end"])) \
            if seg["kind"] == "clip" else False
        if seg["kind"] == "clip" and in_clip:
            member_pos = seg["in_native"] + (local - seg["start_exact"]) * seg["speed"]
            return {
                "placement": window["placement"],
                "status": "resolved",
                "clip_id": seg["item_id"],
                "member": seg["member"],
                "source_index": math.floor(member_pos),
                "local": str(local),
                "body_position_exact": local,
                "member_position_exact": member_pos,
            }
        if seg["kind"] == "gap" and Fraction(seg["start"]) <= local < Fraction(seg["end"]):
            return {"placement": window["placement"], "status": "resolved",
                    "clip_id": None, "member": None, "source_index": None,
                    "local": str(local), "body_position_exact": local,
                    "member_position_exact": None}
    return {"placement": window["placement"], "status": "resolved",
            "clip_id": None, "member": None, "source_index": None,
            "local": str(body_pos), "body_position_exact": body_pos,
            "member_position_exact": None}


# ---------------------------------------------------------------------------
# Section 8 resolution (precedence, digest claims, source envelope)
# ---------------------------------------------------------------------------

def _claim_state(pin):
    if "digest" not in pin:
        return ("absent",)
    if pin["digest"] is None:
        return ("null",)
    return ("value", pin["digest"])


def _unresolved(window, definition, source, code):
    return {
        "placement": window["placement"],
        "family": window["family"],
        "definition": definition,
        "revision": None,
        "member": None,
        "digest": None,
        "selection_source": source,
        "status": "unresolved",
        "source_range": None,
        "code": code,
    }


def _member_of(index, definition, revision, member_id):
    defn = index.get((definition, revision))
    if defn is None:
        return None, None
    for member in defn["members"]:
        if member["id"] == member_id:
            return defn, member
    return defn, None


def _finish(doc, index, window, definition, revision, member_id, source,
            pin=None):
    """Existence, family, digest-claim and envelope checks (8.3/5.3)."""
    family = window["family"]
    defn, member = _member_of(index, definition, revision, member_id)
    if defn is None or member is None:
        cause = "missing-definition" if defn is None else "missing-member"
        result = _unresolved(window, definition, source, "UNRESOLVED")
        result["cause"] = cause
        return result
    if _member_family(member) != family:
        result = _unresolved(window, definition, source, "UNRESOLVED")
        result["cause"] = "wrong-family-member"
        return result
    if pin is not None and "digest" in pin and pin["digest"] is None:
        return _unresolved(window, definition, source, "MISSING_DIGEST")
    if pin is not None and "digest" in pin and pin["digest"] is not None \
            and pin["digest"] != member["digest"]:
        return _unresolved(window, definition, source, "DIGEST_MISMATCH")
    # Source envelope: intersect body window with clips (Section 5.3).
    body_start, body_end, _speed = _use_window(doc, window)
    mapped = []
    for seg in body_segments(doc, defn):
        if seg["kind"] != "clip":
            continue
        lo = max(Fraction(body_start), seg["start_exact"])
        hi = min(Fraction(body_end), seg["end_exact"])
        if hi <= lo:
            continue
        if seg["member"] != member_id:
            result = _unresolved(window, definition, source, "UNRESOLVED")
            result["cause"] = "missing-member"
            return result
        mapped.append((
            seg["in_native"] + (lo - seg["start_exact"]) * seg["speed"],
            seg["in_native"] + (hi - seg["start_exact"]) * seg["speed"],
        ))
    if not mapped:
        return _unresolved(window, definition, source, "RANGE_EXCEEDS_MEMBER")
    env_start = quantise(min(lo for lo, _ in mapped))
    env_end = quantise(max(hi for _, hi in mapped))
    extent = _member_extent_native(member, family, doc)
    if extent is None or env_start < 0 or env_end > extent:
        return _unresolved(window, definition, source, "RANGE_EXCEEDS_MEMBER")
    unit = _UNIT_FOR_FAMILY[family]
    return {
        "placement": window["placement"],
        "family": family,
        "definition": definition,
        "revision": revision,
        "member": member_id,
        "digest": member["digest"],
        "selection_source": source,
        "status": "resolved",
        "source_range": {
            "start": wire(Fraction(env_start), unit),
            "duration": wire(Fraction(env_end - env_start), unit),
            "unit": unit,
        },
    }


def _resolve_one(doc, index, defaults, window):
    item = window["item"]
    family = window["family"]
    definition = item["definition"]
    # 1. Local pin.
    pins = [p for p in (item.get("pins") or []) if p.get("family") == family]
    if pins:
        claims = {(p["definition"], p["revision"], p["member"], _claim_state(p))
                  for p in pins}
        if len(claims) > 1:
            return _unresolved(window, definition, None, "CONFLICTING_SELECTION")
        pin = pins[0]
        return _finish(doc, index, window, pin["definition"], pin["revision"],
                       pin["member"], "local-pin", pin=pin)
    # 2. Local selection.
    locals_ = [s for s in (item.get("selections") or []) if s.get("family") == family]
    if locals_:
        members = {s["member"] for s in locals_}
        if len(members) > 1:
            return _unresolved(window, definition, None, "CONFLICTING_SELECTION")
        default = defaults.get((definition, family))
        if default is None:
            result = _unresolved(window, definition, "local-selection", "UNRESOLVED")
            result["cause"] = "no-selection"
            return result
        return _finish(doc, index, window, definition, default["revision"],
                       locals_[0]["member"], "local-selection")
    # Candidate revision for steps 3-5.
    doc_sels = [s for s in (doc["film"].get("selections") or [])
                if s.get("family") == family and s.get("definition") == definition]
    doc_claims = {(s["revision"], s["member"]) for s in doc_sels}
    if len(doc_claims) > 1:
        return _unresolved(window, definition, None, "CONFLICTING_SELECTION")
    doc_sel = doc_sels[0] if doc_sels else None
    default = defaults.get((definition, family))
    candidate_revision = doc_sel["revision"] if doc_sel else (
        default["revision"] if default else None)
    # 3. Composition selection within the candidate revision.
    if candidate_revision is not None:
        defn = index.get((definition, candidate_revision))
        if defn is not None:
            comp = [s for s in (defn.get("selections") or [])
                    if s.get("family") == family]
            if comp:
                members = {s["member"] for s in comp}
                if len(members) > 1:
                    return _unresolved(window, definition, None,
                                       "CONFLICTING_SELECTION")
                return _finish(doc, index, window, definition, candidate_revision,
                               comp[0]["member"], "composition-selection")
    # 4. Document selection.
    if doc_sel is not None:
        return _finish(doc, index, window, definition, doc_sel["revision"],
                       doc_sel["member"], "document-selection")
    # 5. Family default.
    if default is not None:
        return _finish(doc, index, window, definition, default["revision"],
                       default["member"], "family-default")
    result = _unresolved(window, definition, None, "UNRESOLVED")
    result["cause"] = "no-selection"
    return result


def resolve_all(doc):
    """One Section 8.4 result per use, in track order then item order."""
    index = index_definitions(doc)
    defaults = _defaults_map(doc)
    return [_resolve_one(doc, index, defaults, w)
            for w in track_windows(doc) if w["kind"] == "use"]


def predict_picture(doc, frame):
    """Topmost output picture contributor at one film frame.

    Later film tracks draw above earlier ones (Section 5.1 stack
    order as restated in docs/COMPATIBILITY.md). A gap on any layer
    is transparent here: black is produced by the sole picture layer
    rule (Section 6.3) only when no layer below contributes. Returns
    the source_at dict of the winning use, or None for black.
    """
    winner = None
    for window in track_windows(doc):
        if window["family"] != "picture" or window["kind"] != "use":
            continue
        if window["status"] != "output":
            continue
        hit = source_at(doc, window, frame)
        if hit is not None and hit.get("source_index") is not None:
            winner = hit
    return winner


# ---------------------------------------------------------------------------
# Sections 9-10 capability scan (reported separately, never executed)
# ---------------------------------------------------------------------------

def _walk_nodes(doc):
    """(raw node, path) pairs that may carry extensions or effects."""
    yield doc, ""
    yield doc["film"], "film"
    for ti, track in enumerate(doc["film"]["tracks"]):
        yield track, f"film/tracks[{ti}]"
        for ii, item in enumerate(track["items"]):
            yield item, f"film/tracks[{ti}]/items[{ii}]"
    for di, defn in enumerate(doc["definitions"]):
        yield defn, f"definitions[{di}]"
        for ii, item in enumerate(defn["body"]["items"]):
            yield item, f"definitions[{di}]/body/items[{ii}]"


def capability_scan(doc):
    """UNSUPPORTED_EFFECT / UNSUPPORTED_PRODUCER diagnostics (Section 7.6)."""
    diags = []
    for node, path in _walk_nodes(doc):
        effects = node.get("effects") if isinstance(node, dict) else None
        for effect in effects or []:
            if effect.get("kind") != "gain":
                diags.append({
                    "stage": "capability", "code": "UNSUPPORTED_EFFECT",
                    "path": f"{path}/effects" if path else "effects",
                    "expected": "gain effect only (Section 9.1)",
                    "actual": effect.get("kind"),
                    "remedy": "remove it or use a conforming renderer claim without it",
                })
        extensions = node.get("extensions") if isinstance(node, dict) else None
        if isinstance(extensions, dict):
            claim = extensions.get("vendor.producer")
            if isinstance(claim, dict) and claim.get("required") is True:
                diags.append({
                    "stage": "capability", "code": "UNSUPPORTED_PRODUCER",
                    "path": f"{path}/extensions/vendor.producer" if path
                            else "extensions/vendor.producer",
                    "expected": "no required producer claim",
                    "actual": claim,
                    "remedy": "strip the claim for a render claim",
                })
    diags.sort(key=lambda d: (d["path"], d["code"]))
    return diags


# ---------------------------------------------------------------------------
# Outline and structural identity (for comparison with reference tools)
# ---------------------------------------------------------------------------

def outline(doc):
    windows = track_windows(doc)
    tracks = []
    for ti, track in enumerate(doc["film"]["tracks"]):
        own = [w for w in windows if w["track_index"] == ti]
        tracks.append({
            "track_id": track["id"],
            "family": track["family"],
            "items": len([w for w in own if w["kind"] != "gap-trailing"]),
            "uses": len([w for w in own if w["kind"] == "use"]),
            "gaps": len([w for w in own if w["kind"] == "gap"]),
            "derived_gaps": len([w for w in own if w["kind"] == "gap-trailing"]),
        })
    placements = [{"placement": w["placement"], "track_id": w["track_id"],
                   "definition": w["item"]["definition"]}
                  for w in windows if w["kind"] == "use"]
    for entry in placements:
        item = next(w["item"] for w in windows if w["placement"] == entry["placement"])
        if "name" in item:
            entry["name"] = item["name"]
    return {
        "document_id": doc["document_id"],
        "film_id": doc["film"]["id"],
        "duration": doc["film"]["duration"],
        "clock": doc["clock"],
        "tracks": tracks,
        "definitions": [{"definition": d["id"], "revision": d["revision"],
                         "members": [m["id"] for m in d["members"]],
                         "member_count": len(d["members"]),
                         "clips": len([i for i in d["body"]["items"]
                                       if i["kind"] == "clip"]),
                         "gaps": len([i for i in d["body"]["items"]
                                      if i["kind"] == "gap"])}
                        for d in doc["definitions"]],
        "defaults": [dict(d) for d in doc.get("defaults", [])],
        "placements": placements,
        "counts": {
            "tracks": len(doc["film"]["tracks"]),
            "definitions": len(doc["definitions"]),
            "members": sum(len(d["members"]) for d in doc["definitions"]),
            "defaults": len(doc.get("defaults", [])),
            "track_items": sum(len(t["items"]) for t in doc["film"]["tracks"]),
            "body_items": sum(len(d["body"]["items"]) for d in doc["definitions"]),
            "placements": len(placements),
            "gaps": len([w for w in windows if w["kind"] == "gap"]),
            "derived_gaps": len([w for w in windows if w["kind"] == "gap-trailing"]),
        },
    }


def structural_identity(doc):
    """Identity facts an edit must preserve (Sections 7-8).

    Definition keys with bodies, defaults, pins/selections per use,
    film extensions, and every item's identity fields. Durations and
    notes are excluded on purpose: a trim changes duration only.
    """
    uses = []
    for track in doc["film"]["tracks"]:
        for item in track["items"]:
            if item["kind"] != "use":
                continue
            uses.append({
                "placement": f"{doc['film']['id']}/{track['id']}/{item['item_id']}",
                "definition": item["definition"],
                "in": item["in"],
                "speed": item["speed"],
                "pins": item.get("pins"),
                "selections": item.get("selections"),
            })
    return {
        "document_id": doc["document_id"],
        "film_id": doc["film"]["id"],
        "definition_keys": [(d["id"], d["revision"]) for d in doc["definitions"]],
        "definitions": doc["definitions"],
        "defaults": doc.get("defaults", []),
        "film_extensions": doc["film"].get("extensions"),
        "uses": uses,
    }


# ---------------------------------------------------------------------------
# Stock OTIO reader: native fields only, metadata.p never consulted
# ---------------------------------------------------------------------------

def stock_otio_outline(profile):
    """What a reader that ignores metadata.p recovers from OTIO JSON.

    Native durations are the raw JSON numbers (binary64 floats);
    nothing is reconstructed into rationals.
    """
    def rng(node):
        sr = node.get("source_range") or {}
        dur = (sr.get("duration") or {}).get("value")
        start = (sr.get("start_time") or {}).get("value")
        return {"start": start, "duration": dur}

    children = profile.get("children") or []
    timeline = next((c for c in children
                     if c.get("OTIO_SCHEMA") == "Timeline.1"), {})
    tracks = []
    stack_node = timeline.get("tracks") or {}
    for track in stack_node.get("children") or []:
        items = []
        for child in track.get("children") or []:
            refs = child.get("media_references") or {}
            ref_summaries = []
            for key, ref in refs.items():
                ref_summaries.append({
                    "key": key,
                    "schema": ref.get("OTIO_SCHEMA"),
                    "target_url": ref.get("target_url"),
                    "available_range": rng({"source_range":
                                            ref.get("available_range")}),
                })
            items.append({
                "schema": child.get("OTIO_SCHEMA"),
                "name": child.get("name"),
                "source_range": rng(child),
                "active_media_reference_key":
                    child.get("active_media_reference_key"),
                "media_references": ref_summaries,
            })
        tracks.append({"name": track.get("name"), "kind": track.get("kind"),
                       "items": items})
    stacks = [{"name": c.get("name")} for c in children
              if c.get("OTIO_SCHEMA") == "Stack.1"]
    return {
        "collection_name": profile.get("name"),
        "timeline_name": timeline.get("name"),
        "tracks": tracks,
        "definition_stacks": [s["name"] for s in stacks],
    }


