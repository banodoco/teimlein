"""Guarded, atomic batch edits on one editable-view document (Section 12).

Run as ``python -m open_timeline.edit PATH --ops OPS.json [--dry-run]
[--json]``, or ``python -m open_timeline.edit batch PATH`` with one
Section 12 request on stdin and one response on stdout. ``--dry-run``
previews and writes nothing; without it an accepted batch rewrites
PATH atomically with the canonical text (``open_timeline.text``), so a
refused batch leaves the file byte-for-byte as it was.

A batch runs against a validated, immutable basis. Every operation is
tried on a private copy; the first failure, in request order, refuses
the whole batch (``status: refused``, ``patch: null``, every
``changed_ids`` empty). The response is the Section 12.3 shape: it
echoes the basis, lists each operation with the scoped IDs it changed
and the film windows of the uses it shifted, and carries the normalised
view diff (paths with before and after values) between the basis and
the result.

The v0 wire catalogue is unchanged: a request accepts exactly
``trim_use``, ``set_pin``, ``clear_pin``, ``set_default`` and
``annotate``, applied through the shared operations interface
(``open_timeline.corpus.apply_operations``). On top of it, two
callable bounded edits take a stable placement path and exact times:

- ``trim(source, target, end, ...)`` sets a use's end time; its
  duration is derived, never stored as an end.
- ``move(source, target, start, ...)`` places a use at an exact
  same-track start by adjusting available gap time. The use keeps its
  ID, source range and duration; every other use keeps its position.

Gap policy for a move: time moves between the authored gaps touching
the use, so the track keeps its length and no other item shifts.
Moving earlier consumes the gap time directly before the use, nearest
first, and gives it to the gap directly after it; moving later takes
gap time from the gaps directly after the use and, when the use ends the
track, from the derived trailing gap, and gives it to the gap directly
before it. A gap is inserted when the receiving side has none. A gap is
never deleted: one consumed to zero stays an authored zero-duration
gap, so its status and extensions survive. The edit is refused with
``INVALID_RANGE`` when the destination is occupied by neighbouring
media or lies outside the film duration.

An accepted result must still be a valid document whose edited
placements resolve; otherwise the batch is refused with the diagnostic
of the stage that fails. A result whose canonical rewrite would change
an exact number is refused with ``PRESERVATION_REQUIRED``. All time
arithmetic is exact (``fractions.Fraction``); no clock is ever a float.

Decisions
---------
A track is sequential (Section 6.3), so a use's film window is the sum
of the item durations before it. A trim or a move changes that sum, and
every use placed after the edited item moves with it although its
authored record is untouched. Section 12 requires a response to name
scoped IDs, starts and windows, so an applied or previewed
``trim_use`` or ``move_use`` result reports them:

- ``changed_ids`` also lists every other use whose film window changed
  (the uses a trim of an earlier item shifted). They carry no record
  change, so the patch alone cannot show them.
- ``windows`` is a list of ``{"id", "before", "after"}`` for every use
  whose film window changed and whose authored record did not: the
  shifted uses above and the use a ``move_use`` placed. ``before`` and
  ``after`` are ``{"start", "end"}`` in exact Section 3.1 wire form, in
  the track's native unit (``frames`` for a picture track, ``samples``
  for an audio track), relative to the document the operation was
  given. The key is absent when there is nothing to report, so the v0
  response shape of a result is unchanged for an operation that shifts
  no use; a refused batch never carries it.

A trim's own target keeps its record change in ``changed_ids`` and the
patch and gets no window entry; a move's target has no record change,
so its window is how the result names it. Both follow the existing
exact Section 12.3 assertions. The derived trailing gap is listed in
``changed_ids`` as before and has no window entry: it is not a use.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import stat
import sys
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from open_timeline import corpus
from open_timeline import text
from open_timeline.clock import Clock as ExactClock
from open_timeline.identity import (
    PROFILE_ID,
    SCHEMA_VERSION,
    InvalidSchemaError,
    Rational,
    parse_document,
    parse_placement_path,
    PlacementPathError,
)
from open_timeline.inspect import InspectionError, load_raw, select_use

__all__ = [
    "WIRE_OPERATIONS",
    "BatchResult",
    "apply",
    "trim",
    "move",
    "diff",
    "main",
]

#: The frozen Section 12.2 operation catalogue of wire version 0.
WIRE_OPERATIONS = ("annotate", "clear_pin", "set_default", "set_pin",
                   "trim_use")
_TIME_CHANGING = ("trim_use", "move_use")
_REISSUE = "re-inspect and reissue the batch"
_ABSENT = object()
_TOKEN = re.compile(r"[^/\[\]]+|\[(\d+)\]")
#: The unit a track family's times are computed in (Section 6.1).
_NATIVE_UNIT = {"picture": "frames", "audio": "samples"}


@dataclass(frozen=True)
class BatchResult:
    """One batch outcome: the Section 12.3 response and its proposal.

    ``document`` and ``text`` are ``None`` for a refusal. A preview
    proposes the same document and canonical text as an applied batch;
    it writes nothing.
    """

    response: dict
    document: object = None
    text: object = None

    @property
    def status(self):
        return self.response["status"]

    @property
    def diagnostics(self):
        return [d for result in self.response["results"]
                for d in result["diagnostics"]]


class _Refusal(Exception):
    """One refused operation parameter; ``args[0]`` is its diagnostic."""


# ---------------------------------------------------------------------------
# Sources, diagnostics, exact time
# ---------------------------------------------------------------------------

def _load(source):
    """Decoded editable view: a mapping as given, or a ``.json`` path.

    Anything else is returned unchanged, so the batch refuses it as an
    invalid document instead of raising.
    """
    if isinstance(source, (str, os.PathLike)) and not isinstance(source, dict):
        return load_raw(source)
    return source


def _diag(code, path, expected, actual, remedy, index=None):
    out = {"stage": "operation", "code": code}
    if index is not None:
        out["operation_index"] = index
    out["path"] = path
    out["expected"] = copy.deepcopy(expected)
    out["actual"] = copy.deepcopy(actual)
    out["remedy"] = remedy
    return out


def _wire(amount, unit):
    return {"num": str(amount.numerator), "den": str(amount.denominator),
            "unit": unit}


def _units(family):
    return {"frames", "seconds"} if family == "picture" \
        else {"frames", "seconds", "samples"}


def _exact(value, family, clock, label, index):
    """Exact track-native amount of one operation time (Section 6.1).

    A wire rational in a unit of the track family, or an ``int`` or
    ``Fraction`` in the track's native unit. Anything else, including a
    float, is ``INVALID_RANGE``.
    """
    bad = _diag("INVALID_RANGE", f"operations[{index}]/{label}",
                "nonnegative exact rational time in a unit of the "
                "track family", value, "correct the operation fields",
                index)
    if isinstance(value, bool):
        raise _Refusal(bad)
    if isinstance(value, dict):
        try:
            amount = clock.native(Rational.from_wire(
                value, f"operations[{index}]/{label}",
                _units(family)).to_wire(), family)
        except (InvalidSchemaError, ValueError):
            raise _Refusal(bad) from None
    elif isinstance(value, (int, Fraction)):
        amount = Fraction(value)
    else:
        raise _Refusal(bad)
    if amount < 0:
        raise _Refusal(bad)
    return amount


def _in_unit(native, unit, family, clock):
    """Write a native amount back in the unit an item already uses."""
    if unit == "frames" and family == "audio":
        return native * clock.fps / clock.sample_rate
    if unit == "seconds":
        return native / (clock.fps if family == "picture"
                         else Fraction(clock.sample_rate))
    return native


def _same(left, right):
    """Semantic JSON equality: numbers by exact value, bools distinct."""
    if type(left) is bool or type(right) is bool:
        return left is right
    if isinstance(left, (int, Decimal, Fraction)) \
            and isinstance(right, (int, Decimal, Fraction)):
        try:
            return Fraction(left) == Fraction(right)
        except (ValueError, OverflowError):
            return False
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _same(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _same(a, b) for a, b in zip(left, right))
    return type(left) is type(right) and left == right


def _at(data, path):
    """Value at an identity-style JSON path, or ``_ABSENT``."""
    node = data
    for match in _TOKEN.finditer(path):
        index = match.group(1)
        try:
            node = node[int(index)] if index is not None \
                else node[match.group(0)]
        except (KeyError, IndexError, TypeError):
            return _ABSENT
    return node


# ---------------------------------------------------------------------------
# Normalised view diff (Section 12.3 patch)
# ---------------------------------------------------------------------------

def _normalized(source):
    return parse_document(_load(source)).to_dict()


def _is_rational(value):
    return isinstance(value, dict) and set(value) == {"num", "den", "unit"}


def _diff(left, right, path, out):
    if _same(left, right):
        return
    if isinstance(left, dict) and isinstance(right, dict) \
            and not (_is_rational(left) and _is_rational(right)):
        for key in sorted(set(left) | set(right)):
            _diff(left.get(key, _ABSENT), right.get(key, _ABSENT),
                  f"{path}/{key}" if path else key, out)
    elif isinstance(left, list) and isinstance(right, list):
        old_ids, new_ids = _by_item_id(left), _by_item_id(right)
        if old_ids and new_ids:
            # Item lists are aligned by item_id, so a shifted use is not
            # a change; an added item names its index in the new list.
            for item_id in sorted(set(old_ids) | set(new_ids)):
                old, new = old_ids.get(item_id), new_ids.get(item_id)
                index = new if old is None else old
                _diff(left[old] if old is not None else _ABSENT,
                      right[new] if new is not None else _ABSENT,
                      f"{path}[{index}]", out)
        else:
            for index in range(max(len(left), len(right))):
                _diff(left[index] if index < len(left) else _ABSENT,
                      right[index] if index < len(right) else _ABSENT,
                      f"{path}[{index}]", out)
    else:
        entry = {"path": path}
        if left is not _ABSENT:
            entry["before"] = copy.deepcopy(left)
        if right is not _ABSENT:
            entry["after"] = copy.deepcopy(right)
        out.append(entry)


def _by_item_id(items):
    """``{item_id: index}`` when every element carries a string ``item_id``."""
    if not all(isinstance(item, dict)
               and isinstance(item.get("item_id"), str) for item in items):
        return None
    return {item["item_id"]: index for index, item in enumerate(items)}


def _path_key(path):
    return tuple((1, int(m.group(1)), "") if m.group(1) is not None
                 else (0, 0, m.group(0)) for m in _TOKEN.finditer(path))


def diff(before, after):
    """Normalised view diff of two documents: paths with before/after.

    Both documents are normalised through ``identity.parse_document``
    first, so an unreduced rational or a reordered key is not a change.
    Each entry is ``{"path", "before", "after"}``: both for a changed
    value, only ``after`` for an added value (an inserted item names its
    index in the new list) and only ``before`` for a removed one. Item
    lists are aligned by ``item_id``, so a use that merely shifts is not
    a change. Entries are sorted by path.
    """
    out = []
    _diff(_normalized(before), _normalized(after), "", out)
    return sorted(out, key=lambda entry: _path_key(entry["path"]))


# ---------------------------------------------------------------------------
# Scoped changed IDs
# ---------------------------------------------------------------------------

def _trailing(data, clock):
    """Derived trailing gap windows per track: ``[item sum, duration)``."""
    out = {}
    film = data["film"]
    for track in film["tracks"]:
        family = track["family"]
        total = sum((clock.native(item["duration"], family)
                     for item in track["items"]), Fraction(0))
        limit = clock.native(film["duration"], family)
        if total < limit:
            out[f"{film['id']}/{track['id']}/gap/trailing"] = (total, limit)
    return out


def _windows(data, clock):
    """Film window of every use, in placement order.

    ``{placement path: (start, end, family)}`` in exact native units
    (Section 6.3: starts are cumulative item durations).
    """
    out = {}
    film = data["film"]
    for track in film["tracks"]:
        base = f"{film['id']}/{track['id']}/"
        end = Fraction(0)
        for item in track["items"]:
            start, end = end, end + clock.native(item["duration"],
                                                track["family"])
            if item["kind"] == "use":
                out[base + item["item_id"]] = (start, end, track["family"])
    return out


def _shifted(before, after, clock):
    """Uses whose film window changed: ``{placement path: window}``.

    Each window is the ``{"id", "before", "after"}`` record of the
    module docstring, in placement order. An operation never adds or
    removes a use, so a use missing from either document is not shifted.
    """
    def bounds(start, end, unit):
        return {"start": _wire(start, unit), "end": _wire(end, unit)}

    was, now = _windows(before, clock), _windows(after, clock)
    out = {}
    for path, (start, end, family) in now.items():
        old = was.get(path)
        if old is not None and old[:2] != (start, end):
            unit = _NATIVE_UNIT[family]
            out[path] = {"id": path,
                         "before": bounds(old[0], old[1], unit),
                         "after": bounds(start, end, unit)}
    return out


def _changed_ids(before, after, clock, shifted=()):
    """Scoped IDs whose authored record or derived window changed.

    ``shifted`` names uses whose film window changed without a record
    change; they are listed like the records.
    """
    ids = set(shifted)
    film_id = before["film"]["id"]
    for old_track, new_track in zip(before["film"]["tracks"],
                                   after["film"]["tracks"]):
        base = f"{film_id}/{old_track['id']}/"
        old = {item["item_id"]: item for item in old_track["items"]}
        new = {item["item_id"]: item for item in new_track["items"]}
        for item_id in set(old) | set(new):
            if not _same(old.get(item_id, _ABSENT),
                         new.get(item_id, _ABSENT)):
                ids.add(base + item_id)
    was, now = _trailing(before, clock), _trailing(after, clock)
    for path in set(was) | set(now):
        if was.get(path) != now.get(path):
            ids.add(path)
    old = {(r["definition"], r["family"]): r for r in before["defaults"]}
    new = {(r["definition"], r["family"]): r for r in after["defaults"]}
    for key in set(old) | set(new):
        if not _same(old.get(key, _ABSENT), new.get(key, _ABSENT)):
            ids.add(f"defaults/{key[0]}/{key[1]}")
    return sorted(ids)


# ---------------------------------------------------------------------------
# Request envelope (Section 12.1)
# ---------------------------------------------------------------------------

def _envelope(data, request, clock, catalogue):
    """Request checks that precede every operation; ``(ops, diagnostics)``."""
    bad = _diag("INVALID_SCHEMA", "batch", "object", request,
                "supply a batch object")
    if not isinstance(request, dict):
        return None, [bad]
    if request.get("schema_version") != SCHEMA_VERSION \
            or isinstance(request.get("schema_version"), bool):
        return None, [_diag("INVALID_SCHEMA", "schema_version",
                            SCHEMA_VERSION, request.get("schema_version"),
                            "support schema version 0 only")]
    if request.get("profile_id") != PROFILE_ID:
        return None, [_diag("INVALID_SCHEMA", "profile_id", PROFILE_ID,
                            request.get("profile_id"),
                            "use the frozen profile identifier")]
    basis = request.get("basis")
    if not isinstance(basis, dict) \
            or not isinstance(basis.get("document_id"), str):
        return None, [_diag("INVALID_SCHEMA", "basis",
                            "object with a document_id", basis,
                            "supply the basis document_id and basis_id")]
    if basis["document_id"] != data["document_id"]:
        return None, [_diag("STALE_BASIS", "basis/document_id",
                            data["document_id"], basis["document_id"],
                            _REISSUE)]
    if "basis_id" in basis and basis["basis_id"] != data["film"]["id"]:
        return None, [_diag("STALE_BASIS", "basis/basis_id",
                            data["film"]["id"], basis["basis_id"], _REISSUE)]
    policy = request.get("clock_policy")
    if policy is not None:
        fps = policy.get("fps") if isinstance(policy, dict) else None
        try:
            same = Rational.from_wire(fps, "clock_policy/fps",
                                      {"frames_per_second"}).value \
                == clock.fps
        except InvalidSchemaError:
            same = False
        if not same:
            return None, [_diag("INVALID_SCHEMA", "clock_policy/fps",
                                data["clock"]["fps"], fps,
                                "use the document clock fps")]
    reads = request.get("expected_reads", [])
    if not isinstance(reads, list):
        return None, [_diag("INVALID_SCHEMA", "expected_reads", "array",
                            reads, "supply a list of expected reads")]
    for entry in reads:
        if not isinstance(entry, dict) or "path" not in entry \
                or "value" not in entry:
            return None, [_diag("INVALID_SCHEMA", "expected_reads",
                                "{path, value}", entry,
                                "supply path and value for each read")]
        actual = _at(data, entry["path"])
        if actual is _ABSENT or not _same(actual, entry["value"]):
            return None, [_diag(
                "STALE_BASIS", entry["path"], entry["value"],
                None if actual is _ABSENT else actual, _REISSUE)]
    ops = request.get("operations")
    if not isinstance(ops, list):
        return None, [_diag("INVALID_SCHEMA", "operations", "array", ops,
                            "supply a list of operations")]
    seen = set()
    for index, op in enumerate(ops):
        at = f"operations[{index}]"
        if not isinstance(op, dict) or not isinstance(op.get("id"), str) \
                or op["id"] in seen:
            return None, [_diag(
                "INVALID_SCHEMA", "operations", "unique operation id",
                op.get("id") if isinstance(op, dict) else op,
                "give each operation a unique stable id")]
        seen.add(op["id"])
        if op.get("op") not in catalogue:
            return None, [_diag("INVALID_SCHEMA", f"{at}/op",
                                sorted(catalogue), op.get("op"),
                                "use a catalogued operation")]
        if op["op"] != "set_default" \
                and not isinstance(op.get("target"), str):
            return None, [_diag("MISSING_MEDIA", f"{at}/target",
                                op.get("target"), op.get("target"),
                                "retarget to an existing placement")]
    return ops, []


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def _find_use(data, target):
    """``(track_index, item_index)`` of the use at ``target``, or ``None``."""
    try:
        parse_placement_path(target)
    except PlacementPathError:
        return None
    film_id, track_id, item_id = target.split("/")
    if film_id != data["film"]["id"]:
        return None
    for ti, track in enumerate(data["film"]["tracks"]):
        if track["id"] != track_id:
            continue
        for ii, item in enumerate(track["items"]):
            if item["item_id"] == item_id:
                return (ti, ii) if item["kind"] == "use" else None
    return None


def _request_for(data, op):
    """A one-operation batch on ``data``; basis fields when they exist."""
    film = data.get("film") if isinstance(data, dict) else None
    request = {"schema_version": SCHEMA_VERSION, "profile_id": PROFILE_ID,
               "operations": [op]}
    if isinstance(data, dict) and isinstance(data.get("document_id"), str) \
            and isinstance(film, dict) and isinstance(film.get("id"), str):
        request["basis"] = {"document_id": data["document_id"],
                           "basis_id": film["id"]}
    return request


def _shared(working, op, index):
    """One v0 operation through the shared operations interface."""
    proposed, diagnostics = corpus.apply_operations(
        working, _request_for(working, op))
    for diagnostic in diagnostics:
        diagnostic["operation_index"] = index
    return proposed, diagnostics


def _set_gap(gap, native, family, clock):
    """Rewrite one authored gap's duration in the unit it already uses."""
    unit = gap["duration"]["unit"]
    gap["duration"] = _wire(
        _in_unit(native, unit, family, clock), unit)


