"""Resolver for alternatives, dependencies and publications (OCD-8d).

This module answers "which asset, why, and what else would do?" over a
decoded editable view. It adds no selection rule of its own: every
placement's identity comes from ``open_timeline.identity`` (Section 8.2
precedence, no fall-through) and every source range from the exact
``open_timeline.clock`` (Section 6.1). Nothing here imports, probes or
executes a producer, and nothing reads OTIO internals: the module works
on the decoded editable view alone.

Callable API, each also reachable as ``python -m open_timeline.resolve``:

- :func:`resolve` emits one Section 8.4 resolver result per placement in
  track then item order; :func:`resolve_placement` and :func:`resolve_name`
  (a read, Section 8.4) narrow it.
- :func:`alternatives` lists every recorded ``(revision, member)`` of a
  placement's definition and whether it can take the placement;
  :func:`compatible` checks one candidate. An alternative must match
  the role (family) and supply the requested source range, or fail with
  the same Section 8.3 code.
- :func:`impact` lists the placements a change concerns: moving a
  ``(definition, family)`` default moves followers only, never a local
  pin or a document selection.
- :func:`publish` freezes the resolved assets of a document into a
  publication snapshot; :func:`reopen` resolves a working document from
  that snapshot, ignoring working defaults and pins, after verifying
  bytes against the frozen digests.
- :func:`statuses` reports the resolver status and the effective Section
  6.5 item status side by side, so neither is mistaken for a take
  (member) or a revision.
- :func:`capability_diagnostics` reports unknown effect kinds and
  required producer claims. They never block resolution; they refuse
  publication.

Diagnostics use the Section 11.1 shape and codes. Stages 1-5 of the
Section 7 precedence are checked before any placement resolves; the
capability stage is reported separately and never blocks a read.

Decisions
---------

The contract leaves the following open; each choice is the smallest
behaviour consistent with it.

1. Publication snapshot shape (Section 2 leaves it to the resolver):
   ``{"schema_version": 0, "profile_id": ..., "publication":
   {"document_id", "film_id"}, "clock", "placements": [Section 8.4
   results, resolved only, in placement order]}``. Nothing else is
   frozen: timing, item status and notes are read from the working
   document at reopening.
2. Publication is refused whole when any placement is unresolved (its
   Section 8.3 code is the diagnostic) or carries an unknown effect kind
   or a required producer claim (Section 9: those block a result claim).
   Effective ``draft`` or ``guide`` status never blocks: status selects
   no member and never insulates identity (Section 6.5).
3. Reopening needs bytes. ``media`` is a mapping from the member locator
   to its bytes (``bytes``-like); :func:`media_directory` adapts a
   document base directory. No entry, an unreadable file, a path that
   escapes the base (including through a symlink), or a managed ID
   without a resolver is an absent asset: ``UNRESOLVED``, never a fall
   forward to the working default. Bytes are hashed once and compared
   with the digest frozen in the snapshot; the member's recorded digest
   in the working document is not consulted. Source ranges are composed
   from the working document's timing against the frozen revision body.
4. A required producer claim is the ``vendor.producer`` extension key
   whose value is an object with ``required: true`` (the convention of
   ``open_timeline.text``). Any other extension value stays inert.
5. A placement without a snapshot entry (added after publication)
   reopens as ``UNRESOLVED`` with no selection source.
6. Reopening requires the publication clock; a different working clock
   is ``INVALID_TIME`` at ``publication/clock`` because frozen source
   ranges have no meaning in another clock.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from open_timeline.clock import Clock as ExactClock
from open_timeline.identity import (
    PROFILE_ID,
    SCHEMA_VERSION,
    InvalidSchemaError,
    PlacementPathError,
    Rational,
    build_index,
    identity_diagnostics,
    parse_document,
    parse_placement_path,
    resolve_identity,
)
from open_timeline.inspect import _reject_nonfinite, load_raw

__all__ = [
    "PRODUCER_KEY",
    "ResolutionError",
    "load_document",
    "resolve",
    "resolve_placement",
    "resolve_name",
    "alternatives",
    "compatible",
    "impact",
    "publish",
    "reopen",
    "media_directory",
    "statuses",
    "capability_diagnostics",
    "main",
]

PRODUCER_KEY = "vendor.producer"
_ADMITTED_EFFECTS = ("gain",)
_PUBLICATION_FIELDS = {"schema_version", "profile_id", "publication",
                       "clock", "placements"}
_RESULT_FIELDS = {"placement", "family", "definition", "revision", "member",
                  "digest", "selection_source", "status", "source_range"}
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_SOURCES = ("local-pin", "local-selection", "composition-selection",
            "document-selection", "family-default")
_REMEDIES = {
    "CONFLICTING_SELECTION": "keep one record per scope and family",
    "MISSING_DIGEST": "supply the member digest or drop the claim",
    "DIGEST_MISMATCH": "re-pin with the member digest",
    "UNRESOLVED": "add a selection or the target",
    "RANGE_EXCEEDS_MEMBER": "trim the placement within the member",
}


class ResolutionError(ValueError):
    """A resolver failure carrying Section 11 diagnostics.

    ``diagnostic`` is the first of ``diagnostics`` in Section 7 order.
    """

    def __init__(self, *diagnostics):
        self.diagnostics = list(diagnostics)
        self.diagnostic = self.diagnostics[0]
        super().__init__(
            f"{self.diagnostic['code']} {self.diagnostic['path']}: "
            f"{self.diagnostic['remedy']}")

    @property
    def code(self):
        return self.diagnostic["code"]


def _diag(stage, code, path, expected, actual, remedy, paths=None):
    diagnostic = {"stage": stage, "code": code, "path": path}
    if paths is not None:
        diagnostic["paths"] = list(paths)
    diagnostic.update({"expected": expected, "actual": actual,
                       "remedy": remedy})
    return diagnostic


def _sorted(diags):
    return sorted(
        diags,
        key=lambda d: (d["path"], d["code"], json.dumps(
            d["actual"], sort_keys=True, ensure_ascii=False, default=str)))


def load_document(source):
    """Decoded editable view from a ``.json`` path or a decoded mapping.
    The strict loader of ``open_timeline.inspect`` applies: on a file a
    duplicated key at any depth and a non-finite number, and on decoded
    JSON a non-finite number, fail closed with one structure
    ``INVALID_SCHEMA`` diagnostic.
    """
    if isinstance(source, Mapping):
        try:
            _reject_nonfinite(dict(source), "")
        except ValueError as exc:
            raise ResolutionError(exc.diagnostic) from exc
        return source
    if isinstance(source, (str, Path)):
        try:
            return load_raw(source)
        except ValueError as exc:
            raise ResolutionError(exc.diagnostic) from exc
    raise ResolutionError(_diag(
        "structure", "INVALID_SCHEMA", "document",
        "decoded editable view object or .json path", type(source).__name__,
        "pass decoded JSON or a .json path"))


class _Context:
    """A parsed document that has passed Section 7 stages 1-5."""

    def __init__(self, source):
        self.raw = load_document(source)
        try:
            self.document = parse_document(self.raw)
        except RecursionError:
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA", "document",
                "decoded editable view object", "nesting too deep",
                "reduce the nesting depth")) from None
        except InvalidSchemaError as exc:
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA", exc.path,
                "editable view per contract Section 4", str(exc),
                "fix the named field")) from exc
        self.index = build_index(self.document)
        blocking = [d.to_dict() for d in identity_diagnostics(self.document)]
        if blocking:
            raise ResolutionError(*blocking)
        try:
            self.clock = ExactClock.from_wire(self.raw["clock"])
        except ValueError as exc:
            code = str(exc)
            raise ResolutionError(_diag(
                "time" if code == "INVALID_TIME" else "structure", code,
                "clock", "exact rational clock", code,
                "fix the named clock field")) from exc
        self._layouts = None
        self._identities = {}
        self._results = None

    def layouts(self):
        """Per-track exact placements, including derived trailing gaps."""
        if self._layouts is None:
            duration = self.raw["film"]["duration"]
            laid = []
            for ti, track in enumerate(self.raw["film"]["tracks"]):
                try:
                    laid.append(self.clock.track(track, duration))
                except ValueError as exc:
                    code = str(exc)
                    raise ResolutionError(_diag(
                        "time" if code == "INVALID_TIME" else "structure",
                        code, f"film/tracks[{ti}]", "valid track times",
                        code, "correct the named time field")) from exc
            self._layouts = tuple(laid)
        return self._layouts

    def identity(self, placement):
        if placement.path not in self._identities:
            self._identities[placement.path] = resolve_identity(
                self.index, placement)
        return self._identities[placement.path]

    def member_path(self, member):
        for i, defn in enumerate(self.document.definitions):
            for j, record in enumerate(defn.members):
                if record is member:
                    return (f"definitions[{i}]/members[{j}]/"
                           f"{member.extent.unit}")
        return "definitions"

    def compose(self, placement, defn, member):
        """Exact composition of ``placement`` over ``defn`` and ``member``.

        Returns ``(composition, None)`` or ``(None, code)`` where code is
        ``RANGE_EXCEEDS_MEMBER``. A nonpositive member extent is a time
        stage fault and raises.
        """
        laid = self.layouts()[placement.track_index][placement.item_index]
        try:
            return self.clock.compose(
                laid, defn.body.to_dict(), member.extent.to_wire()), None
        except ValueError as exc:
            code = str(exc)
            if code == "RANGE_EXCEEDS_MEMBER":
                return None, code
            raise ResolutionError(_diag(
                "time" if code == "INVALID_TIME" else "structure", code,
                self.member_path(member), "positive member extent", code,
                "correct the named time field")) from exc

    def result(self, placement):
        """The Section 8.4 resolver result for one placement."""
        who = self.identity(placement)
        base = {"placement": placement.path, "family": placement.track_family,
                "definition": who.definition, "revision": None,
                "member": None, "digest": None,
                "selection_source": who.selection_source,
                "status": "unresolved", "source_range": None}
        if who.status != "resolved":
            return {**base, "code": who.code}
        defn = self.index.definition_revision(who.definition, who.revision)
        member = self.index.member(who.definition, who.revision, who.member)
        composition, code = self.compose(placement, defn, member)
        if composition is None:
            return {**base, "code": code}
        start, end = composition.source.boundaries()
        unit = "frames" if placement.track_family == "picture" \
            else "samples"
        return {"placement": placement.path,
                "family": placement.track_family,
                "definition": who.definition, "revision": who.revision,
                "member": who.member, "digest": member.digest,
                "selection_source": who.selection_source,
                "status": "resolved",
                "source_range": {
                    "start": Rational(start, unit).to_wire(),
                    "duration": Rational(end - start, unit).to_wire(),
                    "unit": unit}}

    def results(self):
        if self._results is None:
            self._results = [self.result(p) for p in self.index.placements]
        return self._results


def resolve(source):
    """One Section 8.4 resolver result per placement, in track then
    item order. An unresolved placement keeps its fields with ``null``
    values and names its Section 8.3 code; nothing falls through.
    """
    return _Context(source).results()


def _placement_for(ctx, path):
    try:
        parse_placement_path(path)
    except PlacementPathError:
        path = str(path)
    else:
        found = ctx.index.placement(path)
        if found is not None:
            return found
    raise ResolutionError(_diag(
        "operation", "MISSING_MEDIA", str(path),
        "existing placement path <film>/<track>/<item>", str(path),
        "retarget to an existing placement"))


def resolve_placement(source, path):
    """Resolver result for the placement at ``path``.
    A malformed or unknown path is ``MISSING_MEDIA``; a display name is
    never a path (a name-addressed write is ``AMBIGUOUS_TARGET``).
    """
    ctx = _Context(source)
    return ctx.result(_placement_for(ctx, path))


def resolve_name(source, name):
    """Resolver results for every use whose display name is ``name``, in
    placement order. A name query is a read, never a selection.
    """
    ctx = _Context(source)
    return [ctx.result(p) for p in ctx.index.placements_named(name)]


def _asset_cause(ctx, definition, revision, member_id, family):
    member = ctx.index.member(definition, revision, member_id)
    if definition not in ctx.index.definition_ids:
        return None, "missing-definition"
    if ctx.index.definition_revision(definition, revision) is None:
        return None, "missing-revision"
    if member is None:
        return None, "missing-member"
    if member.family != family:
        return member, "wrong-family-member"
    return member, None


def _check_asset(ctx, placement, definition, revision, member_id):
    """Can ``(definition, revision, member)`` take this placement?"""
    row = {"definition": definition, "revision": revision,
           "member": member_id, "digest": None, "compatible": False,
           "code": None, "source_range": None}
    member, cause = _asset_cause(
        ctx, definition, revision, member_id, placement.track_family)
    if member is None or cause is not None:
        return {**row, "code": "UNRESOLVED", "cause": cause}
    defn = ctx.index.definition_revision(definition, revision)
    composition, code = ctx.compose(placement, defn, member)
    row["digest"] = member.digest
    if composition is None:
        return {**row, "code": code}
    start, end = composition.source.boundaries()
    unit = "frames" if placement.track_family == "picture" else "samples"
    return {**row, "compatible": True, "source_range": {
        "start": Rational(start, unit).to_wire(),
        "duration": Rational(end - start, unit).to_wire(),
        "unit": unit}}


def compatible(source, path, revision, member):
    """Compatibility of one alternative asset for the placement at
    ``path``: same family (role), existing, and supplying the requested
    source range, else the Section 8.3 code it would fail with.
    """
    ctx = _Context(source)
    placement = _placement_for(ctx, path)
    return _check_asset(ctx, placement, placement.definition_id,
                        revision, member)


def alternatives(source, path):
    """Every recorded ``(revision, member)`` of the placement's
    definition, in document order, each with its compatibility.
    """
    ctx = _Context(source)
    placement = _placement_for(ctx, path)
    rows = [_check_asset(ctx, placement, defn.id, defn.revision, m.id)
            for defn in ctx.document.definitions
            if defn.id == placement.definition_id
            for m in defn.members]
    current = ctx.result(placement)
    for row in rows:
        row["current"] = (current["status"] == "resolved"
                          and row["revision"] == current["revision"]
                          and row["member"] == current["member"])
    return {"document_id": ctx.document.document_id,
            "film_id": ctx.document.film.id,
            "placement": placement.path,
            "alternatives": rows,
            "compatible": [f"{r['definition']}@{r['revision']}/{r['member']}"
                           for r in rows if r["compatible"]],
            "returned": len(rows)}


def _follows_default(ctx, placement, who, definition, family):
    """Whether moving the ``(definition, family)`` default moves this use."""
    if who.status == "unresolved" and who.code == "UNRESOLVED" \
            and who.cause == "no-selection":
        return True
    if who.selection_source in ("family-default", "local-selection"):
        return True
    if who.selection_source == "composition-selection":
        # The candidate revision follows the document selection when one
        # exists; only then is the default irrelevant.
        return ctx.index.document_selection_for(definition, family) is None
    return False


def impact(source, *, default=None, placement=None, definition=None,
           revision=None, member=None):
    """Placements a change concerns, in placement order.

    Exactly one selector: ``placement`` (itself only), ``definition``
    with optional ``revision`` and ``member`` (resolved users of that
    asset are affected), or ``default`` as a ``(definition, family)``
    pair (followers are affected; local pins and document selections are
    not). Placements outside the selector's scope are counted in
    ``omitted``, never listed.
    """
    ctx = _Context(source)
    selectors = [default is not None, placement is not None,
                 definition is not None]
    if sum(selectors) != 1:
        raise ResolutionError(_diag(
            "operation", "AMBIGUOUS_TARGET", "impact",
            "exactly one impact selector", None,
            "name one placement, definition, or default to inspect"))
    query = {}
    if placement is not None:
        placement = _placement_for(ctx, placement)
        query["placement"] = placement.path
        scope = [placement]
    elif definition is not None:
        query["definition"] = definition
        if revision is not None:
            query["revision"] = revision
        if member is not None:
            query["member"] = member
        scope = [p for p in ctx.index.placements
                 if p.definition_id == definition]
    else:
        try:
            def_id, family = default
        except (TypeError, ValueError):
            def_id = family = None
        if def_id is None or family not in ("picture", "audio"):
            raise ResolutionError(_diag(
                "operation", "INVALID_RANGE", "impact/default",
                "(definition, family) pair", default,
                "name the default as definition/family"))
        query["default"] = {"definition": def_id, "family": family}
        scope = [p for p in ctx.index.placements
                 if p.definition_id == def_id and p.track_family == family]
    rows = []
    for candidate in scope:
        who = ctx.identity(candidate)
        if placement is not None:
            affected = True
        elif definition is not None:
            affected = (who.status == "resolved"
                        and (revision is None or who.revision == revision)
                        and (member is None or who.member == member))
        else:
            affected = _follows_default(
                ctx, candidate, who, def_id, family)
        rows.append({"placement": candidate.path,
                     "track_id": candidate.track_id,
                     "definition": who.definition,
                     "revision": who.revision,
                     "member": who.member,
                     "selection_source": who.selection_source,
                     "pinned": who.is_pinned,
                     "affected": affected})
    total = len(ctx.index.placements)
    return {"document_id": ctx.document.document_id,
            "film_id": ctx.document.film.id,
            "query": query,
            "placements": rows,
            "affected": [r["placement"] for r in rows if r["affected"]],
            "unaffected": [r["placement"] for r in rows
                           if not r["affected"]],
            "returned": len(rows),
            "omitted": total - len(rows),
            "total_placements": total}


def statuses(source):
    """Per placement: the resolver status, the selected take and
    revision, and the effective Section 6.5 item status. The three are
    independent facts: ``draft`` or ``guide`` selects no member and a
    revision change alters no status.
    """
    ctx = _Context(source)
    rows = []
    for placement, result in zip(ctx.index.placements, ctx.results()):
        laid = ctx.layouts()[placement.track_index][placement.item_index]
        rows.append({"placement": placement.path,
                     "family": placement.track_family,
                     "status": result["status"],
                     "revision": result["revision"],
                     "member": result["member"],
                     "selection_source": result["selection_source"],
                     "item_status": laid.status})
    return {"document_id": ctx.document.document_id,
            "film_id": ctx.document.film.id,
            "placements": rows}


def capability_diagnostics(source):
    """Unknown effect kinds and required producer claims (Section 9).
    They never block resolution or any other read; they refuse a
    publication. All other extension data stays inert.
    """
    raw = load_document(source)
    diags = []

    def scan(items, path):
        for i, item in enumerate(items):
            claim(item, f"{path}[{i}]")
            for j, fx in enumerate(item.get("effects") or ()):
                if fx.get("kind") not in _ADMITTED_EFFECTS:
                    diags.append(_diag(
                        "capability", "UNSUPPORTED_EFFECT",
                        f"{path}[{i}]/effects[{j}]", sorted(_ADMITTED_EFFECTS),
                        fx.get("kind"),
                        "remove it or use a conforming renderer claim "
                        "without it"))

    def claim(node, path):
        ext = node.get("extensions")
        if isinstance(ext, dict):
            value = ext.get(PRODUCER_KEY)
            if isinstance(value, dict) and value.get("required") is True:
                diags.append(_diag(
                    "capability", "UNSUPPORTED_PRODUCER",
                    f"{path}/extensions/{PRODUCER_KEY}",
                    "no required producer claim", value,
                    "strip the claim for a render claim"))

    for i, defn in enumerate(raw["definitions"]):
        claim(defn, f"definitions[{i}]")
        scan((defn.get("body") or {}).get("items") or (),
             f"definitions[{i}]/body/items")
    claim(raw["film"], "film")
    for i, track in enumerate(raw["film"]["tracks"]):
        claim(track, f"film/tracks[{i}]")
        scan(track.get("items") or (), f"film/tracks[{i}]/items")
    return _sorted(diags)


def publish(source):
    """Freeze the resolved assets of a document into a publication.

    Refused whole, with every fault, when a placement is unresolved or
    carries an unknown effect kind or a required producer claim.
    """
    ctx = _Context(source)
    diags = [_diag("resolution", r["code"], r["placement"],
                   "a resolved placement", {"code": r["code"]},
                   _REMEDIES[r["code"]])
             for r in ctx.results() if r["status"] != "resolved"]
    diags += capability_diagnostics(ctx.raw)
    if diags:
        raise ResolutionError(*_sorted(diags))
    return {"schema_version": SCHEMA_VERSION, "profile_id": PROFILE_ID,
            "publication": {"document_id": ctx.document.document_id,
                            "film_id": ctx.document.film.id},
            "clock": copy.deepcopy(ctx.raw["clock"]),
            "placements": copy.deepcopy(ctx.results())}


def media_directory(base):
    """Bytes by locator for a document base directory.
    An unreadable locator, a path that escapes ``base`` (including
    through a symlink) or a managed ID yields no bytes.
    """
    root = Path(base).resolve()

    class _Directory:
        def __getitem__(self, locator):
            if locator.startswith("managed:"):
                raise KeyError(locator)
            try:
                target = (root / locator).resolve()
            except ValueError:
                # A locator that cannot name a path, such as one
                # holding a NUL byte, is an absent asset.
                raise KeyError(locator) from None
            if not target.is_relative_to(root):
                raise KeyError(locator)
            return target.read_bytes()

    return _Directory()


class _Absent(Exception):
    pass


def _bytes(media, locator):
    """Bytes for ``locator`` or ``None``; a non-bytes value is refused."""
    if media is None:
        return None
    try:
        value = media[locator]
    except KeyError:
        return None
    except OSError:
        return None
    if not isinstance(value, (bytes, bytearray, memoryview)):
        raise _Absent
    return bytes(value)


def reopen(source, publication, media=None):
    """Resolve a working document from a publication snapshot.

    Working defaults and pins are ignored. Bytes come from ``media``
    (locator to bytes); an absent asset is ``UNRESOLVED`` and bytes that
    differ from the frozen digest are ``DIGEST_MISMATCH``. Neither
    falls forward. Source ranges follow the working timing. The
    snapshot must be strict JSON: a duplicated key at any depth and a
    non-finite number are refused, as is a snapshot written from
    another document. Each entry's family must match its placement's
    track and its source range must be a well-formed range.
    """
    ctx = _Context(source)
    if not isinstance(publication, Mapping) or \
            set(publication) != _PUBLICATION_FIELDS:
        raise ResolutionError(_diag(
            "structure", "INVALID_SCHEMA", "publication",
            "a publication snapshot", type(publication).__name__
            if not isinstance(publication, Mapping) else sorted(publication),
            "supply the snapshot written by publish"))
    try:
        _reject_nonfinite(dict(publication), "publication")
    except ValueError as exc:
        raise ResolutionError(exc.diagnostic) from exc
    if publication["schema_version"] != SCHEMA_VERSION \
            or isinstance(publication["schema_version"], bool) \
            or publication["profile_id"] != PROFILE_ID:
        raise ResolutionError(_diag(
            "structure", "INVALID_SCHEMA", "publication/schema_version",
            SCHEMA_VERSION, publication["schema_version"],
            "supply a version 0 publication"))
    header = publication["publication"]
    if not isinstance(header, Mapping) or set(header) != {
            "document_id", "film_id"}:
        raise ResolutionError(_diag(
            "structure", "INVALID_SCHEMA", "publication/publication",
            "publication header", header,
            "supply the snapshot written by publish"))
    for field, working in (("document_id", ctx.document.document_id),
                           ("film_id", ctx.document.film.id)):
        if header[field] != working:
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA",
                f"publication/publication/{field}",
                working, header[field],
                "reopen the working document this snapshot was "
                "written from"))
    if not isinstance(publication["clock"], Mapping) or \
            json.dumps(publication["clock"], sort_keys=True) != \
            json.dumps(ctx.raw["clock"], sort_keys=True):
        raise ResolutionError(_diag(
            "time", "INVALID_TIME", "publication/clock", "publication clock",
            publication["clock"], "reopen in the publication clock"))
    entries = publication["placements"]
    if not isinstance(entries, list):
        raise ResolutionError(_diag(
            "structure", "INVALID_SCHEMA", "publication/placements",
            "an array of resolver results", type(entries).__name__,
            "supply the snapshot written by publish"))
    snapshot = {}
    by_path = {p.path: p for p in ctx.index.placements}
    for i, entry in enumerate(entries):
        path = f"publication/placements[{i}]"
        if not _valid_entry(entry):
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA", path,
                "a resolved Section 8.4 result", entry,
                "supply the snapshot written by publish"))
        if entry["placement"] in snapshot:
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA", path,
                "one snapshot entry per placement", entry["placement"],
                "keep one entry per placement"))
        placement = by_path.get(entry["placement"])
        if placement is not None and \
                entry["family"] != placement.track_family:
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA", f"{path}/family",
                placement.track_family, entry["family"],
                "record the family of the placement's track"))
        try:
            _check_range(entry["source_range"], entry["family"])
        except InvalidSchemaError as exc:
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA", f"{path}/source_range"
                + ("" if exc.path == "" else "/" + exc.path),
                "a resolved source range in the entry's unit",
                str(exc), "supply the snapshot written by publish"
            )) from exc
        snapshot[entry["placement"]] = entry
    results = []
    try:
        for placement in ctx.index.placements:
            results.append(_reopen_one(ctx, placement, snapshot, media))
    except _Absent:
        raise ResolutionError(_diag(
            "structure", "INVALID_SCHEMA", "media",
            "bytes for each locator", "non-bytes",
            "supply bytes for each media locator")) from None
    return results


def _valid_entry(entry):
    return (isinstance(entry, Mapping) and set(entry) == _RESULT_FIELDS
            and entry["status"] == "resolved"
            and isinstance(entry["placement"], str)
            and entry["family"] in ("picture", "audio")
            and isinstance(entry["definition"], str)
            and isinstance(entry["revision"], int)
            and not isinstance(entry["revision"], bool)
            and entry["revision"] > 0
            and isinstance(entry["member"], str)
            and isinstance(entry["digest"], str)
            and _DIGEST.match(entry["digest"])
            and entry["selection_source"] in _SOURCES
            and isinstance(entry["source_range"], Mapping))


def _check_range(span, family):
    """Fail unless ``span`` is a source range measured in ``family``'s unit."""
    unit = "frames" if family == "picture" else "samples"
    if not isinstance(span, Mapping) or set(span) != {
            "start", "duration", "unit"}:
        raise InvalidSchemaError(
            "", "source range must have exactly "
                "{start, duration, unit}")
    if span["unit"] != unit:
        raise InvalidSchemaError("unit", f"expected unit {unit}")
    for key in ("start", "duration"):
        Rational.from_wire(span[key], key, {unit})


