"""OTIO 0.18.1 profile writer, reader and checker (Section 5).

One editable view (Section 4) serialises two ways. This module is
the production profile serialisation: :func:`write_profile` emits
the constrained OTIO ``SerializableCollection.1`` document, and
:func:`read_profile` / :func:`check_profile` recover and verify the
view. Stock OTIO opens the profile document, but only this reader
resolves pins, defaults, members and conflicts; "stock opens it" is
never "profile-valid" (Sections 2, 5.2). Standard library only: no
``opentimelineio`` import, no producer execution, no media access.

Native OTIO fields carry what stock readers need (names, source
ranges, track kinds, media locators, available ranges). Every other
fact and every optional-field presence lives verbatim in typed
``metadata.p`` objects, so view -> profile -> view is exact (Section
5.2). The checker recomputes the native projection from the
recovered facts alone and refuses a mismatch as ``INVALID_SCHEMA``;
a missing ``metadata.p`` (stripped or flattened) is refused the same
way. Reading never writes, so a rejected import retains the original
revision byte for byte. A flattened export keeps the native cut,
drops every ``metadata.p``, and is never labelled editable
(Sections 5.4, 10.3); :func:`readable_cut` reports what a stock
reader can see, which is a different claim from an editable round
trip. Layer order is view track order: later film tracks draw above
earlier ones.

Failed checks raise :class:`ProfileError` carrying Section 11
diagnostics; capability faults (unknown effect kinds, required
producer claims) never block a read and are reported separately,
exactly as in ``open_timeline.text`` validation.

Command line (``python3 -m open_timeline.otio_profile ...``):
``write VIEW.json [-o OUT.otio] [--overwrite]``, ``check FILE.otio``,
``read FILE.otio [-o VIEW.json] [--overwrite]`` and
``export-flattened VIEW.json [-o OUT.otio] [--overwrite]``.
Without ``-o`` the JSON text goes to stdout.  An existing ``-o``
target is refused before anything is written (exit 1,
``PRESERVATION_REQUIRED``) unless ``--overwrite`` is given, matching
the render CLI's refusal to write over existing output.  Exit
codes: 0 ok, 1 refused (Section 11 diagnostics as JSON on stderr,
nothing written), 2 unreadable (missing or unreadable input or
output path).  A refused import retains the original file byte
for byte.

Decisions
---------

The contract leaves the following open; each choice is the smallest
behaviour consistent with it.

1. Reader fault order: strict JSON and ``metadata.p`` presence and
   profile shape first (structure), then the recovered view through
   the Section 7 stages (so duplicated ``(definition, revision)``
   stacks report ``DEFINITION_CONFLICT`` with view paths, before any
   resolution), then the recomputed native projection.
2. Native cross-verification compares every field the writer emits
   (the recomputed tree as a subset of the actual tree). Extra
   native fields are inert optional data; a missing field is refused
   unless its expected value is an OTIO default (``None``, ``[]``,
   ``{}``, ``True``, ``""``), which stock serialisation may omit.
   Numbers compare by binary64 bit equality after parsing, so
   ``24``, ``24.0`` and ``Decimal("24.0")`` agree at native positions
   (Section 5.3); metadata numbers compare the same way.
3. Any placement the resolver leaves unresolved (no selection,
   missing target, digest-claim failure, range outside the member,
   a missing or wrong-family body member under its window, or no
   intersecting body clip) serialises with the single
   ``MissingReference.1`` placeholder of Section 5.2. The authored
   facts stay in ``metadata.p`` and round-trip exactly.
4. "Handles" are the source material outside a placed window: the
   ``in`` offset, member extent beyond the consumed window, and
   transition handles carried in extension data. They live in
   ``metadata.p`` (requires-convention); the native envelope alone
   cannot describe them, and internal cuts inside an envelope are
   export-only natively. See ``examples/interchange/MATRIX.md``.
5. ``loss_report`` classes follow Section 10.3. In a flattened
   export every requires-convention fact becomes export-only; an
   export that cannot validate (duplicate definitions, nesting past
   one level, native projection overflow) is refused whole.
6. A string source that starts with ``{`` is JSON text; any other
   string is a file path. ``bytes`` is JSON text.
7. ``readable_cut`` durations are stock sums of native
   ``source_range`` durations (consumed time), so at non-unit speed
   or across an internal body gap they differ from placed time and
   from the declared film duration. Its ``editable`` flag is the
   checker verdict on the same bytes.
8. Foreign native metadata on a profile node (any ``metadata`` key
   other than ``p`` on a ``Clip.2``, ``Gap.1``, ``Track.1``,
   ``Timeline.1``, ``Stack.1``, ``SerializableCollection.1`` or
   ``ExternalReference.1``, for example ``metadata.resolve``) is
   never silently dropped: the reader and checker refuse it whole
   with ``PRESERVATION_REQUIRED`` (Section 10.2), because a rewrite
   through this profile cannot carry it natively. Extra native
   fields outside ``metadata`` remain inert optional data
   (decision 2).
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from open_timeline import identity, text
from open_timeline.clock import Clock as ExactClock
from open_timeline.clock import Range as ExactRange
from open_timeline.resolve import capability_diagnostics as _capability

__all__ = [
    "ProfileError",
    "write_profile",
    "read_profile",
    "check_profile",
    "dumps_profile",
    "loss_report",
    "export_flattened",
    "readable_cut",
    "main",
]

_REMATCH = "recompute the native projection from metadata.p facts"


class ProfileError(ValueError):
    """A profile read, write or export failure with Section 11 diagnostics."""

    def __init__(self, *diagnostics, capability_diagnostics=()):
        self.diagnostics = [copy.deepcopy(d) for d in diagnostics]
        self.capability_diagnostics = copy.deepcopy(
            list(capability_diagnostics))
        self.diagnostic = self.diagnostics[0]
        super().__init__(
            f"{self.diagnostic['code']} {self.diagnostic['path']}: "
            f"{self.diagnostic['remedy']}")

    @property
    def code(self):
        return self.diagnostic["code"]


def _diag(stage, code, path, expected, actual, remedy, paths=None, kind=None):
    diagnostic = {"stage": stage, "code": code, "path": path}
    if paths is not None:
        diagnostic["paths"] = list(paths)
    if kind is not None:
        diagnostic["kind"] = kind
    diagnostic.update({"expected": copy.deepcopy(expected),
                       "actual": _plain(actual), "remedy": remedy})
    return diagnostic


def _plain(value):
    """Diagnostics carry JSON values; Decimals become numbers."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return copy.deepcopy(value)