def _move(working, op, index, clock):
    """``move_use``: one use at an exact same-track start (see module docstring)."""
    at = f"operations[{index}]"
    target = op["target"]
    found = _find_use(working, target)
    if found is None:
        return working, [_unresolved(working, target, index)]
    working = copy.deepcopy(working)
    ti, ii = found
    track = working["film"]["tracks"][ti]
    items = track["items"]
    family = track["family"]
    unit = _NATIVE_UNIT[family]

    def native(item):
        return clock.native(item["duration"], family)

    def wire(amount):
        return _wire(amount, unit)

    limit = clock.native(working["film"]["duration"], family)
    start = sum((native(item) for item in items[:ii]), Fraction(0))
    duration = native(items[ii])
    try:
        new_start = _exact(op.get("start"), family, clock, "start", index)
        given = op.get("expected_start")
        if given is not None:
            expected = _exact(given, family, clock, "expected_start", index)
            if expected != start:
                # Both starts are reported in the unit the caller wrote
                # the expectation in: the track's native unit for a bare
                # number, as ``trim`` reports a checked end.
                caller = given["unit"] if isinstance(given, dict) else unit
                raise _Refusal(_diag(
                    "STALE_BASIS", f"film/tracks[{ti}]/items[{ii}]",
                    _wire(_in_unit(expected, caller, family, clock), caller),
                    _wire(_in_unit(start, caller, family, clock), caller),
                    _REISSUE, index))
    except _Refusal as exc:
        return working, [exc.args[0]]

    def refused(latest, remedy):
        return working, [_diag("INVALID_RANGE", f"{at}/start",
                               wire(latest), wire(new_start), remedy, index)]

    pre = []
    walk = ii - 1
    while walk >= 0 and items[walk]["kind"] == "gap":
        pre.append(walk)
        walk -= 1
    post = []
    walk = ii + 1
    while walk < len(items) and items[walk]["kind"] == "gap":
        post.append(walk)
        walk += 1
    at_end = ii + 1 + len(post) == len(items)
    delta = new_start - start
    if delta < 0:
        if sum(native(items[j]) for j in pre) < -delta:
            return refused(
                start - sum(native(items[j]) for j in pre),
                "a start at or after the end of the preceding media")
    elif delta > 0:
        # A use ending the track may also take from the derived trailing
        # gap; otherwise only the authored gaps before the next media.
        supply = limit - start - duration if at_end \
            else sum(native(items[j]) for j in post)
        if supply < delta and not at_end:
            return refused(start + supply,
                           "a start no later than the start of the "
                           "following media")
        if supply < delta:
            return refused(limit - duration,
                           "a start that keeps the use inside the film")
    else:
        return working, []

    # Take gap time from the side the use leaves, nearest the use first,
    # and give it to the gap on the other side, so no other item moves.
    give = abs(delta)
    for j in (pre if delta < 0 else post):
        take = min(give, native(items[j]))
        if take:
            _set_gap(items[j], native(items[j]) - take, family, clock)
        give -= take
    beside = (post if delta < 0 else pre)[0:1]
    if beside:
        gap = items[beside[0]]
        _set_gap(gap, native(gap) + abs(delta), family, clock)
    else:
        taken = {item["item_id"] for item in items}
        number = 1
        while f"gap-{number}" in taken:
            number += 1
        items.insert(ii if delta > 0 else ii + 1,
                     {"item_id": f"gap-{number}", "kind": "gap",
                      "duration": wire(abs(delta))})
    return working, []