def _reopen_one(ctx, placement, snapshot, media):
    entry = snapshot.get(placement.path)
    base = {"placement": placement.path, "family": placement.track_family,
            "definition": placement.use.definition, "revision": None,
            "member": None, "digest": None,
            "selection_source": None, "status": "unresolved",
            "source_range": None}
    if entry is None:
        return {**base, "code": "UNRESOLVED"}
    definition, revision, member_id = (entry["definition"],
                                       entry["revision"], entry["member"])
    base.update(definition=definition,
                selection_source=entry["selection_source"])
    member, cause = _asset_cause(ctx, definition, revision, member_id,
                                 placement.track_family)
    if member is None or cause is not None:
        return {**base, "code": "UNRESOLVED"}
    data = _bytes(media, member.locator)
    if data is None:
        return {**base, "code": "UNRESOLVED"}
    if hashlib.sha256(data).hexdigest() != entry["digest"][7:]:
        return {**base, "code": "DIGEST_MISMATCH"}
    defn = ctx.index.definition_revision(definition, revision)
    composition, code = ctx.compose(placement, defn, member)
    if composition is None:
        return {**base, "code": code}
    start, end = composition.source.boundaries()
    unit = "frames" if placement.track_family == "picture" else "samples"
    return {"placement": placement.path, "family": placement.track_family,
            "definition": definition, "revision": revision,
            "member": member_id, "digest": entry["digest"],
            "selection_source": entry["selection_source"],
            "status": "resolved",
            "source_range": {
                "start": Rational(start, unit).to_wire(),
                "duration": Rational(end - start, unit).to_wire(),
                "unit": unit}}