def _sorted(diags):
    return sorted(
        diags,
        key=lambda d: (d["path"], d["code"], json.dumps(
            d["actual"], sort_keys=True, ensure_ascii=False, default=str)))


def _is_number(value):
    return isinstance(value, (int, float, Decimal)) \
        and not isinstance(value, bool)


def _finite(value):
    return math.isfinite(float(value))


def _nonfinite_diagnostics(value, path):
    """One diagnostic per non-finite number or non-string key, or none."""
    diags = []

    def walk(node, where):
        if isinstance(node, float):
            if not math.isfinite(node):
                diags.append(_diag(
                    "structure", "INVALID_SCHEMA", where or "document",
                    "a finite JSON number", repr(node),
                    "encode the number as a finite JSON number"))
        elif isinstance(node, Decimal):
            if not node.is_finite():
                diags.append(_diag(
                    "structure", "INVALID_SCHEMA", where or "document",
                    "a finite JSON number", str(node),
                    "encode the number as a finite JSON number"))
        elif isinstance(node, dict):
            for key, item in node.items():
                if not isinstance(key, str):
                    diags.append(_diag(
                        "structure", "INVALID_SCHEMA", where or "document",
                        "a string object key", repr(key),
                        "use string keys in every JSON object"))
                    continue
                walk(item, f"{where}/{key}" if where else key)
        elif isinstance(node, (list, tuple)):
            for index, item in enumerate(node):
                walk(item, f"{where}[{index}]")

    walk(value, path)
    return _sorted(diags)


def _parse_json_bytes(raw):
    try:
        return text.parse_text(raw)
    except text.TextParseError as exc:
        raise ProfileError(exc.diagnostic) from exc


def _load_source(source):
    """Decoded JSON from a mapping, JSON text/bytes, or a file path."""
    from collections.abc import Mapping
    if isinstance(source, Mapping):
        bad = _nonfinite_diagnostics(dict(source), "")
        if bad:
            raise ProfileError(*bad)
        return source
    if isinstance(source, (bytes, bytearray)):
        return _parse_json_bytes(bytes(source))
    if isinstance(source, Path) or isinstance(source, str):
        if isinstance(source, str) and source.lstrip().startswith("{"):
            return _parse_json_bytes(source)
        try:
            raw = Path(source).read_bytes()
        except OSError as exc:
            raise ProfileError(_diag(
                "structure", "INVALID_SCHEMA", "document",
                "readable profile or view file",
                exc.strerror or "unreadable",
                "supply a readable .json or .otio path")) from exc
        return _parse_json_bytes(raw)
    raise ProfileError(_diag(
        "structure", "INVALID_SCHEMA", "document",
        "decoded JSON object, JSON text, or a file path",
        type(source).__name__, "pass decoded JSON, JSON text, or a path"))


def _node(schema, name, data=None, **fields):
    node = {"OTIO_SCHEMA": schema, "name": name, "source_range": None,
            "effects": [], "markers": [], "enabled": True, "color": None,
            "metadata": {} if data is None else {"p": copy.deepcopy(data)}}
    node.update(fields)
    return node


def _family_of_member(member):
    return "picture" if "frames" in member else "audio"


def _extent_wire(member):
    return member["frames"] if "frames" in member else member["samples"]