def _unresolved(data, target, index):
    """Diagnostic of a write target that names no use (Section 12.2).

    A target without a placement path's separators is a display name:
    ``AMBIGUOUS_TARGET`` listing the uses that carry it, as the shared
    operations interface reports. A path to no use is ``MISSING_MEDIA``.
    """
    if "/" not in target:
        named = sorted(
            f"{data['film']['id']}/{track['id']}/{item['item_id']}"
            for track in data["film"]["tracks"]
            for item in track["items"]
            if item.get("name") == target and item["kind"] == "use")
        return _diag("AMBIGUOUS_TARGET", "target", named, target,
                     "address the placement path, not the display name",
                     index)
    return _diag("MISSING_MEDIA", "target", target, target,
                 "retarget to an existing placement", index)


def _resolved(data, target):
    try:
        return select_use(data, placement=target)["selected"]["status"] \
            == "resolved"
    except InspectionError:
        return False


# ---------------------------------------------------------------------------
# The batch engine
# ---------------------------------------------------------------------------

def _result(op_id, status, changed_ids, windows=()):
    """One applied or previewed operation result (Section 12.3).

    ``windows`` is carried only when it is not empty.
    """
    out = {"id": op_id, "status": status, "changed_ids": changed_ids}
    if windows:
        out["windows"] = windows
    out["diagnostics"] = []
    return out