def _wire_line(result):
    span = result["source_range"]
    if span is None:
        return (f"{result['placement']} {result['family']} "
                f"{result['definition']} {result['code']} "
                f"source={result['selection_source']}")
    return (f"{result['placement']} {result['family']} "
            f"{result['definition']}@{result['revision']} "
            f"member={result['member']} source={result['selection_source']} "
            f"range=[{span['start']['num']}, "
            f"{int(span['start']['num']) + int(span['duration']['num'])}) "
            f"{span['unit']}")


def _parse_definition_selector(text):
    """``DEF``, ``DEF@REV`` or ``DEF@REV:MEMBER`` (Section 8.4 reads)."""
    definition, sep, rest = text.partition("@")
    revision = member = None
    if sep:
        rev, colon, mem = rest.partition(":")
        if not rev.isascii() or not rev.isdigit() or int(rev) < 1:
            raise ResolutionError(_diag(
                "operation", "INVALID_RANGE", "impact/definition",
                "DEF[@REV[:MEMBER]]", text,
                "name the asset as definition@revision[:member]"))
        revision = int(rev)
        if colon:
            member = mem or None
    return definition, revision, member


def _default_selector(text):
    definition, sep, family = text.partition("/")
    if not sep or not definition or family not in ("picture", "audio"):
        raise ResolutionError(_diag(
            "operation", "INVALID_RANGE", "impact/default",
            "definition/family", text,
            "name the default as definition/family"))
    return definition, family


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="open-timeline resolve",
        description="Resolve alternatives and dependencies of one "
                    "editable-view document.")
    parser.add_argument("path", help="editable view .json document")
    parser.add_argument("--placement", metavar="PATH",
                        help="resolve only this placement path")
    parser.add_argument("--name", metavar="NAME",
                        help="read: resolve every use with this name")
    parser.add_argument("--alternatives", metavar="PATH",
                        help="list alternatives for this placement")
    parser.add_argument("--impact-placement", metavar="PATH",
                        help="impact of changing one placement")
    parser.add_argument("--impact-definition", metavar="DEF[@REV[:MEMBER]]",
                        help="impact of changing a definition asset")
    parser.add_argument("--impact-default", metavar="DEF/FAMILY",
                        help="impact of moving a family default")
    parser.add_argument("--publish", metavar="OUT.json",
                        help="write a publication snapshot")
    parser.add_argument("--reopen", metavar="PUB.json",
                        help="resolve from a publication snapshot")
    parser.add_argument("--media", metavar="DIR",
                        help="document base directory holding the media")
    parser.add_argument("--status", action="store_true",
                        help="resolver status beside effective item status")
    parser.add_argument("--capabilities", action="store_true",
                        help="report unsupported effects and producer claims")
    parser.add_argument("--json", action="store_true",
                        help="emit one machine-readable object")
    return parser