class _Prepared:
    """One validated view with its exact layouts and resolutions."""

    def __init__(self, source):
        loaded = _load_source(source)
        if not isinstance(loaded, dict):
            raise ProfileError(_diag(
                "structure", "INVALID_SCHEMA", "document",
                "one editable view object", type(loaded).__name__,
                "supply one editable view JSON object"))
        self.raw = copy.deepcopy(loaded)
        result = text.validate_document(self.raw)
        if result.diagnostics:
            raise ProfileError(
                *result.diagnostics,
                capability_diagnostics=result.capability_diagnostics)
        self.document = result.document
        self.capability = list(result.capability_diagnostics)
        self.index = identity.build_index(self.document)
        try:
            self.clock = ExactClock.from_wire(self.raw["clock"])
        except ValueError as exc:
            code = str(exc)
            raise ProfileError(_diag(
                "time" if code == "INVALID_TIME" else "structure", code,
                "clock", "exact rational clock", code,
                "fix the named clock field")) from exc
        self.raw_by_key = {}
        for defn in self.raw["definitions"]:
            self.raw_by_key.setdefault((defn["id"], defn["revision"]), defn)
        self.placements = {p.path: p for p in self.index.placements}
        film_duration = self.raw["film"]["duration"]
        self.track_layouts = []
        for ti, track in enumerate(self.raw["film"]["tracks"]):
            try:
                self.track_layouts.append(
                    self.clock.track(track, film_duration))
            except ValueError as exc:
                code = str(exc)
                raise ProfileError(_diag(
                    "time" if code == "INVALID_TIME" else "structure", code,
                    f"film/tracks[{ti}]", "valid track times", code,
                    "correct the named time field")) from exc
        self.body_layouts = {}
        self.body_family = {}
        for defn in self.raw["definitions"]:
            key = (defn["id"], defn["revision"])
            family = _family_of_member(defn["members"][0])
            self.body_family[key] = family
            try:
                self.body_layouts[key] = self.clock.body(defn["body"], family)
            except ValueError as exc:
                code = str(exc)
                raise ProfileError(_diag(
                    "time" if code == "INVALID_TIME" else "structure", code,
                    "definitions", "valid body times", code,
                    "correct the named time field")) from exc
        self.resolutions = {}
        for ti, track in enumerate(self.raw["film"]["tracks"]):
            for ii, item in enumerate(track["items"]):
                if item["kind"] == "use":
                    path = identity.make_placement_path(
                        self.raw["film"]["id"], track["id"], item["item_id"])
                    self.resolutions[path] = self._resolve(
                        ti, ii, track, item, path)

    def member_raw(self, key, member_id):
        defn = self.raw_by_key.get((key[0], key[1]))
        if defn is None:
            return None
        for member in defn["members"]:
            if member["id"] == member_id:
                return member
        return None

    def _resolve(self, ti, ii, track, item, path):
        placement = self.placements[path]
        who = identity.resolve_identity(self.index, placement)
        info = {"who": who, "envelope": None, "segments": (),
                "layout": self.track_layouts[ti][ii], "item": item,
                "track": track, "internal_cuts": False}
        if who.status != "resolved":
            return info
        key = (who.definition, who.revision)
        defn = self.raw_by_key.get(key)
        member = self.member_raw(key, who.member)
        if defn is None or member is None:
            return info
        try:
            comp = self.clock.compose(
                info["layout"], defn["body"], _extent_wire(member))
        except ValueError as exc:
            if str(exc) == "RANGE_EXCEEDS_MEMBER":
                return info
            raise ProfileError(_diag(
                "time" if str(exc) == "INVALID_TIME" else "structure",
                str(exc), path, "composable placement times", str(exc),
                "correct the named time field")) from exc
        body_by_id = {b["item_id"]: b for b in defn["body"]["items"]}
        unit = "frames" if self.body_family[key] == "picture" else "samples"
        for segment in comp.segments:
            clip = body_by_id.get(segment.clip_id) or {}
            member_id = clip.get("member")
            found = self.member_raw(key, member_id) if member_id else None
            if found is None or _extent_wire(found)["unit"] != unit:
                return info
        info["envelope"] = comp.source
        info["segments"] = comp.segments
        window = info["layout"].consumed
        gap_hit = any(
            laid.kind == "gap"
            and laid.parent.start < window.end
            and window.start < laid.parent.end
            for laid in self.body_layouts[key])
        source_jumps = any(
            left.source.end != right.source.start
            for left, right in zip(comp.segments, comp.segments[1:]))
        info["internal_cuts"] = bool(
            gap_hit or source_jumps or len(comp.segments) > 1)
        return info

    def otio_range(self, span, family, path):
        try:
            return self.clock.otio_range(span, family)
        except ValueError as exc:
            raise ProfileError(_diag(
                "time", "INVALID_TIME", path,
                "native projection within binary64", str(exc),
                "correct the named time field")) from exc

    def native_span(self, wire, family, path):
        amount = self.clock.native(wire, family)
        return ExactRange(0, amount), amount


def _external_reference(prepared, key, member, path):
    data = {"definition": key[0], "revision": key[1],
            "member_id": member["id"], "digest": member["digest"]}
    for field in ("frames", "samples", "sample_rate"):
        if field in member:
            data[field] = copy.deepcopy(member[field])
    family = _family_of_member(member)
    span, _amount = prepared.native_span(_extent_wire(member), family, path)
    return {"OTIO_SCHEMA": "ExternalReference.1", "name": "",
            "target_url": member["locator"],
            "available_image_bounds": None,
            "available_range": prepared.otio_range(span, family, path),
            "metadata": {"p": data}}


def _missing_reference():
    return {"OTIO_SCHEMA": "MissingReference.1", "metadata": {},
            "name": "", "available_range": None,
            "available_image_bounds": None}


def _clip_node(prepared, item, name, reference, active, span, family, path):
    return _node(
        "Clip.2", name, item,
        source_range=prepared.otio_range(span, family, path),
        media_references={active: reference},
        active_media_reference_key=active)


def _gap_node(prepared, data, item_id, span, family, path):
    return _node("Gap.1", item_id, data,
                 source_range=prepared.otio_range(span, family, path))