def _ops_of(request):
    ops = request.get("operations") if isinstance(request, dict) else None
    return ops if isinstance(ops, list) else []


def _response(data, request, status, results, patch):
    basis = request.get("basis") if isinstance(request, dict) else None
    if not (isinstance(basis, dict)
            and isinstance(basis.get("document_id"), str)):
        film = data.get("film") if isinstance(data, dict) else None
        basis = {"document_id": data.get("document_id")
                 if isinstance(data, dict) else None,
                 "basis_id": film.get("id") if isinstance(film, dict) else None}
    return {"schema_version": SCHEMA_VERSION, "profile_id": PROFILE_ID,
            "basis": copy.deepcopy(basis), "status": status,
            "results": results, "patch": patch, "omissions": []}


def _refused(data, request, index, diagnostics):
    """A refusal lists every operation; only ``index`` carries diagnostics."""
    ids = [op["id"] if isinstance(op, dict)
           and isinstance(op.get("id"), str) else None
           for op in _ops_of(request)] or [None]
    index = 0 if index is None else index
    if isinstance(ids[index], str):
        # A batch-level fault is carried by the first operation.
        for diagnostic in diagnostics:
            diagnostic.setdefault("operation_index", index)
    results = [{"id": op_id, "status": "refused", "changed_ids": [],
                "diagnostics": diagnostics if position == index else []}
               for position, op_id in enumerate(ids)]
    return BatchResult(_response(data, request, "refused", results, None))