def _load_publication(path):
    """Publication JSON under the strict document loader: a duplicated
    key at any depth and a non-finite number fail closed."""
    try:
        return load_raw(path)
    except ValueError as exc:
        diagnostic = getattr(exc, "diagnostic", None)
        if diagnostic is None:
            raise ResolutionError(_diag(
                "structure", "INVALID_SCHEMA", "publication",
                "readable UTF-8 publication JSON", "invalid text",
                "supply the snapshot written by publish")) from exc
        if diagnostic["path"] == "document":
            diagnostic = {**diagnostic, "path": "publication"}
        raise ResolutionError(diagnostic) from exc

def _run(args):
    """Run one mode; returns ``(result, human_lines)``.
    ``human_lines`` is ``None`` when the result has no line form.
    """
    modes = [args.placement, args.name, args.alternatives,
             args.impact_placement, args.impact_definition,
             args.impact_default, args.publish, args.reopen,
             args.status, args.capabilities]
    if sum(value is not None and value is not False
           for value in modes) > 1:
        raise ResolutionError(_diag(
            "operation", "AMBIGUOUS_TARGET", "mode",
            "one resolver mode",
            [value for value in modes if value],
            "choose one of placement, name, alternatives, impact, "
            "publish, reopen, status or capabilities"))
    if args.media is not None and args.reopen is None:
        raise ResolutionError(_diag(
            "operation", "INVALID_RANGE", "media",
            "--media only with --reopen", args.media,
            "supply --reopen with --media"))
    if args.capabilities:
        return capability_diagnostics(args.path), None
    if args.status:
        return statuses(args.path), None
    if args.impact_placement is not None:
        return impact(args.path, placement=args.impact_placement), None
    if args.impact_definition is not None:
        definition, revision, member = _parse_definition_selector(
            args.impact_definition)
        return impact(args.path, definition=definition, revision=revision,
                      member=member), None
    if args.impact_default is not None:
        return impact(args.path,
                      default=_default_selector(args.impact_default)), None
    if args.alternatives is not None:
        return alternatives(args.path, args.alternatives), None
    if args.publish is not None:
        snapshot = publish(args.path)
        Path(args.publish).write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        return {"published": args.publish,
                "placements": [r["placement"]
                               for r in snapshot["placements"]]}, None
    if args.reopen is not None:
        publication = _load_publication(args.reopen)
        media = None if args.media is None else media_directory(args.media)
        return reopen(args.path, publication, media), True
    if args.name is not None:
        return resolve_name(args.path, args.name), True
    if args.placement is not None:
        return [resolve_placement(args.path, args.placement)], True
    return resolve(args.path), True


def main(argv=None):
    """CLI entry point; returns 0 on success and 2 on a diagnostic."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        result, lines = _run(args)
    except ResolutionError as exc:
        if args.json:
            print(json.dumps(exc.diagnostic, ensure_ascii=False))
        else:
            for diagnostic in exc.diagnostics:
                print(f"{diagnostic['code']} {diagnostic['path']}: "
                      f"{diagnostic['remedy']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif lines:
        for item in result:
            print(_wire_line(item))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