def _write(prepared):
    raw = prepared.raw
    film = raw["film"]
    film_tracks = []
    for ti, track in enumerate(raw["film"]["tracks"]):
        family = track["family"]
        layouts = prepared.track_layouts[ti]
        children = []
        for ii, item in enumerate(track["items"]):
            path = f"film/tracks[{ti}]/items[{ii}]"
            if item["kind"] == "gap":
                span, _amount = prepared.native_span(
                    item["duration"], family, path)
                data = copy.deepcopy(item)
                data["derived"] = False
                children.append(_gap_node(
                    prepared, data, item["item_id"], span, family, path))
                continue
            info = prepared.resolutions[identity.make_placement_path(
                film["id"], track["id"], item["item_id"])]
            name = item.get("name", item["item_id"])
            if info["envelope"] is None:
                span, _amount = prepared.native_span(
                    item["duration"], family, path)
                children.append(_clip_node(
                    prepared, item, name, _missing_reference(),
                    "DEFAULT_MEDIA", span, family, path))
                continue
            who = info["who"]
            key = (who.definition, who.revision, who.member)
            member = prepared.member_raw(key, who.member)
            children.append(_clip_node(
                prepared, item, name,
                _external_reference(prepared, key, member, path),
                who.member, info["envelope"], family, path))
        if layouts and layouts[-1].derived:
            derived = layouts[-1]
            span = ExactRange(0, derived.parent.duration)
            children.append(_gap_node(
                prepared,
                {"item_id": "gap/trailing", "kind": "gap", "derived": True},
                "gap/trailing", span, family, f"film/tracks[{ti}]"))
        track_data = {"track_id": track["id"], "family": family}
        for optional in ("status", "extensions"):
            if optional in track:
                track_data[optional] = copy.deepcopy(track[optional])
        film_tracks.append(_node(
            "Track.1", track["id"], track_data,
            kind="Video" if family == "picture" else "Audio",
            children=children))
    film_data = {"film_id": film["id"],
                 "duration": copy.deepcopy(film["duration"]),
                 "defaults": copy.deepcopy(raw["defaults"])}
    for optional in ("selections", "extensions"):
        if optional in film:
            film_data[optional] = copy.deepcopy(film[optional])
    timeline = {"OTIO_SCHEMA": "Timeline.1", "name": film["id"],
                "metadata": {"p": film_data}, "global_start_time": None,
                "tracks": _node("Stack.1", "tracks", None,
                                children=film_tracks)}
    children = [timeline]
    for defn in raw["definitions"]:
        key = (defn["id"], defn["revision"])
        family = prepared.body_family[key]
        unit = "frames" if family == "picture" else "samples"
        layouts = prepared.body_layouts[key]
        body_children = []
        for ii, item in enumerate(defn["body"]["items"]):
            path = f"definitions/{defn['id']}@{defn['revision']}/body/items[{ii}]"
            if item["kind"] == "gap":
                span, _amount = prepared.native_span(
                    item["duration"], family, path)
                data = copy.deepcopy(item)
                data["derived"] = False
                body_children.append(_gap_node(
                    prepared, data, item["item_id"], span, family, path))
                continue
            full_key = (defn["id"], defn["revision"], item["member"])
            member = prepared.member_raw(full_key, item["member"])
            usable = member is not None \
                and _extent_wire(member)["unit"] == unit
            if not usable:
                span, _amount = prepared.native_span(
                    item["duration"], family, path)
                body_children.append(_clip_node(
                    prepared, item, item["item_id"], _missing_reference(),
                    "DEFAULT_MEDIA", span, family, path))
                continue
            body_children.append(_clip_node(
                prepared, item, item["item_id"],
                _external_reference(prepared, full_key, member, path),
                item["member"], layouts[ii].consumed, family, path))
        body_track = _node(
            "Track.1", "", None,
            kind="Video" if family == "picture" else "Audio",
            children=body_children)
        stack_data = {"definition": defn["id"],
                      "revision": defn["revision"],
                      "members": copy.deepcopy(defn["members"])}
        for optional in ("selections", "extensions"):
            if optional in defn:
                stack_data[optional] = copy.deepcopy(defn[optional])
        children.append(_node(
            "Stack.1", f"{defn['id']}@{defn['revision']}", stack_data,
            children=[body_track]))
    collection_data = {
        "schema_version": raw["schema_version"],
        "profile_id": raw["profile_id"],
        "otio_version": raw["otio_version"],
        "document_id": raw["document_id"],
        "clock": copy.deepcopy(raw["clock"]),
    }
    if "title" in raw:
        collection_data["title"] = raw["title"]
    return {"OTIO_SCHEMA": "SerializableCollection.1",
            "metadata": {"p": collection_data},
            "name": raw.get("title", raw["document_id"]),
            "children": children}


def write_profile(document):
    """Emit the Section 5 OTIO 0.18.1 profile dict for one decoded view.

    The input is never mutated. Blocking validation faults raise
    :class:`ProfileError`; capability faults (unknown effects,
    required producer claims) are preserved verbatim in
    ``metadata.p`` and do not block the write.
    """
    return _write(_Prepared(document))


def _meta(node):
    if isinstance(node, dict):
        metadata = node.get("metadata")
        if isinstance(metadata, dict) and isinstance(metadata.get("p"), dict):
            return metadata["p"]
    return None


def _shape_diags(profile):
    diags = []

    def need_p(node, path):
        if _meta(node) is None:
            diags.append(_diag(
                "structure", "INVALID_SCHEMA", path,
                "metadata.p present", "metadata.p absent",
                "restore metadata.p or refuse as profile reader"))

    def children_of(node, path):
        kids = node.get("children") if isinstance(node, dict) else None
        if not isinstance(kids, list):
            diags.append(_diag(
                "structure", "INVALID_SCHEMA", path,
                "children array", type(kids).__name__,
                "restore the OTIO child list"))
            return []
        return kids

    def item_children(node, path):
        for ci, child in enumerate(children_of(node, path)):
            cpath = f"{path}/children[{ci}]"
            need_p(child, cpath)
            refs = child.get("media_references") if isinstance(child, dict) else None
            if isinstance(child, dict) and child.get("OTIO_SCHEMA") == "Clip.2":
                if not isinstance(refs, dict):
                    diags.append(_diag(
                        "structure", "INVALID_SCHEMA",
                        f"{cpath}/media_references", "media_references object",
                        type(refs).__name__, "restore the clip media references"))
                    continue
                for rkey, ref in refs.items():
                    if isinstance(ref, dict) \
                            and ref.get("OTIO_SCHEMA") == "ExternalReference.1":
                        need_p(ref, f"{cpath}/media_references[{rkey}]")

    if not isinstance(profile, dict):
        return [_diag("structure", "INVALID_SCHEMA", "collection",
                      "SerializableCollection.1 object",
                      type(profile).__name__, "supply one OTIO profile object")]
    if profile.get("OTIO_SCHEMA") != "SerializableCollection.1":
        diags.append(_diag(
            "structure", "INVALID_SCHEMA", "collection",
            "SerializableCollection.1", profile.get("OTIO_SCHEMA"),
            "supply an OTIO 0.18.1 profile document"))
    need_p(profile, "collection")
    top = children_of(profile, "collection")
    if not top:
        return _sorted(diags)
    timeline = top[0]
    need_p(timeline, "children[0]")
    tracks = timeline.get("tracks") if isinstance(timeline, dict) else None
    if not isinstance(tracks, dict):
        diags.append(_diag(
            "structure", "INVALID_SCHEMA", "children[0]/tracks",
            "Stack.1 tracks object", type(tracks).__name__,
            "restore the timeline tracks stack"))
        tracks = {}
    for ti, track in enumerate(children_of(tracks, "children[0]/tracks")):
        tpath = f"children[0]/tracks/children[{ti}]"
        need_p(track, tpath)
        item_children(track, tpath)
    for si, stack in enumerate(top[1:], start=1):
        spath = f"children[{si}]"
        need_p(stack, spath)
        body = children_of(stack, spath)
        if len(body) != 1:
            diags.append(_diag(
                "structure", "INVALID_SCHEMA", spath,
                "exactly one body track", f"{len(body)} children",
                "restore the single definition body track"))
            continue
        item_children(body[0], f"{spath}/children[0]")
    return _sorted(diags)


