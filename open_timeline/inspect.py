"""Inexpensive inspection of one editable-view document (OCD-9a).

Queries run over decoded JSON (contract Section 4) through the
identity index (``open_timeline.identity``) and the exact clock
(``open_timeline.clock``). They are scoped: an outline counts what it
does not list, an at-frame query names only the contributing layer on
each track, a uses query lists only its matches, and an impact query
lists only the placements whose selection it concerns. Every result
carries ``returned`` and ``omitted`` counts so a reader can see what a
query did not return without receiving the whole timeline.

Run as ``python -m open_timeline.inspect PATH`` with one mode:
``--at FRAME``, ``--outline`` (the default), ``--uses`` with filters,
``--select-placement`` / ``--select-name``, or one ``--impact-*``
flag. ``--json`` emits one machine-readable object; failures emit one
Section 11 diagnostic object and exit nonzero. Positions are exact
integers in the track native unit (frames for picture, samples per
channel for audio), quantised once per boundary (Section 6.1).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from fractions import Fraction
from pathlib import Path

from open_timeline.clock import boundary
from open_timeline.clock import Clock as ExactClock
from open_timeline.identity import (
    ABSENT,
    InvalidSchemaError,
    PlacementPathError,
    build_index,
    find_placement,
    make_placement_path,
    parse_document,
    parse_placement_path,
    resolve_identity,
)

__all__ = [
    "DEFAULT_LIMIT",
    "InspectionError",
    "load_raw",
    "outline",
    "at_frame",
    "uses",
    "select_use",
    "impact",
    "main",
]

DEFAULT_LIMIT = 100


class InspectionError(ValueError):
    """An inspection failure carrying one Section 11 diagnostic."""

    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__(
            f"{diagnostic['code']} {diagnostic['path']}: "
            f"{diagnostic['remedy']}")

    @property
    def code(self):
        return self.diagnostic["code"]


def _diagnostic(stage, code, path, expected, actual, remedy, paths=None):
    diagnostic = {"stage": stage, "code": code, "path": path}
    if paths is not None:
        diagnostic["paths"] = list(paths)
    diagnostic.update({"expected": expected, "actual": actual,
                       "remedy": remedy})
    return diagnostic


def _fail(stage, code, path, expected, actual, remedy, paths=None):
    raise InspectionError(
        _diagnostic(stage, code, path, expected, actual, remedy,
                    paths=paths))


class _ObjectPairs:
    """One JSON object as ordered pairs, before duplicate checking."""

    __slots__ = ("pairs",)

    def __init__(self, pairs):
        self.pairs = pairs


class _RejectedLiteral:
    """A numeric literal the scan accepted but finite JSON forbids."""

    __slots__ = ("literal",)

    def __init__(self, literal):
        self.literal = literal


def _literal_actual(literal):
    if len(literal) <= 64:
        return literal
    return literal[:61] + "..."


def _parse_float_literal(text):
    value = float(text)
    return value if math.isfinite(value) else _RejectedLiteral(text)


def _parse_int_literal(text):
    try:
        return int(text)
    except ValueError:
        return _RejectedLiteral(text)


def _join_path(path, key):
    return f"{path}/{key}" if path else key


def _strict_plain(node, path):
    """Plain JSON from ``node``, failing closed on duplicate keys."""
    if isinstance(node, _RejectedLiteral):
        _fail("structure", "INVALID_SCHEMA", path or "document",
              "finite JSON number", _literal_actual(node.literal),
              "replace the nonfinite or overflowing number with a "
              "finite value")
    if isinstance(node, _ObjectPairs):
        seen = set()
        for key, _value in node.pairs:
            if key in seen:
                key_path = _join_path(path, key)
                count = sum(1 for k, _v in node.pairs if k == key)
                _fail("structure", "INVALID_SCHEMA", key_path,
                      "unique object keys", key,
                      "remove the duplicate key and keep one value",
                      paths=[key_path] * count)
            seen.add(key)
        return {key: _strict_plain(value, _join_path(path, key))
                for key, value in node.pairs}
    if isinstance(node, list):
        return [_strict_plain(value, f"{path}[{index}]")
                for index, value in enumerate(node)]
    return node


def _nonfinite_literal(value):
    if math.isnan(value):
        return "NaN"
    return "Infinity" if value > 0 else "-Infinity"


def _reject_nonfinite(node, path):
    """Fail closed on nonfinite numbers in already-decoded JSON."""
    if isinstance(node, float):
        if not math.isfinite(node):
            _fail("structure", "INVALID_SCHEMA", path or "document",
                  "finite JSON number", _nonfinite_literal(node),
                  "replace the nonfinite or overflowing number with a "
                  "finite value")
        return
    if isinstance(node, dict):
        for key, value in node.items():
            if not isinstance(key, str):
                _fail("structure", "INVALID_SCHEMA", path or "document",
                      "string object key",
                      key if isinstance(key, (int, float, bool))
                      or key is None else type(key).__name__,
                      "use string keys in every JSON object")
            _reject_nonfinite(value, _join_path(path, key))
        return
    if isinstance(node, (list, tuple)):
        for index, value in enumerate(node):
            _reject_nonfinite(value, f"{path}[{index}]")


def load_raw(path):
    """Load one editable-view JSON document from ``path`` as a dict.

    The text scan is strict: a duplicated key at any nesting level
    (after string unescaping, whatever the values) and any nonfinite
    numeric literal (``NaN``, ``Infinity``, or a finite-syntax literal
    that overflows, such as ``1e999``) fail closed with one structure
    diagnostic naming the JSON path. Finite numbers and strings that
    merely contain those characters are ordinary data.
    """
    source = Path(path)
    if source.suffix == ".otio":
        _fail("structure", "INVALID_SCHEMA", "document",
              "editable view (.json) document",
              "OTIO profile document (.otio)",
              "supply a .json editable view; this inspector does not "
              "read OTIO profile documents")
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        _fail("structure", "INVALID_SCHEMA", "document",
              "readable editable view file", exc.strerror or "unreadable",
              "supply a readable .json editable view path")
    decoder = json.JSONDecoder(
        object_pairs_hook=_ObjectPairs,
        parse_float=_parse_float_literal,
        parse_int=_parse_int_literal,
        parse_constant=_RejectedLiteral)
    try:
        scanned = decoder.decode(text)
        raw = _strict_plain(scanned, "")
    except json.JSONDecodeError as exc:
        _fail("structure", "INVALID_SCHEMA", "document",
              "one JSON document", f"invalid JSON at line {exc.lineno}",
              "fix the JSON syntax")
    except RecursionError:
        _fail("structure", "INVALID_SCHEMA", "document",
              "one JSON document", "nesting too deep",
              "reduce the nesting depth")
    if not isinstance(raw, dict):
        _fail("structure", "INVALID_SCHEMA", "document",
              "one JSON object", type(raw).__name__,
              "supply one editable view JSON object")
    return raw


def _check_limit(limit):
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        _fail("operation", "INVALID_RANGE", "limit",
              "nonnegative integer limit", limit,
              "correct the operation fields")
    return limit


class _Context:
    """Parsed document, identity index, exact clock, and track layouts."""

    def __init__(self, source):
        if isinstance(source, (str, Path)):
            source = load_raw(source)
        if not isinstance(source, dict):
            _fail("structure", "INVALID_SCHEMA", "document",
                  "decoded editable view object", type(source).__name__,
                  "pass decoded JSON or a .json path")
        try:
            _reject_nonfinite(source, "")
        except RecursionError:
            _fail("structure", "INVALID_SCHEMA", "document",
                  "decoded editable view object", "nesting too deep",
                  "reduce the nesting depth")
        self.raw = source
        try:
            self.document = parse_document(source)
        except RecursionError:
            _fail("structure", "INVALID_SCHEMA", "document",
                  "decoded editable view object", "nesting too deep",
                  "reduce the nesting depth")
        except InvalidSchemaError as exc:
            raise InspectionError(_diagnostic(
                "structure", "INVALID_SCHEMA", exc.path,
                "editable view per contract Section 4", str(exc),
                "fix the named field")) from exc
        self.index = build_index(self.document)
        try:
            self.clock = ExactClock.from_wire(source["clock"])
        except ValueError as exc:
            code = str(exc)
            stage = "time" if code == "INVALID_TIME" else "structure"
            raise InspectionError(_diagnostic(
                stage, code, "clock", "exact rational clock", code,
                "fix the named clock field")) from exc
        self._layouts = None
        self._compositions = {}
        self._resolutions = {}

    def layouts(self):
        """Per-track clock placements, including derived trailing gaps."""
        if self._layouts is None:
            duration = self.raw["film"]["duration"]
            laid = []
            for ti, track in enumerate(self.raw["film"]["tracks"]):
                try:
                    placed = self.clock.track(track, duration)
                except ValueError as exc:
                    code = str(exc)
                    stage = "time" if code == "INVALID_TIME" \
                        else "structure"
                    raise InspectionError(_diagnostic(
                        stage, code, f"film/tracks[{ti}]",
                        "valid track times", code,
                        "correct the named time field")) from exc
                laid.append(placed)
            self._layouts = tuple(laid)
        return self._layouts

    def resolution(self, placement):
        if placement.path not in self._resolutions:
            self._resolutions[placement.path] = resolve_identity(
                self.index, placement)
        return self._resolutions[placement.path]

    def raw_definition(self, definition_id, revision):
        for i, defn in enumerate(self.raw["definitions"]):
            if defn["id"] == definition_id \
                    and defn["revision"] == revision:
                return i, defn
        return None, None

    def composition(self, placement):
        """Selected body composition, or ``None`` with a failure code."""
        if placement.path in self._compositions:
            return self._compositions[placement.path]
        result = self._compose(placement)
        self._compositions[placement.path] = result
        return result

    def _compose(self, placement):
        who = self.resolution(placement)
        if who.status != "resolved":
            return None, who.code
        _, defn = self.raw_definition(who.definition, who.revision)
        if defn is None:
            return None, "UNRESOLVED"
        member = next((m for m in defn["members"]
                       if m["id"] == who.member), None)
        if member is None:
            return None, "UNRESOLVED"
        extent = member.get("frames") or member.get("samples")
        laid = self.layouts()[placement.track_index]
        use = laid[placement.item_index]
        try:
            return self.clock.compose(use, defn["body"], extent), None
        except ValueError as exc:
            return None, str(exc)


def _native_unit(family):
    return "frames" if family == "picture" else "samples"


def _range_dict(span, family):
    start, end = span.boundaries()
    return {"start": start, "end": end, "unit": _native_unit(family)}


def _placement_path(ctx, track_id, item_id):
    return make_placement_path(ctx.document.film.id, track_id, item_id)


def _summarize_use(ctx, placement):
    """One placement: stable IDs, film range, and source envelope."""
    who = ctx.resolution(placement)
    laid = ctx.layouts()[placement.track_index][placement.item_index]
    comp, code = ctx.composition(placement)
    if comp is not None:
        start, end = comp.source.boundaries()
        source_range = {"start": start, "duration": end - start,
                        "unit": _native_unit(placement.track_family)}
        status, fail_code = "resolved", None
    else:
        source_range = None
        status = "unresolved"
        fail_code = code or who.code
    summary = {
        "placement": placement.path,
        "track_id": placement.track_id,
        "track_index": placement.track_index,
        "family": placement.track_family,
        "item_id": placement.item_id,
        "item_index": placement.item_index,
        "definition": who.definition,
        "revision": who.revision,
        "member": who.member,
        "digest": who.digest,
        "selection_source": who.selection_source,
        "pinned": who.is_pinned,
        "item_status": laid.status,
        "kind": "use",
        "status": status,
        "film_range": _range_dict(laid.parent, placement.track_family),
        "source_range": source_range,
    }
    if placement.use.name is not ABSENT:
        summary["name"] = placement.use.name
    if fail_code is not None:
        summary["code"] = fail_code
    return summary


def _gap_summary(ctx, track, laid):
    family = track.family
    if laid.derived:
        path = f"{ctx.document.film.id}/{track.id}/gap/trailing"
    else:
        path = _placement_path(ctx, track.id, laid.item_id)
    return {
        "placement": path,
        "track_id": track.id,
        "family": family,
        "item_id": laid.item_id,
        "kind": "gap",
        "derived": laid.derived,
        "status": laid.status,
        "fill": "black" if family == "picture" else "silence",
        "film_range": _range_dict(laid.parent, family),
        "source_index": None,
    }


def outline(source, limit=DEFAULT_LIMIT):
    """Bounded document outline: counts plus capped listings.

    Listings (tracks, definitions, members, defaults, placements) are
    capped at ``limit`` entries each; ``omitted`` counts every object
    in those kinds that was not listed, with a per-kind breakdown.
    """
    ctx = _Context(source)
    _check_limit(limit)
    layouts = ctx.layouts()
    doc = ctx.document
    all_tracks = []
    for track, laid in zip(doc.film.tracks, layouts):
        all_tracks.append({
            "track_id": track.id, "family": track.family,
            "items": len(track.items),
            "uses": sum(1 for p in laid if p.kind == "use"),
            "gaps": sum(1 for p in laid
                        if p.kind == "gap" and not p.derived),
            "derived_gaps": sum(1 for p in laid if p.derived)})
    all_definitions = [{
        "definition": defn.id, "revision": defn.revision,
        "members": [m.id for m in defn.members],
        "member_count": len(defn.members),
        "clips": sum(1 for i in defn.body.items if i.kind == "clip"),
        "gaps": sum(1 for i in defn.body.items if i.kind == "gap")}
        for defn in doc.definitions]
    tracks = all_tracks[:limit]
    definitions = []
    for entry in all_definitions[:limit]:
        listed = dict(entry)
        listed["members"] = entry["members"][:limit]
        definitions.append(listed)
    listed_members = sum(len(e["members"]) for e in definitions)
    defaults = [{"definition": d.definition, "family": d.family,
                 "revision": d.revision, "member": d.member}
                for d in doc.defaults[:limit]]
    placements = []
    for placement in ctx.index.placements[:limit]:
        entry = {"placement": placement.path,
                 "track_id": placement.track_id,
                 "definition": placement.definition_id}
        if placement.use.name is not ABSENT:
            entry["name"] = placement.use.name
        placements.append(entry)
    total_members = sum(len(d.members) for d in doc.definitions)
    omitted_by_kind = {
        "tracks": len(all_tracks) - len(tracks),
        "definitions": len(all_definitions) - len(definitions),
        "members": total_members - listed_members,
        "defaults": len(doc.defaults) - len(defaults),
        "placements": len(ctx.index.placements) - len(placements),
    }
    result = {
        "document_id": doc.document_id,
        "film_id": doc.film.id,
        "duration": doc.film.duration.to_wire(),
        "clock": {"fps": doc.clock.fps.to_wire(),
                  "sample_rate": doc.clock.sample_rate},
        "tracks": tracks,
        "definitions": definitions,
        "defaults": defaults,
        "placements": placements,
        "counts": {
            "tracks": len(doc.film.tracks),
            "definitions": len(doc.definitions),
            "members": total_members,
            "defaults": len(doc.defaults),
            "track_items": sum(len(t.items) for t in doc.film.tracks),
            "body_items": sum(len(d.body.items)
                              for d in doc.definitions),
            "placements": len(ctx.index.placements),
            "gaps": sum(t["gaps"] for t in all_tracks),
            "derived_gaps": sum(1 for laid in layouts for p in laid
                                if p.derived),
        },
        "returned": (len(tracks) + len(definitions) + listed_members
                     + len(defaults) + len(placements)),
        "omitted": sum(omitted_by_kind.values()),
        "omitted_by_kind": omitted_by_kind,
    }
    if doc.title is not ABSENT:
        result["title"] = doc.title
    return result


def _native_position(ctx, family, frame):
    if family == "picture":
        return frame
    spf = Fraction(ctx.clock.sample_rate, 1) / ctx.clock.fps
    return boundary(Fraction(frame, 1) * spf)


def _covering_segment(comp, position):
    for segment in comp.segments:
        start, end = segment.parent.boundaries()
        if start <= position < end:
            return segment
    return None


def _clip_member(ctx, placement, clip_id):
    who = ctx.resolution(placement)
    _, defn = ctx.raw_definition(who.definition, who.revision)
    if defn is None:
        return None
    for item in defn["body"]["items"]:
        if item.get("item_id") == clip_id and item.get("kind") == "clip":
            return item.get("member")
    return None


def _contributor(ctx, track, laid, by_item, position):
    if laid.kind == "gap":
        entry = _gap_summary(ctx, track, laid)
        entry["renders"] = laid.status == "output"
        return entry
    placement = by_item.get(laid.item_id)
    if placement is None:
        return {"placement": _placement_path(ctx, track.id, laid.item_id),
                "track_id": track.id, "family": track.family,
                "item_id": laid.item_id, "kind": laid.kind,
                "status": "unresolved", "code": "UNRESOLVED",
                "source_index": None, "renders": False,
                "film_range": _range_dict(laid.parent, track.family)}
    entry = _summarize_use(ctx, placement)
    entry["source_index"] = None
    entry["clip_id"] = None
    entry["clip_member"] = None
    entry["renders"] = False
    comp, code = ctx.composition(placement)
    if comp is not None:
        segment = _covering_segment(comp, position)
        if segment is not None:
            entry["clip_id"] = segment.clip_id
            entry["clip_member"] = _clip_member(
                ctx, placement, segment.clip_id)
            entry["source_index"] = segment.source_at(position)
            entry["renders"] = segment.output
    elif entry["status"] == "resolved":
        entry["status"] = "unresolved"
        entry["code"] = code
    return entry


def at_frame(source, frame, limit=DEFAULT_LIMIT):
    """Contributors at one film frame, one per contributing track.

    ``omitted`` counts laid-out items (uses, authored gaps, and
    derived trailing gaps) that do not contribute at ``frame`` plus
    contributors dropped by ``limit``.
    """
    ctx = _Context(source)
    _check_limit(limit)
    if isinstance(frame, bool) or not isinstance(frame, int):
        _fail("operation", "INVALID_RANGE", "frame",
              "integer film frame", frame, "correct the operation fields")
    if frame < 0:
        _fail("operation", "INVALID_RANGE", "frame",
              "nonnegative film frame", frame,
              "correct the operation fields")
    layouts = ctx.layouts()
    by_item_id = {}
    for placement in ctx.index.placements:
        by_item_id.setdefault(placement.track_id, {})[
            placement.item_id] = placement
    contributors = []
    total_items = 0
    for track, laid in zip(ctx.document.film.tracks, layouts):
        total_items += len(laid)
        position = _native_position(ctx, track.family, frame)
        for item in laid:
            start, end = item.parent.boundaries()
            if start <= position < end:
                contributors.append(_contributor(
                    ctx, track, item,
                    by_item_id.get(track.id, {}), position))
                break
    film_frames = boundary(
        ctx.clock.native(ctx.raw["film"]["duration"], "picture"))
    listed = contributors[:limit]
    return {
        "document_id": ctx.document.document_id,
        "film_id": ctx.document.film.id,
        "frame": frame,
        "film_duration_frames": film_frames,
        "in_range": 0 <= frame < film_frames,
        "contributors": listed,
        "returned": len(listed),
        "omitted": total_items - len(listed),
        "counts": {"tracks": len(ctx.document.film.tracks),
                   "items": total_items},
    }


def _placement_for(ctx, path):
    """Placement at ``path`` or a diagnostic (malformed or absent)."""
    try:
        parse_placement_path(path)
    except PlacementPathError as exc:
        raise InspectionError(_diagnostic(
            "operation", "MISSING_MEDIA", str(path),
            "valid placement path <film>/<track>/<item>", str(path),
            "address the placement by its stable placement path")) from exc
    found = find_placement(ctx.index, path)
    if found is None:
        _fail("operation", "MISSING_MEDIA", path,
              "existing placement path", path,
              "retarget to an existing placement")
    return found


def uses(source, *, name=None, definition=None, placement=None,
         track=None, limit=DEFAULT_LIMIT):
    """Placements matching every given filter, in placement order.

    A display-name filter is a read: a repeated label returns every
    match (Section 8.4). ``omitted`` counts placements not returned,
    split into those filtered out and those dropped by ``limit``.
    """
    ctx = _Context(source)
    _check_limit(limit)
    query = {}
    if name is not None:
        query["name"] = name
    if definition is not None:
        query["definition"] = definition
    if placement is not None:
        try:
            parse_placement_path(placement)
        except PlacementPathError as exc:
            raise InspectionError(_diagnostic(
                "operation", "MISSING_MEDIA", str(placement),
                "valid placement path <film>/<track>/<item>",
                str(placement), "address the placement by its stable "
                "placement path")) from exc
        query["placement"] = placement
    if track is not None:
        query["track"] = track
    matched = []
    for candidate in ctx.index.placements:
        if name is not None and (candidate.use.name is ABSENT
                                 or candidate.use.name != name):
            continue
        if definition is not None \
                and candidate.definition_id != definition:
            continue
        if placement is not None and candidate.path != placement:
            continue
        if track is not None and candidate.track_id != track:
            continue
        matched.append(candidate)
    listed = matched[:limit]
    total = len(ctx.index.placements)
    return {
        "document_id": ctx.document.document_id,
        "film_id": ctx.document.film.id,
        "query": query,
        "matches": [_summarize_use(ctx, p) for p in listed],
        "returned": len(listed),
        "omitted": total - len(listed),
        "omitted_by_filter": total - len(matched),
        "omitted_by_limit": len(matched) - len(listed),
        "total_placements": total,
    }


def select_use(source, *, placement=None, name=None):
    """Resolve exactly one use by placement path or unique name.

    A repeated display name is ``AMBIGUOUS_TARGET`` naming every
    match; an unknown selector is ``MISSING_MEDIA``. On success only
    the selected placement is returned.
    """
    ctx = _Context(source)
    if (placement is None) == (name is None):
        _fail("operation", "AMBIGUOUS_TARGET", "placement",
              "exactly one of placement or name", None,
              "address the placement by its stable placement path")
    if placement is not None:
        found = _placement_for(ctx, placement)
    else:
        matches = ctx.index.placements_named(name)
        if len(matches) > 1:
            _fail("operation", "AMBIGUOUS_TARGET", "query/name",
                  "unique display name",
                  {"name": name,
                   "matches": [m.path for m in matches]},
                  "address the placement by its stable placement path")
        if not matches:
            _fail("operation", "MISSING_MEDIA", "query/name",
                  "existing display name", name,
                  "retarget to an existing placement")
        found = matches[0]
    total = len(ctx.index.placements)
    return {
        "document_id": ctx.document.document_id,
        "film_id": ctx.document.film.id,
        "selected": _summarize_use(ctx, found),
        "returned": 1,
        "omitted": total - 1,
        "total_placements": total,
    }


def _default_affected(ctx, placement, who, definition, family):
    """Whether moving the (definition, family) default moves this use."""
    if placement.definition_id != definition \
            or placement.track_family != family:
        return False
    source = who.selection_source
    if who.status == "unresolved" and who.code == "UNRESOLVED" \
            and who.cause == "no-selection":
        return True
    if source in ("family-default", "local-selection"):
        return True
    if source == "composition-selection":
        # The candidate revision follows the document selection when
        # one exists; only then is the default irrelevant.
        return ctx.index.document_selection_for(definition, family) \
            is None
    return False


def impact(source, *, placement=None, definition=None, revision=None,
           member=None, default=None, limit=DEFAULT_LIMIT):
    """Scoped impact: placements a change would move, pinned or not.

    Exactly one selector is required: ``placement`` (only itself),
    a definition triple (``definition`` with optional ``revision``
    and ``member``; resolved matches are affected), or ``default``
    as a ``(definition, family)`` pair (followers are affected,
    local pins and document selections are not). Placements outside
    the selector scope are counted in ``omitted``, never listed.
    """
    ctx = _Context(source)
    _check_limit(limit)
    selectors = [placement is not None, definition is not None,
                 default is not None]
    if sum(selectors) != 1:
        _fail("operation", "AMBIGUOUS_TARGET", "impact",
              "exactly one impact selector", None,
              "name one placement, definition, or default to inspect")
    if revision is not None and definition is None:
        _fail("operation", "AMBIGUOUS_TARGET", "impact/revision",
              "definition with revision", revision,
              "name the definition with its revision")
    if member is not None and definition is None:
        _fail("operation", "AMBIGUOUS_TARGET", "impact/member",
              "definition with member", member,
              "name the definition with its member")
    query = {}
    if placement is not None:
        _placement_for(ctx, placement)
        query["placement"] = placement
    elif definition is not None:
        query["definition"] = definition
        if revision is not None:
            query["revision"] = revision
        if member is not None:
            query["member"] = member
    else:
        try:
            def_id, family = default
        except (TypeError, ValueError) as exc:
            raise InspectionError(_diagnostic(
                "operation", "INVALID_RANGE", "impact/default",
                "(definition, family) pair", str(default),
                "name the default as definition/family")) from exc
        if family not in ("picture", "audio"):
            _fail("operation", "INVALID_RANGE", "impact/default",
                  "family picture or audio", family,
                  "correct the operation fields")
        query["default"] = {"definition": def_id, "family": family}
    rows = []
    for candidate in ctx.index.placements:
        who = ctx.resolution(candidate)
        if placement is not None:
            if candidate.path != placement:
                continue
            affected = True
        elif definition is not None:
            if candidate.definition_id != definition:
                continue
            if who.status != "resolved":
                affected = False
            elif revision is not None and who.revision != revision:
                affected = False
            elif member is not None and who.member != member:
                affected = False
            else:
                affected = True
        else:
            if candidate.definition_id != def_id \
                    or candidate.track_family != family:
                continue
            affected = _default_affected(
                ctx, candidate, who, def_id, family)
        rows.append({
            "placement": candidate.path,
            "track_id": candidate.track_id,
            "definition": who.definition,
            "revision": who.revision,
            "member": who.member,
            "selection_source": who.selection_source,
            "pinned": who.is_pinned,
            "affected": affected,
        })
    listed = rows[:limit]
    total = len(ctx.index.placements)
    return {
        "document_id": ctx.document.document_id,
        "film_id": ctx.document.film.id,
        "query": query,
        "placements": listed,
        "affected": [r["placement"] for r in listed if r["affected"]],
        "affected_count": sum(1 for r in listed if r["affected"]),
        "unaffected_count": sum(1 for r in listed
                                if not r["affected"]),
        "returned": len(listed),
        "omitted": total - len(listed),
        "total_placements": total,
    }


def _parse_definition_selector(text):
    parts = text.split("@", 1)
    definition = parts[0]
    revision = None
    member = None
    if len(parts) == 2:
        rev, sep, mem = parts[1].partition(":")
        try:
            revision = int(rev)
        except ValueError:
            revision = rev
        if sep:
            member = mem or None
    return definition, revision, member


def _parse_default_selector(text):
    definition, sep, family = text.partition("/")
    if not sep or not definition or not family:
        _fail("operation", "INVALID_RANGE", "impact/default",
              "definition/family", text,
              "name the default as definition/family")
    return definition, family


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="open-timeline inspect",
        description="Inspect one editable-view document without "
                    "returning the whole timeline.")
    parser.add_argument("path", help="editable view .json document")
    parser.add_argument("--at", type=int, metavar="FRAME",
                        help="contributors at this film frame")
    parser.add_argument("--outline", action="store_true",
                        help="bounded outline (default mode)")
    parser.add_argument("--uses", action="store_true",
                        help="list placements matching the filters")
    parser.add_argument("--name", help="display-name filter (read)")
    parser.add_argument("--definition", help="definition filter")
    parser.add_argument("--placement", help="exact placement path filter")
    parser.add_argument("--track", help="track id filter")
    parser.add_argument("--select-placement", metavar="PATH",
                        help="resolve exactly one placement path")
    parser.add_argument("--select-name", metavar="NAME",
                        help="resolve the unique use with this name")
    parser.add_argument("--impact-placement", metavar="PATH",
                        help="impact of changing one placement")
    parser.add_argument("--impact-definition", metavar="DEF[@REV[:MEMBER]]",
                        help="impact of changing a definition revision")
    parser.add_argument("--impact-default", metavar="DEF/FAMILY",
                        help="impact of moving a family default")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help="maximum listed objects per query")
    parser.add_argument("--json", action="store_true",
                        help="emit one JSON object")
    return parser


def _run(parser, args):
    modes = [args.at is not None, args.outline, args.uses,
             args.select_placement is not None,
             args.select_name is not None,
             args.impact_placement is not None,
             args.impact_definition is not None,
             args.impact_default is not None]
    if sum(modes) > 1:
        parser.error("choose one inspection mode")
    filters = [args.name is not None, args.definition is not None,
               args.placement is not None, args.track is not None]
    if any(filters) and not args.uses:
        parser.error("--name/--definition/--placement/--track "
                     "require --uses")
    raw = load_raw(args.path)
    if args.select_placement is not None or args.select_name is not None:
        return select_use(raw, placement=args.select_placement,
                          name=args.select_name), "select"
    if args.impact_placement is not None:
        return impact(raw, placement=args.impact_placement,
                      limit=args.limit), "impact"
    if args.impact_definition is not None:
        definition, revision, member = _parse_definition_selector(
            args.impact_definition)
        return impact(raw, definition=definition, revision=revision,
                      member=member, limit=args.limit), "impact"
    if args.impact_default is not None:
        return impact(raw, default=_parse_default_selector(
            args.impact_default), limit=args.limit), "impact"
    if args.uses:
        return uses(raw, name=args.name, definition=args.definition,
                    placement=args.placement, track=args.track,
                    limit=args.limit), "uses"
    if args.at is not None:
        return at_frame(raw, args.at, limit=args.limit), "at"
    return outline(raw, limit=args.limit), "outline"


def _human_lines(result, mode):
    lines = [f"{result['film_id']} {result['document_id']} "
             f"returned={result['returned']} omitted={result['omitted']}"]
    if mode == "outline":
        for track in result["tracks"]:
            lines.append(
                f"track {track['track_id']} ({track['family']}) "
                f"items={track['items']} uses={track['uses']} "
                f"gaps={track['gaps']} derived_gaps="
                f"{track['derived_gaps']}")
        for defn in result["definitions"]:
            lines.append(
                f"definition {defn['definition']}@{defn['revision']} "
                f"members={','.join(defn['members'])}")
    elif mode == "at":
        lines[0] += f" frame={result['frame']}"
        for entry in result["contributors"]:
            if entry.get("kind") == "gap":
                lines.append(
                    f"{entry['placement']} track={entry['track_id']} "
                    f"gap fill={entry['fill']} source=-")
            else:
                lines.append(
                    f"{entry['placement']} track={entry['track_id']} "
                    f"definition={entry['definition']}@"
                    f"{entry['revision']} member={entry['member']} "
                    f"source={entry['source_index']}")
    elif mode == "uses":
        for entry in result["matches"]:
            span = entry["source_range"]
            lines.append(
                f"{entry['placement']} track={entry['track_id']} "
                f"definition={entry['definition']}@{entry['revision']} "
                f"member={entry['member']} source="
                f"{span['start'] if span else '-'}")
    elif mode == "select":
        entry = result["selected"]
        lines.append(
            f"{entry['placement']} track={entry['track_id']} "
            f"definition={entry['definition']}@{entry['revision']} "
            f"member={entry['member']}")
    elif mode == "impact":
        for row in result["placements"]:
            lines.append(
                f"{row['placement']} track={row['track_id']} "
                f"affected={'yes' if row['affected'] else 'no'} "
                f"pinned={'yes' if row['pinned'] else 'no'}")
    return lines


def main(argv=None):
    """CLI entry point; returns 0 on success and 2 on a diagnostic."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        result, mode = _run(parser, args)
    except InspectionError as exc:
        if args.json:
            print(json.dumps(exc.diagnostic, ensure_ascii=False))
        else:
            print(f"{exc.code} {exc.diagnostic['path']}: "
                  f"{exc.diagnostic['remedy']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("\n".join(_human_lines(result, mode)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