def _execute(data, request, *, dry_run, extra=()):
    """Run one batch; ``extra`` names callable-only operations."""
    if not isinstance(data, dict):
        return _refused(data, request, None, [_diag(
            "INVALID_SCHEMA", "document", "one editable view object",
            type(data).__name__, "supply one editable view JSON object")])
    blocking = text.validate_document(data).diagnostics
    if blocking:
        return _refused(data, request, None, [dict(d) for d in blocking])
    clock = ExactClock.from_wire(data["clock"])
    ops, faults = _envelope(data, request, clock,
                            WIRE_OPERATIONS + tuple(extra))
    if faults:
        return _refused(data, request, None, faults)
    last = len(ops) - 1
    working = copy.deepcopy(data)
    results, timed = [], []
    for index, op in enumerate(ops):
        before = working
        if op["op"] == "move_use":
            working, diagnostics = _move(working, op, index, clock)
        else:
            working, diagnostics = _shared(working, op, index)
        if diagnostics:
            return _refused(data, request, index, diagnostics)
        status = "previewed" if dry_run else "applied"
        changed = _changed_ids(before, working, clock)
        windows = []
        if op["op"] in _TIME_CHANGING:
            timed.append((index, op["target"], _resolved(before, op["target"])))
            shifted = _shifted(before, working, clock)
            # A use the edit shifted without touching its record is a
            # change of its own (the use a move placed included).
            windows = [shifted[path] for path in shifted
                       if path not in changed]
            changed = sorted(set(changed) | (set(shifted) - {op["target"]}))
        results.append(_result(op["id"], status, changed, windows))
    # An accepted result is a valid, resolvable, preservable document.
    blocking = text.validate_document(working).diagnostics
    try:
        canonical = None if blocking else text.format_document(working)
    except text.TextValidationError as exc:
        blocking = exc.result.diagnostics
    if blocking:
        return _refused(data, request, last,
                        [dict(d, operation_index=last) for d in blocking])
    for index, target, was_resolved in timed:
        try:
            after = select_use(working, placement=target)["selected"]
        except InspectionError:
            continue
        if was_resolved and after["status"] != "resolved":
            return _refused(data, request, index, [{
                "stage": "resolution", "code": after["code"],
                "operation_index": index, "path": target,
                "expected": "a composed source range inside the "
                            "selected member",
                "actual": {"film_range": after["film_range"],
                           "source_range": None},
                "remedy": "trim the placement within the member"
                if after["code"] == "RANGE_EXCEEDS_MEMBER"
                else _REISSUE}])
    status = "previewed" if dry_run else "applied"
    return BatchResult(_response(data, request, status, results,
                                 diff(data, working)),
                       working, canonical)