def _recover_items(track_node):
    items = []
    for child in track_node.get("children") or []:
        data = copy.deepcopy(_meta(child) or {})
        if data.get("derived") is True:
            continue
        if data.get("kind") == "gap":
            data.pop("derived", None)
        items.append(data)
    return items


def _reconstruct(profile):
    doc = copy.deepcopy(_meta(profile))
    timeline = profile["children"][0]
    film = copy.deepcopy(_meta(timeline))
    defaults = film.pop("defaults")
    film_id = film.pop("film_id")
    film["tracks"] = []
    for track_node in timeline["tracks"].get("children") or []:
        track = copy.deepcopy(_meta(track_node))
        track["id"] = track.pop("track_id")
        track["items"] = _recover_items(track_node)
        film["tracks"].append(track)
    film["id"] = film_id
    doc["defaults"] = defaults
    doc["film"] = film
    doc["definitions"] = []
    for stack in profile["children"][1:]:
        defn = copy.deepcopy(_meta(stack))
        defn["id"] = defn.pop("definition")
        body_track = stack["children"][0]
        defn["body"] = {"items": _recover_items(body_track)}
        doc["definitions"].append(defn)
    return doc


def _numbers_equal(expected, actual):
    try:
        if not (_finite(expected) and _finite(actual)):
            return False
        return float(actual).hex() == float(expected).hex()
    except (OverflowError, ValueError):
        return False


def _is_default(value):
    return value is None or value is True \
        or (type(value) is str and value == "") \
        or (type(value) is list and not value) \
        or (type(value) is dict and not value)


def _mismatch(path, expected, actual):
    return _diag("structure", "INVALID_SCHEMA", path or "collection",
                _plain(expected), _plain(actual), _REMATCH)


def _subset_diffs(expected, actual, path, out):
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            out.append(_mismatch(path, expected, actual))
            return
        for key, value in expected.items():
            kpath = f"{path}/{key}" if path else key
            if key not in actual:
                if _is_default(value):
                    continue
                out.append(_mismatch(kpath, value, None))
                continue
            _subset_diffs(value, actual[key], kpath, out)
        return
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            out.append(_mismatch(path, expected, actual))
            return
        for index, (want, got) in enumerate(zip(expected, actual)):
            _subset_diffs(want, got, f"{path}[{index}]", out)
        return
    if isinstance(expected, bool):
        if actual is not expected:
            out.append(_mismatch(path, expected, actual))
        return
    if _is_number(expected) or _is_number(actual):
        if not (_is_number(expected) and _is_number(actual)) \
                or not _numbers_equal(expected, actual):
            out.append(_mismatch(path, expected, actual))
        return
    if type(actual) is not type(expected) or actual != expected:
        out.append(_mismatch(path, expected, actual))


_PROFILE_SCHEMAS = {
    "Clip.2", "Gap.1", "Track.1", "Timeline.1", "Stack.1",
    "SerializableCollection.1", "ExternalReference.1",
}


def _foreign_metadata_diags(profile):
    """Refusals for foreign native metadata on profile nodes (decision 8)."""
    diags = []

    def walk(node, path):
        if isinstance(node, dict):
            if node.get("OTIO_SCHEMA") in _PROFILE_SCHEMAS:
                metadata = node.get("metadata")
                if isinstance(metadata, dict):
                    for key in sorted(set(metadata) - {"p"}):
                        diags.append(_diag(
                            "operation", "PRESERVATION_REQUIRED",
                            f"{path}/metadata/{key}" if path
                            else f"metadata/{key}",
                            "metadata.p only on a profile node",
                            metadata[key],
                            "move the foreign metadata into a "
                            "metadata.p extensions envelope or keep "
                            "the original bytes"))
            for key, value in node.items():
                walk(value, f"{path}/{key}" if path else str(key))
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}[{index}]")

    walk(profile, "")
    return _sorted(diags)


def _analyze(source):
    """Profile tree, recovered view or None, blocking and capability diags."""
    try:
        profile = _load_source(source)
    except ProfileError as exc:
        return None, None, exc.diagnostics, []
    if not isinstance(profile, dict):
        return profile, None, [_diag(
            "structure", "INVALID_SCHEMA", "collection",
            "SerializableCollection.1 object", type(profile).__name__,
            "supply one OTIO profile object")], []
    shape = _shape_diags(profile)
    foreign = _foreign_metadata_diags(profile)
    if shape or foreign:
        return profile, None, _sorted(shape + foreign), []
    try:
        view = _reconstruct(profile)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        return profile, None, [_diag(
            "structure", "INVALID_SCHEMA", "collection",
            "recoverable metadata.p tree", str(exc),
            "restore metadata.p or refuse as profile reader")], []
    result = text.validate_document(view)
    if result.diagnostics:
        return profile, view, [copy.deepcopy(d)
                                for d in result.diagnostics], []
    try:
        expected = _write(_Prepared(view))
    except ProfileError as exc:
        return profile, view, exc.diagnostics, exc.capability_diagnostics
    diffs = []
    _subset_diffs(expected, profile, "", diffs)
    return profile, view, _sorted(diffs), list(result.capability_diagnostics)


def read_profile(source):
    """Recover the editable view from an OTIO profile, or refuse whole.

    Missing or stripped ``metadata.p``, native-projection mismatch,
    and every blocking view fault raise :class:`ProfileError` and
    return nothing, so the original revision is retained untouched.
    Capability faults alone (unknown effects, required producer
    claims) do not block the read.
    """
    _profile, view, blocking, capability = _analyze(source)
    if blocking:
        raise ProfileError(*blocking, capability_diagnostics=capability)
    return view


def check_profile(source):
    """Blocking Section 11 diagnostics for one profile; empty is valid.

    An empty list means the bytes are an editable profile round trip,
    which is a stronger claim than merely opening in stock OTIO.
    """
    _profile, _view, blocking, _capability = _analyze(source)
    return copy.deepcopy(blocking)