# ---------------------------------------------------------------------------
# Callable API
# ---------------------------------------------------------------------------

def apply(source, request, *, dry_run=False):
    """Run a Section 12 batch request against one editable-view document.

    ``source`` is a decoded document or a ``.json`` path. The input is
    never modified. ``dry_run`` previews: the response is identical to
    an applied batch except for the status, and nothing is written.
    """
    return _execute(_load(source), request, dry_run=dry_run)


def trim(source, target, end, *, expected_end=None, dry_run=False):
    """Set the end of the use at placement ``target`` (``trim_use``).

    ``end`` is an exact time (a wire rational, an ``int`` or a
    ``Fraction`` in the track's native unit). When ``expected_end`` is
    given it is the checked base: a mismatch is ``STALE_BASIS``.
    """
    data = _load(source)
    found = _find_use(data, target) \
        if isinstance(data, dict) and isinstance(data.get("film"), dict) \
        else None
    if found is None:
        zero = {"num": "0", "den": "1", "unit": "frames"}
        op = {"id": "trim", "op": "trim_use",
              "target": target if isinstance(target, str) else None,
              "expected_duration": zero, "duration": zero}
        return _execute(data, _request_for(data, op), dry_run=dry_run)
    ti, ii = found
    track = data["film"]["tracks"][ti]
    item = track["items"][ii]
    family, unit = track["family"], item["duration"]["unit"]
    clock = ExactClock.from_wire(data["clock"])
    try:
        new_end = _exact(end, family, clock, "end", 0)
        expected = None if expected_end is None else _exact(
            expected_end, family, clock, "expected_end", 0)
    except _Refusal as exc:
        return _refused(data, {}, 0, [exc.args[0]])
    # A checked end is reported in the unit the caller wrote it in: the
    # wire rational's unit, or the track's native unit for a bare number.
    caller = expected_end["unit"] if isinstance(expected_end, dict) \
        else _NATIVE_UNIT[family]
    start = sum((clock.native(it["duration"], family)
                 for it in track["items"][:ii]), Fraction(0))
    native = clock.native(item["duration"], family)
    op = {"id": "trim", "op": "trim_use", "target": target,
          "expected_duration": copy.deepcopy(item["duration"])}
    request = _request_for(data, op)
    if expected is not None and expected != start + native:
        return _refused(data, request, 0, [_diag(
            "STALE_BASIS", f"film/tracks[{ti}]/items[{ii}]",
            _wire(_in_unit(expected, caller, family, clock), caller),
            _wire(_in_unit(start + native, caller, family, clock), caller),
            _REISSUE, 0)])
    op["duration"] = _wire(
        _in_unit(new_end - start, unit, family, clock), unit)
    return _execute(data, request, dry_run=dry_run)


def move(source, target, start, *, expected_start=None, dry_run=False):
    """Place the use at ``target`` at the exact same-track ``start``.

    Gap time is adjusted as described in the module docstring. When
    ``expected_start`` is given it is the checked base: a mismatch is
    ``STALE_BASIS``.
    """
    data = _load(source)
    op = {"id": "move", "op": "move_use",
          "target": target if isinstance(target, str) else None,
          "start": start}
    if expected_start is not None:
        op["expected_start"] = expected_start
    return _execute(data, _request_for(data, op), dry_run=dry_run,
                    extra=("move_use",))


# ---------------------------------------------------------------------------
# Command line: edit PATH --ops OPS.json [--dry-run] [--json]; batch PATH
# ---------------------------------------------------------------------------

def _write_atomic(path, canonical):
    """Replace ``path`` with ``canonical`` text; never leave a partial file."""
    mode = stat.S_IMODE(os.stat(path).st_mode)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name,
                                         suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(canonical)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def _json_number(value):
    return int(value) if isinstance(value, Decimal) else str(value)


def _emit(result, as_json):
    if as_json:
        print(json.dumps(result.response, ensure_ascii=False, indent=2,
                         default=_json_number))
        return
    response = result.response
    print(f"{response['basis'].get('basis_id')} "
          f"{response['basis'].get('document_id')} {response['status']}")
    for entry in response["results"]:
        line = f"{entry['id']} {entry['status']} {' '.join(entry['changed_ids'])}"
        print(line.rstrip())
        for d in entry["diagnostics"]:
            print(f"{entry['id']} {d['code']} {d['path']}: {d['remedy']}")


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="open-timeline edit",
        description="Run one guarded batch against an editable-view "
                    "document. A dry run previews; an applied batch "
                    "rewrites the document atomically.")
    parser.add_argument("path", help="editable view .json document")
    parser.add_argument("--ops", metavar="OPS.json",
                        help="Section 12 batch request file")
    parser.add_argument("--dry-run", action="store_true",
                        help="preview the batch; write nothing")
    parser.add_argument("--json", action="store_true",
                        help="emit one JSON response object")
    return parser