def _jsonable(value, path, diags):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return copy.deepcopy(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            diags.append(_diag("structure", "INVALID_SCHEMA", path,
                               "a finite JSON number", str(value),
                               "encode the number as a finite JSON number"))
            return 0
        return _plain(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            diags.append(_diag("structure", "INVALID_SCHEMA", path,
                               "a finite JSON number", repr(value),
                               "encode the number as a finite JSON number"))
            return 0.0
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if not isinstance(key, str):
                diags.append(_diag("structure", "INVALID_SCHEMA", path,
                                   "a string object key", repr(key),
                                   "use string keys in every JSON object"))
                continue
            out[key] = _jsonable(item, f"{path}/{key}" if path else key, diags)
        return out
    if isinstance(value, list):
        return [_jsonable(item, f"{path}[{index}]", diags)
                for index, item in enumerate(value)]
    diags.append(_diag("structure", "INVALID_SCHEMA", path,
                       "a JSON value", type(value).__name__,
                       "encode the profile as plain JSON values"))
    return None


def dumps_profile(profile):
    """Serialise one profile dict as strict JSON text (finite numbers)."""
    if not isinstance(profile, dict):
        raise ProfileError(_diag(
            "structure", "INVALID_SCHEMA", "collection",
            "SerializableCollection.1 object", type(profile).__name__,
            "supply one OTIO profile object"))
    diags = []
    plain = _jsonable(profile, "", diags)
    if diags:
        raise ProfileError(*_sorted(diags))
    return json.dumps(plain, ensure_ascii=False, indent=2,
                      allow_nan=False) + "\n"


def _wire_fraction(wire):
    return Fraction(int(wire["num"]), int(wire["den"]))


def _frame_exact(prepared, wire, family):
    amount = prepared.clock.native(wire, family)
    frames = amount if family == "picture" else amount * prepared.clock.fps \
        / prepared.clock.sample_rate
    try:
        projected = float(frames)
    except OverflowError:
        return False
    return math.isfinite(projected) and Fraction(projected) == frames


def loss_report(document, *, flattened=False):
    """Section 10.3 loss classification for one decoded view.

    Each entry names one fact instance, its view path, and its class
    in the target: ``exact``, ``requires-convention``,
    ``export-only`` or ``refused``. The profile target is OTIO JSON
    with the ``metadata.p`` convention; with ``flattened=True`` the
    target is the same JSON without the convention, so every
    requires-convention fact degrades to export-only. The report is
    labelled editable only for the profile form, and lossless only
    when every entry is exact. An unrepresentable document (the
    writer's blocking faults) refuses the whole export.
    """
    prepared = _Prepared(document)
    raw = prepared.raw
    entries = []

    def add(path, feature, profile_class, note=None):
        if flattened and profile_class != "exact":
            klass = "export-only"
        else:
            klass = profile_class
        entry = {"path": path, "feature": feature, "class": klass}
        if note is not None:
            entry["note"] = note
        entries.append(entry)

    def convention(path, feature, note=None):
        add(path, feature, "requires-convention", note)

    if "title" in raw:
        convention("title", "title",
                   "native name duplicates the title but cannot "
                   "distinguish present from document_id fallback")
    convention("clock/fps", "clock")
    convention("clock/sample_rate", "clock")
    add("film/tracks", "track-order", "exact")
    for i, defn in enumerate(raw["definitions"]):
        for j, _member in enumerate(defn["members"]):
            convention(f"definitions[{i}]/members[{j}]", "member")
        for j in range(len(defn.get("selections") or ())):
            convention(f"definitions[{i}]/selections[{j}]", "selection")
        if "extensions" in defn:
            convention(f"definitions[{i}]/extensions", "extensions")
        family = prepared.body_family[(defn["id"], defn["revision"])]
        _item_entries(prepared, defn["body"]["items"], family,
                      f"definitions[{i}]/body/items", add, convention,
                      key=(defn["id"], defn["revision"]))
    for i in range(len(raw["defaults"])):
        convention(f"defaults[{i}]", "default")
    film = raw["film"]
    for j in range(len(film.get("selections") or ())):
        convention(f"film/selections[{j}]", "selection")
    if "extensions" in film:
        convention("film/extensions", "extensions")
    for ti, track in enumerate(raw["film"]["tracks"]):
        family = track["family"]
        add(f"film/tracks[{ti}]/items", "item-order", "exact")
        if "status" in track:
            convention(f"film/tracks[{ti}]/status", "status")
        if "extensions" in track:
            convention(f"film/tracks[{ti}]/extensions", "extensions")
        _item_entries(prepared, track["items"], family,
                      f"film/tracks[{ti}]/items", add, convention,
                      track=track)
        layouts = prepared.track_layouts[ti]
        if layouts and layouts[-1].derived:
            convention(f"film/tracks[{ti}]", "derived-gap",
                       "stock readers cannot tell the derived "
                       "trailing gap from an authored gap")
    entries.sort(key=lambda e: (e["path"], e["feature"]))
    lossless = all(entry["class"] == "exact" for entry in entries)
    return {
        "format": "flattened OTIO JSON without the profile convention"
        if flattened else "OTIO 0.18.1 JSON profile (metadata.p)",
        "editable": not flattened,
        "editable_round_trip": not flattened,
        "lossless": lossless,
        "lossless_native": lossless,
        "entries": entries,
        "capability_diagnostics": copy.deepcopy(
            _capability(prepared.raw)),
    }


def _item_entries(prepared, items, family, parent_path, add, convention,
                  track=None, key=None):
    for ii, item in enumerate(items):
        path = f"{parent_path}[{ii}]"
        if "status" in item:
            convention(f"{path}/status", "status")
        if "extensions" in item:
            convention(f"{path}/extensions", "extensions")
        if item.get("effects"):
            convention(f"{path}/effects", "effect",
                       "native OTIO effects stay empty; the "
                       "declaration lives in metadata.p")
        if item["kind"] == "gap":
            klass = "exact" if _frame_exact(
                prepared, item["duration"], family) \
                else "requires-convention"
            add(f"{path}/duration", "gap-duration", klass)
            continue
        convention(f"{path}/speed", "speed",
                   "OTIO has no speed field; it is folded into the "
                   "consumed native range")
        convention(path, "source-range",
                   "the native duplicate is a binary64 envelope")
        speed = _wire_fraction(item["speed"])
        if speed != 1:
            convention(f"{path}/duration", "placed-duration",
                       "placed time is the authored parent duration; "
                       "stock readers see the consumed duration")
        in_amount = prepared.clock.native(item["in"], family)
        handle = in_amount > 0
        if item["kind"] == "clip":
            member = prepared.member_raw(key, item["member"]) \
                if key is not None else None
            if member is not None:
                extent = prepared.clock.native(_extent_wire(member), family)
                consumed_end = in_amount + prepared.clock.native(
                    item["duration"], family) * speed
                handle = handle or consumed_end < extent
        else:
            placement = identity.make_placement_path(
                prepared.raw["film"]["id"], track["id"], item["item_id"])
            info = prepared.resolutions.get(placement) or {}
            envelope = info.get("envelope")
            if envelope is not None:
                handle = handle or envelope.start > 0
                who = info["who"]
                member = prepared.member_raw(
                    (who.definition, who.revision), who.member)
                if member is not None:
                    extent = prepared.clock.native(
                        _extent_wire(member), family)
                    handle = handle or envelope.end < extent
                if info.get("internal_cuts"):
                    convention(
                        path, "internal-cuts",
                        "the native source envelope cannot describe "
                        "cuts or gaps inside the placed window")
        if handle:
            convention(path, "handles",
                       "source material outside the placed window "
                       "survives only through metadata.p facts")
        if item["kind"] == "use":
            name = item.get("name")
            if name is not None:
                convention(f"{path}/name", "display-name",
                           "native name duplicates it but never selects")
            for j in range(len(item.get("pins") or ())):
                convention(f"{path}/pins[{j}]", "pin",
                           "pin-versus-follow is invisible to stock readers")
            for j in range(len(item.get("selections") or ())):
                convention(f"{path}/selections[{j}]", "selection")
            if "note" in item:
                convention(f"{path}/note", "note")


def export_flattened(document):
    """Native OTIO cut with every ``metadata.p`` stripped.

    The result is a readable cut for stock tools, never an editable
    document: ``editable`` and ``lossless`` are both false, and the
    profile reader refuses the stripped bytes.
    """
    profile = _write(_Prepared(document))
    stripped = copy.deepcopy(profile)

    def strip(node):
        if isinstance(node, dict):
            if "OTIO_SCHEMA" in node and isinstance(node.get("metadata"), dict):
                node["metadata"] = {
                    k: v for k, v in node["metadata"].items() if k != "p"}
            for value in node.values():
                strip(value)
        elif isinstance(node, list):
            for value in node:
                strip(value)

    strip(stripped)
    return {
        "format": "flattened OTIO JSON without the profile convention",
        "profile": stripped,
        "loss_report": loss_report(document, flattened=True),
        "editable": False,
        "editable_round_trip": False,
        "lossless": False,
        "lossless_native": False,
    }


def _native_number(value):
    if _is_number(value) and _finite(value):
        return float(value)
    return None


def readable_cut(source):
    """What a stock reader sees: native names, kinds and ranges only.

    ``metadata.p`` is ignored for the cut itself. The ``editable``
    flag is the separate profile-checker verdict on the same bytes,
    so a readable cut and an editable round trip stay distinct
    claims: a native-only edit or a stripped profile still reads as
    a cut while failing the checker.
    """
    profile = _load_source(source)
    if not isinstance(profile, dict) \
            or profile.get("OTIO_SCHEMA") != "SerializableCollection.1" \
            or not isinstance(profile.get("children"), list) \
            or not profile["children"] \
            or profile["children"][0].get("OTIO_SCHEMA") != "Timeline.1":
        raise ProfileError(_diag(
            "structure", "INVALID_SCHEMA", "collection",
            "readable OTIO profile cut", type(profile).__name__,
            "supply an OTIO profile document a stock reader can open"))
    timeline = profile["children"][0]
    tracks_node = timeline.get("tracks") or {}
    tracks = []
    for track in tracks_node.get("children") or []:
        items = []
        total = 0.0
        for child in track.get("children") or []:
            span = child.get("source_range") or {}
            duration = _native_number((span.get("duration") or {}).get("value"))
            start = _native_number((span.get("start_time") or {}).get("value"))
            schema = child.get("OTIO_SCHEMA")
            items.append({
                "type": "Clip" if schema == "Clip.2" else
                "Gap" if schema == "Gap.1" else schema,
                "name": child.get("name"),
                "source_start": start,
                "source_duration": duration,
                "active_media_reference_key":
                    child.get("active_media_reference_key"),
            })
            if duration is not None:
                total += duration
        tracks.append({"name": track.get("name"), "kind": track.get("kind"),
                       "duration_frames": total, "items": items})
    stacks = []
    for stack in profile["children"][1:]:
        body = (stack.get("children") or [{}])[0]
        stacks.append({"name": stack.get("name"),
                       "track_kind": body.get("kind"),
                       "item_count": len(body.get("children") or [])})
    diagnostics = check_profile(profile)
    editable = not diagnostics
    return {
        "readable": True,
        "editable": editable,
        "editable_round_trip": editable,
        "timeline_name": timeline.get("name"),
        "timeline_duration_frames": max(
            (track["duration_frames"] for track in tracks), default=0.0),
        "tracks": tracks,
        "stacks": stacks,
        "diagnostics": diagnostics,
    }


# ---------------------------------------------------------------------------
# Command line: write / check / read / export-flattened
# ---------------------------------------------------------------------------

def _build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m open_timeline.otio_profile",
        description="Write, check, read and flatten OTIO 0.18.1 "
                    "profile documents (Section 5).")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="write a profile from a view")
    write.add_argument("path", help="editable view .json document")
    write.add_argument("-o", "--out", dest="output", default=None,
                       help="output .otio file (default: stdout)")
    write.add_argument("--overwrite", action="store_true",
                       help="replace an existing output file")
    check = sub.add_parser("check", help="check a profile document")
    check.add_argument("path", help="OTIO profile .otio document")
    read = sub.add_parser("read", help="recover the view from a profile")
    read.add_argument("path", help="OTIO profile .otio document")
    read.add_argument("-o", "--out", dest="output", default=None,
                      help="output view .json file (default: stdout)")
    read.add_argument("--overwrite", action="store_true",
                      help="replace an existing output file")
    flat = sub.add_parser(
        "export-flattened",
        help="export the native cut without metadata.p (never editable)")
    flat.add_argument("path", help="editable view .json document")
    flat.add_argument("-o", "--out", dest="output", default=None,
                      help="output .otio file (default: stdout)")
    flat.add_argument("--overwrite", action="store_true",
                      help="replace an existing output file")
    return parser


def _emit_diagnostics(diagnostics, stream):
    print(json.dumps(list(diagnostics), ensure_ascii=False, indent=2,
                     default=str), file=stream)


def _read_input(path):
    """Input bytes, or a Section 11 diagnostic for an unreadable path."""
    try:
        return Path(path).read_bytes(), None
    except OSError as exc:
        return None, _diag(
            "structure", "INVALID_SCHEMA", "document",
            "readable profile or view file",
            exc.strerror or "unreadable",
            "supply a readable .json or .otio path")


def _write_output(text_value, output, overwrite=False):
    """Exit code for writing: 0 written, 1 refused (exists), 2 unreadable.

    An existing output target is refused unchanged (exit 1) unless
    ``overwrite`` is set, matching the render CLI's OUTPUT_EXISTS
    refusal behaviour; the catalogued code used here is
    ``PRESERVATION_REQUIRED`` because overwriting would discard the
    existing file's contents.
    """
    if output is None:
        sys.stdout.write(text_value)
        return 0
    target = Path(output)
    if not overwrite and (target.exists() or target.is_symlink()):
        _emit_diagnostics([_diag(
            "operation", "PRESERVATION_REQUIRED", "output",
            "output path that does not exist, or --overwrite",
            f"existing output {str(target)!r}",
            "choose a different output path, remove the existing "
            "file, or pass --overwrite")], sys.stderr)
        return 1
    try:
        target.write_text(text_value, encoding="utf-8")
    except OSError as exc:
        _emit_diagnostics([_diag(
            "structure", "INVALID_SCHEMA", "output",
            "writable output file", exc.strerror or "unwritable",
            "supply a writable output path")], sys.stderr)
        return 2
    return 0


def main(argv=None):
    """CLI entry point; returns 0 ok, 1 refused, 2 unreadable."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    data, unreadable = _read_input(args.path)
    if unreadable is not None:
        _emit_diagnostics([unreadable], sys.stderr)
        return 2
    try:
        if args.command == "check":
            diagnostics = check_profile(data)
            if diagnostics:
                _emit_diagnostics(diagnostics, sys.stderr)
                return 1
            print("valid")
            return 0
        if args.command == "write":
            text_value = dumps_profile(write_profile(data))
        elif args.command == "read":
            view = read_profile(data)
            text_value = json.dumps(view, ensure_ascii=False, indent=2,
                                    allow_nan=False) + "\n"
        else:  # export-flattened
            text_value = dumps_profile(export_flattened(data)["profile"])
    except ProfileError as exc:
        _emit_diagnostics(exc.diagnostics or [exc.diagnostic], sys.stderr)
        return 1
    return _write_output(text_value, args.output,
                         overwrite=getattr(args, "overwrite", False))


if __name__ == "__main__":
    sys.exit(main())