def _read_request(path):
    """Decode one request file with the strict document scan.

    ``load_raw`` refuses a duplicate key (at any depth) and a nonfinite
    number (``NaN``, ``Infinity``, an overflowing literal) where plain
    JSON decoding would silently keep the last value; the fault is one
    ``INVALID_SCHEMA`` diagnostic under ``request``. So is text that is
    not UTF-8.
    """
    try:
        return load_raw(path)
    except UnicodeDecodeError as exc:
        raise InspectionError({
            "stage": "structure", "code": "INVALID_SCHEMA",
            "path": "request", "expected": "UTF-8 JSON batch request",
            "actual": f"invalid UTF-8 at byte {exc.start}",
            "remedy": "supply a UTF-8 JSON batch request"}) from None
    except InspectionError as exc:
        diagnostic = dict(exc.diagnostic)

        def under(section):
            return "request" if section in ("", "document") \
                else f"request/{section}"

        diagnostic["path"] = under(diagnostic["path"])
        if "paths" in diagnostic:
            diagnostic["paths"] = [under(p) for p in diagnostic["paths"]]
        raise InspectionError(diagnostic) from None


def _read_request_text(request_bytes):
    """Decode one request given as bytes (stdin) as a request file is."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "request.json"
        path.write_bytes(request_bytes)
        return _read_request(path)


def main(argv=None):
    """Entry point for ``python -m open_timeline.edit``; returns an exit code.

    ``edit PATH --ops OPS.json [--dry-run] [--json]`` exits 0 for an
    applied or previewed batch, 1 for a refusal, and 2 when the document
    or request cannot be read. ``batch PATH`` reads the request from
    stdin and always emits one JSON response; a request that is not
    UTF-8 is refused like any other unreadable one.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    batch = bool(args) and args[0] == "batch"
    parser = _build_parser()
    try:
        if batch:
            if len(args) != 2 or args[1].startswith("-"):
                parser.error("usage: batch PATH, with the request on stdin")
            parsed = parser.parse_args([args[1], "--json"])
            request = _read_request_text(sys.stdin.buffer.read())
        else:
            parsed = parser.parse_args(args)
            if parsed.ops is None:
                parser.error("supply --ops OPS.json, or use: batch PATH")
            request = _read_request(parsed.ops)
        result = apply(parsed.path, request, dry_run=parsed.dry_run)
    except SystemExit as exc:  # argparse usage error
        return int(exc.code) if isinstance(exc.code, int) else 2
    except InspectionError as exc:
        return _failed(exc.diagnostic, parsed.json)
    except OSError as exc:
        return _failed({
            "stage": "structure", "code": "INVALID_SCHEMA", "path": "request",
            "expected": "readable JSON batch request", "actual": str(exc),
            "remedy": "supply a readable JSON batch request"}, parsed.json)
    if result.status == "applied":
        _write_atomic(Path(parsed.path), result.text)
    _emit(result, parsed.json)
    return 0 if result.status != "refused" else 1


def _failed(diagnostic, as_json):
    if as_json:
        print(json.dumps(diagnostic, ensure_ascii=False))
    else:
        print(f"{diagnostic['code']} {diagnostic['path']}: "
              f"{diagnostic['remedy']}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
