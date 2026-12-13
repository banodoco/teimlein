"""Portable document identity for the Open Timeline profile.

This module implements the identity parts of ``spec/contract.md``:
the editable-view catalogue (Section 4), identity indexing and error
precedence (Section 7), and the selection identity behind pinned and
following placements (Section 8).

It is deliberately narrow. It performs no clock conversion, no file
access, and no package setup. Rational wire objects are validated at
the boundary and held internally as ``fractions.Fraction`` values
paired with their unit. Optional fields keep their presence state:
absent, present empty, present ``null`` (pin digest only), and present
value are distinct states and round-trip distinctly.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping

__all__ = [
    "ABSENT",
    "SCHEMA_VERSION",
    "PROFILE_ID",
    "OTIO_VERSION",
    "Absent",
    "Rational",
    "Clock",
    "Member",
    "Pin",
    "MemberSelection",
    "DocumentSelection",
    "FamilyDefault",
    "Effect",
    "GapItem",
    "ClipItem",
    "UseItem",
    "Body",
    "DefinitionRevision",
    "Track",
    "Film",
    "Document",
    "Diagnostic",
    "PlacementPath",
    "Placement",
    "DocumentIndex",
    "IdentityResolution",
    "InvalidSchemaError",
    "PlacementPathError",
    "parse_document",
    "make_placement_path",
    "parse_placement_path",
    "definition_conflict_diagnostics",
    "local_identity_diagnostics",
    "nesting_diagnostics",
    "reference_cycle_diagnostics",
    "reference_diagnostics",
    "dangling_reference_diagnostics",
    "identity_diagnostics",
    "build_index",
    "index_document",
    "find_placement",
    "definition_graph",
    "transitive_dependencies",
    "is_pinned_use",
    "resolve_identity",
    "resolve_identities",
]

SCHEMA_VERSION = 0
PROFILE_ID = "provisional.open-timeline/otio-profile@0"
OTIO_VERSION = "0.18.1"

_INT_STRING = re.compile(r"^-?(0|[1-9][0-9]*)$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_DOCUMENT_ID_RE = re.compile(r"^doc/[a-z0-9]+(-[a-z0-9]+)*$")
_FILM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_DEFINITION_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_MEMBER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_LOCAL_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_MANAGED_RE = re.compile(r"^managed:[A-Za-z0-9][A-Za-z0-9._-]*$")

_FAMILIES = ("picture", "audio")
_STATUSES = ("output", "draft", "guide")


class Absent:
    """Type of the ``ABSENT`` sentinel for an omitted optional field."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self):
        return "ABSENT"

    def __bool__(self):
        return False

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


ABSENT = Absent()


def _present(value):
    return not isinstance(value, Absent)


class InvalidSchemaError(ValueError):
    """A wire-shape failure at ``path`` (Section 7, structure stage)."""

    code = "INVALID_SCHEMA"

    def __init__(self, path, message):
        self.path = path
        super().__init__(f"{path}: {message}")


class PlacementPathError(ValueError):
    """A malformed or unknown placement path (Section 3.3, Section 8.4)."""

    code = "MISSING_MEDIA"

    def __init__(self, path, message):
        self.path = path
        super().__init__(f"{path}: {message}")


@dataclass(frozen=True)
class Rational:
    """An exact rational value held as ``Fraction`` with its unit."""

    value: Fraction
    unit: str

    @classmethod
    def from_wire(cls, obj, path, units):
        if not isinstance(obj, Mapping) or set(obj) != {"num", "den", "unit"}:
            raise InvalidSchemaError(
                path, "rational must have exactly {num, den, unit}")
        for key in ("num", "den"):
            text = obj[key]
            if not isinstance(text, str) or not _INT_STRING.match(text) \
                    or text == "-0":
                raise InvalidSchemaError(
                    f"{path}/{key}", "expected an integer-string")
        if int(obj["den"]) <= 0:
            raise InvalidSchemaError(
                f"{path}/den", "denominator must be positive")
        if obj["unit"] not in units:
            raise InvalidSchemaError(
                f"{path}/unit", f"expected unit in {sorted(units)}")
        return cls(Fraction(int(obj["num"]), int(obj["den"])), obj["unit"])

    def to_wire(self):
        return {"num": str(self.value.numerator),
                "den": str(self.value.denominator),
                "unit": self.unit}


def _fail(path, message):
    raise InvalidSchemaError(path, message)


def _mapping(obj, path):
    if not isinstance(obj, Mapping):
        _fail(path, "expected an object")
    return obj


def _check_fields(obj, path, required, optional=()):
    _mapping(obj, path)
    allowed = set(required) | set(optional)
    for key in sorted(set(obj) - allowed):
        _fail(f"{path}/{key}", "field is not in the Section 4 catalogue")
    for key in required:
        if key not in obj:
            _fail(f"{path}/{key}", "required field is absent")
    return obj


def _check_id(value, path, pattern, label):
    if not isinstance(value, str) or not pattern.match(value):
        _fail(path, f"expected a {label} identifier")
    return value


def _positive_int(value, path):
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        _fail(path, "expected a positive integer")
    return value


def _optional_extensions(obj, path):
    if "extensions" not in obj:
        return ABSENT
    ext = obj["extensions"]
    if not isinstance(ext, Mapping):
        _fail(f"{path}/extensions", "expected an extensions object")
    return copy.deepcopy(dict(ext))


def _optional_status(obj, path):
    if "status" not in obj:
        return ABSENT
    if obj["status"] not in _STATUSES:
        _fail(f"{path}/status", "expected one of output, draft, guide")
    return obj["status"]


def _put(out, key, value):
    if _present(value):
        out[key] = copy.deepcopy(value)


@dataclass(frozen=True)
class Clock:
    fps: Rational
    sample_rate: int

    def to_dict(self):
        return {"fps": self.fps.to_wire(), "sample_rate": self.sample_rate}


@dataclass(frozen=True)
class Member:
    """One member of a definition revision (Section 4.3)."""

    id: str
    locator: str
    digest: str
    extent: Rational
    sample_rate: object = ABSENT

    @property
    def family(self):
        return "picture" if self.extent.unit == "frames" else "audio"

    @property
    def extent_kind(self):
        return self.extent.unit

    def to_dict(self):
        out = {"id": self.id, "locator": self.locator, "digest": self.digest,
               self.extent.unit: self.extent.to_wire()}
        _put(out, "sample_rate", self.sample_rate)
        return out


@dataclass(frozen=True)
class Pin:
    """A local pin on a use (Sections 4.10, 8.2 step 1)."""

    family: str
    definition: str
    revision: int
    member: str
    digest: object = ABSENT

    @property
    def digest_claim(self):
        """Absent, ``null``, and a string are three distinct claims."""
        if isinstance(self.digest, Absent):
            return ("absent", None)
        return ("present", self.digest)

    def to_dict(self):
        out = {"family": self.family, "definition": self.definition,
               "revision": self.revision, "member": self.member}
        _put(out, "digest", self.digest)
        return out


@dataclass(frozen=True)
class MemberSelection:
    """A local or composition selection: family plus member (Section 4.10)."""

    family: str
    member: str

    def to_dict(self):
        return {"family": self.family, "member": self.member}


@dataclass(frozen=True)
class DocumentSelection:
    family: str
    definition: str
    revision: int
    member: str

    def to_dict(self):
        return {"family": self.family, "definition": self.definition,
                "revision": self.revision, "member": self.member}


@dataclass(frozen=True)
class FamilyDefault:
    definition: str
    family: str
    revision: int
    member: str

    def to_dict(self):
        return {"definition": self.definition, "family": self.family,
                "revision": self.revision, "member": self.member}


@dataclass(frozen=True)
class Effect:
    id: str
    kind: str
    family: str
    value: Rational
    enabled: bool

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "family": self.family,
                "value": self.value.to_wire(), "enabled": self.enabled}


@dataclass(frozen=True)
class GapItem:
    item_id: str
    duration: Rational
    status: object = ABSENT
    extensions: object = ABSENT
    kind: str = "gap"

    def to_dict(self):
        out = {"item_id": self.item_id, "kind": "gap",
               "duration": self.duration.to_wire()}
        _put(out, "status", self.status)
        _put(out, "extensions", self.extensions)
        return out


@dataclass(frozen=True)
class ClipItem:
    item_id: str
    member: str
    in_point: Rational
    duration: Rational
    speed: Rational
    effects: object = ABSENT
    status: object = ABSENT
    extensions: object = ABSENT
    kind: str = "clip"

    def to_dict(self):
        out = {"item_id": self.item_id, "kind": "clip",
               "member": self.member, "in": self.in_point.to_wire(),
               "duration": self.duration.to_wire(),
               "speed": self.speed.to_wire()}
        for key in ("effects", "status", "extensions"):
            value = getattr(self, key)
            if _present(value):
                out[key] = [e.to_dict() for e in value] \
                    if key == "effects" else copy.deepcopy(value)
        return out


@dataclass(frozen=True)
class UseItem:
    """A placement: a use refers to a definition, it never copies it."""

    item_id: str
    definition: str
    in_point: Rational
    duration: Rational
    speed: Rational
    name: object = ABSENT
    pins: object = ABSENT
    selections: object = ABSENT
    note: object = ABSENT
    effects: object = ABSENT
    status: object = ABSENT
    extensions: object = ABSENT
    kind: str = "use"

    @property
    def pin_records(self):
        return () if isinstance(self.pins, Absent) else self.pins

    @property
    def selection_records(self):
        return () if isinstance(self.selections, Absent) else self.selections

    def to_dict(self):
        out = {"item_id": self.item_id, "kind": "use",
               "definition": self.definition,
               "in": self.in_point.to_wire(),
               "duration": self.duration.to_wire(),
               "speed": self.speed.to_wire()}
        _put(out, "name", self.name)
        if _present(self.pins):
            out["pins"] = [p.to_dict() for p in self.pins]
        if _present(self.selections):
            out["selections"] = [s.to_dict() for s in self.selections]
        _put(out, "note", self.note)
        if _present(self.effects):
            out["effects"] = [e.to_dict() for e in self.effects]
        _put(out, "status", self.status)
        _put(out, "extensions", self.extensions)
        return out


@dataclass(frozen=True)
class Body:
    items: tuple

    def to_dict(self):
        return {"items": [item.to_dict() for item in self.items]}


@dataclass(frozen=True)
class DefinitionRevision:
    """One recorded body. Identity is the ``(id, revision)`` pair."""

    id: str
    revision: int
    members: tuple
    body: Body
    selections: object = ABSENT
    extensions: object = ABSENT
    _source: object = field(default=None, compare=False, repr=False)

    @property
    def key(self):
        return (self.id, self.revision)

    def selection_records(self):
        return () if isinstance(self.selections, Absent) else self.selections

    def member_by_id(self, member_id):
        for member in self.members:
            if member.id == member_id:
                return member
        return None

    def to_dict(self):
        out = {"id": self.id, "revision": self.revision,
               "members": [m.to_dict() for m in self.members],
               "body": self.body.to_dict()}
        if _present(self.selections):
            out["selections"] = [s.to_dict() for s in self.selections]
        _put(out, "extensions", self.extensions)
        return out


@dataclass(frozen=True)
class Track:
    id: str
    family: str
    items: tuple
    status: object = ABSENT
    extensions: object = ABSENT

    def to_dict(self):
        out = {"id": self.id, "family": self.family,
               "items": [item.to_dict() for item in self.items]}
        _put(out, "status", self.status)
        _put(out, "extensions", self.extensions)
        return out


@dataclass(frozen=True)
class Film:
    id: str
    duration: Rational
    tracks: tuple
    selections: object = ABSENT
    extensions: object = ABSENT

    def selection_records(self):
        return () if isinstance(self.selections, Absent) else self.selections

    def to_dict(self):
        out = {"id": self.id, "duration": self.duration.to_wire(),
               "tracks": [t.to_dict() for t in self.tracks]}
        if _present(self.selections):
            out["selections"] = [s.to_dict() for s in self.selections]
        _put(out, "extensions", self.extensions)
        return out


@dataclass(frozen=True)
class Document:
    schema_version: int
    profile_id: str
    otio_version: str
    document_id: str
    clock: Clock
    definitions: tuple
    defaults: tuple
    film: Film
    title: object = ABSENT

    def definition_revisions(self, definition_id):
        return tuple(d for d in self.definitions if d.id == definition_id)

    def to_dict(self):
        """Normalized semantic representation in editable-view wire form."""
        out = {"schema_version": self.schema_version,
               "profile_id": self.profile_id,
               "otio_version": self.otio_version,
               "document_id": self.document_id,
               "clock": self.clock.to_dict(),
               "definitions": [d.to_dict() for d in self.definitions],
               "defaults": [d.to_dict() for d in self.defaults],
               "film": self.film.to_dict()}
        _put(out, "title", self.title)
        return out


def _list(value, path):
    if not isinstance(value, list):
        _fail(path, "expected an array")
    return value


def _locator(value, path):
    if not isinstance(value, str) or not value:
        _fail(path, "expected a locator string")
    if value.startswith("managed:"):
        if not _MANAGED_RE.match(value):
            _fail(path, "expected managed:<id>")
        return value
    if value.startswith("/") or "\\" in value or "://" in value \
            or ".." in value.split("/"):
        _fail(path, "expected a document-relative path without '..' segments")
    return value


def _digest(value, path):
    if not isinstance(value, str) or not _DIGEST_RE.match(value):
        _fail(path, "expected sha256:<64 lowercase hex>")
    return value


def _family(value, path, expected=None):
    if value not in _FAMILIES:
        _fail(path, "expected family picture or audio")
    if expected is not None and value != expected:
        _fail(path, f"family must equal its owning family {expected}")
    return value


def _parse_member(obj, path, clock_rate):
    _check_fields(obj, path, ["id", "locator", "digest"],
                  ["frames", "samples", "sample_rate"])
    _check_id(obj["id"], f"{path}/id", _MEMBER_ID_RE, "member")
    _locator(obj["locator"], f"{path}/locator")
    _digest(obj["digest"], f"{path}/digest")
    has_frames, has_samples = "frames" in obj, "samples" in obj
    if has_frames == has_samples:
        _fail(path, "a member supplies exactly one of frames/samples")
    if has_frames:
        if "sample_rate" in obj:
            _fail(f"{path}/sample_rate",
                  "a picture member carries no sample_rate")
        extent = Rational.from_wire(obj["frames"], f"{path}/frames", {"frames"})
        return Member(obj["id"], obj["locator"], obj["digest"], extent)
    extent = Rational.from_wire(obj["samples"], f"{path}/samples", {"samples"})
    if "sample_rate" not in obj:
        _fail(f"{path}/sample_rate", "an audio member carries sample_rate")
    if obj["sample_rate"] != clock_rate:
        _fail(f"{path}/sample_rate", "sample_rate must equal the clock")
    return Member(obj["id"], obj["locator"], obj["digest"], extent,
                  obj["sample_rate"])


def _parse_effects(obj, path, family):
    if "effects" not in obj:
        return ABSENT
    out = []
    for i, fx in enumerate(_list(obj["effects"], f"{path}/effects")):
        fpath = f"{path}/effects[{i}]"
        _check_fields(fx, fpath, ["id", "kind", "family", "value", "enabled"])
        _check_id(fx["id"], f"{fpath}/id", _LOCAL_ID_RE, "effect")
        _family(fx["family"], f"{fpath}/family", expected=family)
        if not isinstance(fx["enabled"], bool):
            _fail(f"{fpath}/enabled", "expected a boolean")
        out.append(Effect(
            fx["id"], fx["kind"], fx["family"],
            Rational.from_wire(fx["value"], f"{fpath}/value", {"linear"}),
            fx["enabled"]))
    return tuple(out)


def _parse_pin(obj, path, family):
    _check_fields(obj, path, ["family", "definition", "revision", "member"],
                  ["digest"])
    _family(obj["family"], f"{path}/family", expected=family)
    _check_id(obj["definition"], f"{path}/definition",
              _DEFINITION_ID_RE, "definition")
    _positive_int(obj["revision"], f"{path}/revision")
    _check_id(obj["member"], f"{path}/member", _MEMBER_ID_RE, "member")
    digest = ABSENT
    if "digest" in obj:
        digest = None if obj["digest"] is None else _digest(
            obj["digest"], f"{path}/digest")
    return Pin(obj["family"], obj["definition"], obj["revision"],
               obj["member"], digest)


def _member_selections(obj, path, family):
    if "selections" not in obj:
        return ABSENT
    out = []
    for i, rec in enumerate(_list(obj["selections"], f"{path}/selections")):
        rpath = f"{path}/selections[{i}]"
        _check_fields(rec, rpath, ["family", "member"])
        _family(rec["family"], f"{rpath}/family", expected=family)
        _check_id(rec["member"], f"{rpath}/member", _MEMBER_ID_RE, "member")
        out.append(MemberSelection(rec["family"], rec["member"]))
    return tuple(out)


def _time_units(family):
    return {"frames", "seconds"} if family == "picture" \
        else {"frames", "seconds", "samples"}


def _parse_item(obj, path, family, context):
    _mapping(obj, path)
    kind = obj.get("kind")
    _check_id(obj.get("item_id"), f"{path}/item_id", _LOCAL_ID_RE, "item")
    units = _time_units(family)
    common = (_optional_status(obj, path), _optional_extensions(obj, path))
    if kind == "gap":
        _check_fields(obj, path, ["item_id", "kind", "duration"],
                      ["status", "extensions"])
        return GapItem(
            obj["item_id"],
            Rational.from_wire(obj["duration"], f"{path}/duration", units),
            common[0], common[1])
    if kind == "clip":
        if context != "body":
            _fail(f"{path}/kind", "a clip lives only in a definition body")
        _check_fields(obj, path,
                      ["item_id", "kind", "member", "in", "duration", "speed"],
                      ["effects", "status", "extensions"])
        _check_id(obj["member"], f"{path}/member", _MEMBER_ID_RE, "member")
        return ClipItem(
            obj["item_id"], obj["member"],
            Rational.from_wire(obj["in"], f"{path}/in", units),
            Rational.from_wire(obj["duration"], f"{path}/duration", units),
            Rational.from_wire(obj["speed"], f"{path}/speed", {"multiplier"}),
            _parse_effects(obj, path, family), common[0], common[1])
    if kind == "use":
        _check_fields(obj, path,
                      ["item_id", "kind", "definition", "in", "duration",
                       "speed"],
                      ["name", "status", "extensions", "pins", "selections",
                       "note", "effects"])
        _check_id(obj["definition"], f"{path}/definition",
                  _DEFINITION_ID_RE, "definition")
        for key in ("name", "note"):
            if key in obj and not isinstance(obj[key], str):
                _fail(f"{path}/{key}", "expected a string")
        pins = ABSENT
        if "pins" in obj:
            pins = tuple(
                _parse_pin(rec, f"{path}/pins[{i}]", family)
                for i, rec in enumerate(_list(obj["pins"], f"{path}/pins")))
        return UseItem(
            obj["item_id"], obj["definition"],
            Rational.from_wire(obj["in"], f"{path}/in", units),
            Rational.from_wire(obj["duration"], f"{path}/duration", units),
            Rational.from_wire(obj["speed"], f"{path}/speed", {"multiplier"}),
            obj.get("name", ABSENT), pins,
            _member_selections(obj, path, family),
            obj.get("note", ABSENT), _parse_effects(obj, path, family),
            common[0], common[1])
    _fail(f"{path}/kind", "expected item kind use, clip, or gap")


def _parse_items(value, path, family, context):
    return tuple(
        _parse_item(item, f"{path}[{i}]", family, context)
        for i, item in enumerate(_list(value, path)))


def _parse_definition(obj, path, clock_rate):
    _check_fields(obj, path, ["id", "revision", "members", "body"],
                  ["selections", "extensions"])
    _check_id(obj["id"], f"{path}/id", _DEFINITION_ID_RE, "definition")
    _positive_int(obj["revision"], f"{path}/revision")
    members = tuple(
        _parse_member(m, f"{path}/members[{i}]", clock_rate)
        for i, m in enumerate(_list(obj["members"], f"{path}/members")))
    if not members:
        _fail(f"{path}/members", "expected at least one member")
    body_obj = _check_fields(obj["body"], f"{path}/body", ["items"])
    body = Body(_parse_items(body_obj["items"], f"{path}/body/items",
                             members[0].family, "body"))
    return DefinitionRevision(
        obj["id"], obj["revision"], members, body,
        _member_selections(obj, path, None),
        _optional_extensions(obj, path), _source=copy.deepcopy(dict(obj)))


def _parse_default(obj, path):
    _check_fields(obj, path, ["definition", "family", "revision", "member"])
    _check_id(obj["definition"], f"{path}/definition",
              _DEFINITION_ID_RE, "definition")
    _family(obj["family"], f"{path}/family")
    _positive_int(obj["revision"], f"{path}/revision")
    _check_id(obj["member"], f"{path}/member", _MEMBER_ID_RE, "member")
    return FamilyDefault(obj["definition"], obj["family"],
                         obj["revision"], obj["member"])


def _parse_document_selection(obj, path):
    _check_fields(obj, path, ["family", "definition", "revision", "member"])
    _family(obj["family"], f"{path}/family")
    _check_id(obj["definition"], f"{path}/definition",
              _DEFINITION_ID_RE, "definition")
    _positive_int(obj["revision"], f"{path}/revision")
    _check_id(obj["member"], f"{path}/member", _MEMBER_ID_RE, "member")
    return DocumentSelection(obj["family"], obj["definition"],
                             obj["revision"], obj["member"])


def parse_document(data):
    """Parse an editable-view mapping into a typed ``Document``.

    Wire rationals become ``Fraction`` values at this boundary.
    Version fields must match the frozen Section 1 values. No clock
    conversion and no file access happen here.
    """
    _check_fields(data, "document",
                  ["schema_version", "profile_id", "otio_version",
                   "document_id", "clock", "definitions", "defaults",
                   "film"], ["title"])
    if data["schema_version"] != SCHEMA_VERSION \
            or isinstance(data["schema_version"], bool):
        _fail("schema_version", f"expected {SCHEMA_VERSION}")
    if data["profile_id"] != PROFILE_ID:
        _fail("profile_id", f"expected {PROFILE_ID}")
    if data["otio_version"] != OTIO_VERSION:
        _fail("otio_version", f"expected {OTIO_VERSION}")
    _check_id(data["document_id"], "document_id",
              _DOCUMENT_ID_RE, "document")
    title = ABSENT
    if "title" in data:
        if not isinstance(data["title"], str):
            _fail("title", "expected a string")
        title = data["title"]
    clock_obj = _check_fields(data["clock"], "clock",
                              ["fps", "sample_rate"])
    fps = Rational.from_wire(clock_obj["fps"], "clock/fps",
                             {"frames_per_second"})
    sample_rate = _positive_int(clock_obj["sample_rate"],
                                "clock/sample_rate")
    clock = Clock(fps, sample_rate)
    definitions = tuple(
        _parse_definition(obj, f"definitions[{i}]", sample_rate)
        for i, obj in enumerate(_list(data["definitions"], "definitions")))
    if not definitions:
        _fail("definitions", "expected at least one definition revision")
    defaults = tuple(
        _parse_default(obj, f"defaults[{i}]")
        for i, obj in enumerate(_list(data["defaults"], "defaults")))
    film_obj = _check_fields(data["film"], "film",
                             ["id", "duration", "tracks"],
                             ["selections", "extensions"])
    _check_id(film_obj["id"], "film/id", _FILM_ID_RE, "film")
    tracks = []
    for i, tobj in enumerate(_list(film_obj["tracks"], "film/tracks")):
        tpath = f"film/tracks[{i}]"
        _check_fields(tobj, tpath, ["id", "family", "items"],
                      ["status", "extensions"])
        _check_id(tobj["id"], f"{tpath}/id", _LOCAL_ID_RE, "track")
        _family(tobj["family"], f"{tpath}/family")
        tracks.append(Track(
            tobj["id"], tobj["family"],
            _parse_items(tobj["items"], f"{tpath}/items",
                         tobj["family"], "track"),
            _optional_status(tobj, tpath),
            _optional_extensions(tobj, tpath)))
    if not tracks:
        _fail("film/tracks", "expected at least one track")
    film_selections = ABSENT
    if "selections" in film_obj:
        film_selections = tuple(
            _parse_document_selection(
                rec, f"film/selections[{i}]")
            for i, rec in enumerate(
                _list(film_obj["selections"], "film/selections")))
    film = Film(
        film_obj["id"],
        Rational.from_wire(film_obj["duration"], "film/duration",
                           {"frames", "seconds"}),
        tuple(tracks), film_selections,
        _optional_extensions(film_obj, "film"))
    return Document(SCHEMA_VERSION, PROFILE_ID, OTIO_VERSION,
                    data["document_id"], clock, definitions, defaults,
                    film, title)


@dataclass(frozen=True)
class PlacementPath:
    film_id: str
    track_id: str
    item_id: str

    def __str__(self):
        return f"{self.film_id}/{self.track_id}/{self.item_id}"


def parse_placement_path(path):
    """Parse ``<film>/<track>/<item>`` or raise ``PlacementPathError``."""
    if not isinstance(path, str):
        raise PlacementPathError(path, "expected a placement path string")
    parts = path.split("/")
    if len(parts) != 3:
        raise PlacementPathError(
            path, "expected <film-id>/<track-id>/<item_id>")
    film_id, track_id, item_id = parts
    for segment, pattern, label in (
            (film_id, _FILM_ID_RE, "film"),
            (track_id, _LOCAL_ID_RE, "track"),
            (item_id, _LOCAL_ID_RE, "item")):
        if not pattern.match(segment):
            raise PlacementPathError(
                path, f"invalid {label} segment {segment!r}")
    return PlacementPath(film_id, track_id, item_id)


def make_placement_path(film_id, track_id, item_id):
    path = f"{film_id}/{track_id}/{item_id}"
    parse_placement_path(path)
    return path


@dataclass(frozen=True)
class Diagnostic:
    """One structured diagnostic in the Section 11.1 shape."""

    stage: str
    code: str
    path: str
    expected: object
    actual: object
    remedy: str
    paths: tuple = None
    kind: str = None

    def to_dict(self):
        out = {"stage": self.stage, "code": self.code, "path": self.path}
        if self.paths is not None:
            out["paths"] = list(self.paths)
        if self.kind is not None:
            out["kind"] = self.kind
        out["expected"] = copy.deepcopy(self.expected)
        out["actual"] = copy.deepcopy(self.actual)
        out["remedy"] = self.remedy
        return out


def _sorted(diags):
    return tuple(sorted(
        diags,
        key=lambda d: (d.path, d.code,
                       json.dumps(d.actual, sort_keys=True,
                                  ensure_ascii=False, default=str))))


def _deep_json_equal(left, right):
    """Recursive type-sensitive deep JSON equality (Sections 3.1, 7, 10.2).

    Object key order is ignored and array order is respected. JSON
    types are distinct: ``false`` is not ``0``, ``true`` is not ``1``,
    and ``null`` is not ``false`` or ``0``, at any nesting depth.
    Numbers compare by value across the Python ``int`` and ``float``
    representations of a JSON number.
    """
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) \
            and left == right
    if isinstance(left, Mapping) or isinstance(right, Mapping):
        if not (isinstance(left, Mapping) and isinstance(right, Mapping)):
            return False
        if set(left) != set(right):
            return False
        return all(_deep_json_equal(left[key], right[key]) for key in left)
    if isinstance(left, (list, tuple)) or isinstance(right, (list, tuple)):
        if not (isinstance(left, (list, tuple))
                and isinstance(right, (list, tuple))):
            return False
        if len(left) != len(right):
            return False
        return all(_deep_json_equal(a, b) for a, b in zip(left, right))
    if left is None or right is None:
        return left is right
    if isinstance(left, (int, float)) or isinstance(right, (int, float)):
        return isinstance(left, (int, float)) \
            and isinstance(right, (int, float)) and left == right
    return type(left) is type(right) and left == right


def definition_conflict_diagnostics(doc):
    """Stage 2: duplicated ``(definition, revision)`` keys (Section 7)."""
    groups = {}
    for i, defn in enumerate(doc.definitions):
        groups.setdefault(defn.key, []).append((i, defn))
    diags = []
    for (definition_id, revision), occurrences in groups.items():
        if len(occurrences) < 2:
            continue
        bodies = [d._source if d._source is not None else d.to_dict()
                  for _, d in occurrences]
        identical = all(_deep_json_equal(body, bodies[0])
                        for body in bodies[1:])
        diags.append(Diagnostic(
            "identity", "DEFINITION_CONFLICT",
            f"definitions/{definition_id}@{revision}",
            "unique (definition, revision) key",
            {"definition": definition_id, "revision": revision,
             "count": len(occurrences)},
            f"keep one body for ({definition_id}, {revision}) "
            "and renumber or remove the other",
            paths=tuple(f"definitions[{i}]" for i, _ in occurrences),
            kind="identical_duplicate" if identical
            else "conflicting_duplicate"))
    return _sorted(diags)


def _duplicate_group(parent_path, label, expected, pairs):
    by_value = {}
    for value, occurrence in pairs:
        by_value.setdefault(value, []).append(occurrence)
    return [Diagnostic(
        "identity", "DUPLICATE_ID", parent_path, expected, value,
        f"rename or remove the duplicate {label}",
        paths=tuple(paths))
        for value, paths in by_value.items() if len(paths) > 1]


def local_identity_diagnostics(doc):
    """Stage 3: local duplicate ids and conflicting defaults (Section 7)."""
    diags = []
    diags += _duplicate_group(
        "film/tracks", "track id", "unique track id within the film",
        [(t.id, f"film/tracks[{i}]")
         for i, t in enumerate(doc.film.tracks)])
    for i, defn in enumerate(doc.definitions):
        diags += _duplicate_group(
            f"definitions[{i}]/members", "member id",
            f"unique member id within ({defn.id}, {defn.revision})",
            [(m.id, f"definitions[{i}]/members[{j}]")
             for j, m in enumerate(defn.members)])
        diags += _item_duplicate_diags(
            defn.body.items, f"definitions[{i}]/body/items")
    for ti, track in enumerate(doc.film.tracks):
        diags += _item_duplicate_diags(
            track.items, f"film/tracks[{ti}]/items")
    defaults = {}
    for i, rec in enumerate(doc.defaults):
        defaults.setdefault((rec.definition, rec.family), []).append((i, rec))
    for (definition_id, family), occurrences in defaults.items():
        distinct = sorted({(r.revision, r.member) for _, r in occurrences})
        if len(distinct) > 1:
            diags.append(Diagnostic(
                "identity", "CONFLICTING_SELECTION",
                f"defaults/{definition_id}/{family}",
                "one default per (definition, family)",
                [{"definition": definition_id, "family": family,
                  "revision": rev, "member": member}
                 for rev, member in distinct],
                "keep one default per (definition, family)",
                paths=tuple(f"defaults[{i}]" for i, _ in occurrences)))
    return _sorted(diags)


def _item_duplicate_diags(items, parent_path):
    diags = _duplicate_group(
        parent_path, "item_id",
        f"unique item_id within {parent_path}",
        [(item.item_id, f"{parent_path}[{i}]")
         for i, item in enumerate(items)])
    for i, item in enumerate(items):
        effects = getattr(item, "effects", ABSENT)
        if _present(effects):
            diags += _duplicate_group(
                f"{parent_path}[{i}]/effects", "effect id",
                f"unique effect id within item {item.item_id}",
                [(e.id, f"{parent_path}[{i}]/effects[{j}]")
                 for j, e in enumerate(effects)])
    return diags


def _definition_edges(doc):
    """``(source id, target id, body item path)`` in document order."""
    edges = []
    for i, defn in enumerate(doc.definitions):
        for j, item in enumerate(defn.body.items):
            if isinstance(item, UseItem):
                edges.append((defn.id, item.definition,
                              f"definitions[{i}]/body/items[{j}]"))
    return edges


def definition_graph(doc):
    """Definition-id dependency graph from body uses, in document order."""
    graph = {}
    for defn in doc.definitions:
        graph.setdefault(defn.id, [])
    for source, target, _path in _definition_edges(doc):
        graph.setdefault(source, [])
        graph.setdefault(target, [])
        if target not in graph[source]:
            graph[source].append(target)
    return {key: tuple(value) for key, value in graph.items()}


def transitive_dependencies(doc, definition_id):
    """Every definition id reachable from ``definition_id``, in order.

    The start id itself is excluded. Cycles terminate: each id is
    reported at most once.
    """
    graph = definition_graph(doc)
    seen, order = {definition_id}, []
    queue = list(graph.get(definition_id, ()))
    head = 0
    while head < len(queue):
        node = queue[head]
        head += 1
        if node in seen:
            continue
        seen.add(node)
        order.append(node)
        queue.extend(graph.get(node, ()))
    return tuple(order)


def reference_cycle_diagnostics(doc):
    """Stage 4 first: cycles in nested definition references (Section 6.4)."""
    graph = definition_graph(doc)
    edge_path = {}
    for source, target, path in _definition_edges(doc):
        edge_path.setdefault((source, target), path)
    diags, state, stack = [], {}, []

    def visit(node):
        state[node] = "open"
        stack.append(node)
        for target in graph.get(node, ()):
            if state.get(target) == "open":
                cycle = stack[stack.index(target):] + [target]
                diags.append(Diagnostic(
                    "references", "REFERENCE_CYCLE",
                    edge_path[(node, target)],
                    "acyclic definition references", cycle,
                    "break the cycle in definition references",
                    paths=tuple(edge_path[(n, t)] for n, t in
                                zip(cycle, cycle[1:]))))
            elif target not in state:
                visit(target)
        stack.pop()
        state[node] = "done"

    for node in graph:
        if node not in state:
            visit(node)
    return _sorted(diags)


def nesting_diagnostics(doc):
    """Stage 4 second: a ``use`` inside a definition body (Section 6.4)."""
    diags = []
    for i, defn in enumerate(doc.definitions):
        for j, item in enumerate(defn.body.items):
            if isinstance(item, UseItem):
                diags.append(Diagnostic(
                    "references", "NESTING_TOO_DEEP",
                    f"definitions[{i}]/body/items[{j}]",
                    "at most one definition level: body clips and gaps only",
                    item.definition,
                    "flatten the nested use to one definition level"))
    return _sorted(diags)


def reference_diagnostics(doc):
    """Stage 4 with its frozen order: cycles first, then nesting."""
    cycles = reference_cycle_diagnostics(doc)
    return cycles if cycles else nesting_diagnostics(doc)


def identity_diagnostics(doc):
    """Stages 2-4 in frozen precedence; the first failing stage wins."""
    for stage in (definition_conflict_diagnostics,
                  local_identity_diagnostics, reference_diagnostics):
        diags = stage(doc)
        if diags:
            return diags
    return ()


def _existence(doc):
    """Existence maps merged over duplicate keys, for dangling checks."""
    ids, by_key = set(), {}
    for defn in doc.definitions:
        ids.add(defn.id)
        members = by_key.setdefault(defn.key, {})
        for member in defn.members:
            members.setdefault(member.id, member)
    return ids, by_key


def _dangling_triple(ids, by_key, definition_id, revision, member_id, family):
    """Cause string when a triple names nothing usable, else ``None``."""
    if definition_id not in ids:
        return "missing-definition"
    members = by_key.get((definition_id, revision))
    if members is None:
        return "missing-revision"
    member = members.get(member_id)
    if member is None:
        return "missing-member"
    if member.family != family:
        return "wrong-family-member"
    return None


def _dangling_diag(path, cause, definition_id, revision, member_id):
    actual = {"definition": definition_id, "cause": cause}
    if cause != "missing-definition":
        actual["revision"] = revision
    if cause in ("missing-member", "wrong-family-member"):
        actual["member"] = member_id
    return Diagnostic(
        "resolution", "UNRESOLVED", path,
        "existing (definition, revision, member)", actual,
        "add the named definition revision and member, or retarget "
        "the reference")


def dangling_reference_diagnostics(doc):
    """Authored references that name no existing target (Section 8.3).

    Every authored reference is checked where it lives: a track use's
    definition, its pins and local selections, definition composition
    selections, document selections, family defaults, and body clip
    members. Per-placement selection precedence is a separate question
    answered by :func:`resolve_identity`; this function only names
    references that point at nothing.
    """
    ids, by_key = _existence(doc)
    diags = []

    def check_triple(path, definition_id, revision, member_id, family):
        cause = _dangling_triple(ids, by_key, definition_id, revision,
                                 member_id, family)
        if cause:
            diags.append(_dangling_diag(path, cause, definition_id,
                                        revision, member_id))

    for i, defn in enumerate(doc.definitions):
        for j, item in enumerate(defn.body.items):
            if isinstance(item, ClipItem):
                member = by_key.get(defn.key, {}).get(item.member)
                cause = None
                if member is None:
                    cause = "missing-member"
                elif defn.members and member.family != defn.members[0].family:
                    cause = "wrong-family-member"
                if cause:
                    diags.append(_dangling_diag(
                        f"definitions[{i}]/body/items[{j}]/member", cause,
                        defn.id, defn.revision, item.member))
        for j, sel in enumerate(defn.selection_records()):
            members = by_key.get(defn.key, {})
            member = members.get(sel.member)
            cause = None
            if member is None:
                cause = "missing-member"
            elif member.family != sel.family:
                cause = "wrong-family-member"
            if cause:
                diags.append(_dangling_diag(
                    f"definitions[{i}]/selections[{j}]/member", cause,
                    defn.id, defn.revision, sel.member))
    for i, rec in enumerate(doc.defaults):
        check_triple(f"defaults[{i}]", rec.definition, rec.revision,
                     rec.member, rec.family)
    for i, rec in enumerate(doc.film.selection_records()):
        check_triple(f"film/selections[{i}]", rec.definition, rec.revision,
                     rec.member, rec.family)
    defaults = {}
    for rec in doc.defaults:
        defaults.setdefault((rec.definition, rec.family), rec)
    for ti, track in enumerate(doc.film.tracks):
        for ii, item in enumerate(track.items):
            if not isinstance(item, UseItem):
                continue
            ipath = f"film/tracks[{ti}]/items[{ii}]"
            if item.definition not in ids:
                diags.append(_dangling_diag(
                    f"{ipath}/definition", "missing-definition",
                    item.definition, None, None))
            for pi, pin in enumerate(item.pin_records):
                check_triple(f"{ipath}/pins[{pi}]", pin.definition,
                             pin.revision, pin.member, pin.family)
            default = defaults.get((item.definition, track.family))
            if default is not None:
                for si, sel in enumerate(item.selection_records):
                    check_triple(f"{ipath}/selections[{si}]/member",
                                 item.definition, default.revision,
                                 sel.member, sel.family)
    return _sorted(diags)


@dataclass(frozen=True)
class Placement:
    """One use addressed by its placement path."""

    path: str
    film_id: str
    track_id: str
    track_family: str
    track_index: int
    item_index: int
    item_id: str
    use: UseItem

    @property
    def definition_id(self):
        return self.use.definition


@dataclass(frozen=True)
class DocumentIndex:
    """Trusted lookups over a document, built before any resolution.

    Keys with conflicting duplicates are excluded rather than resolved
    by position: a duplicated ``(definition, revision)`` key, an
    ambiguous default or document selection, a duplicated member id,
    and an ambiguous placement path never enter the maps. The
    diagnostics functions name those faults.
    """

    document: Document
    definitions: Mapping
    members_by_key: Mapping
    defaults: Mapping
    doc_selections: Mapping
    conflicting_defaults: frozenset
    conflicting_doc_selections: frozenset
    definition_ids: frozenset
    placements: tuple
    _by_path: Mapping
    _existence_by_key: Mapping

    def definition_revision(self, definition_id, revision):
        return self.definitions.get((definition_id, revision))

    def member(self, definition_id, revision, member_id):
        return self.members_by_key.get(
            (definition_id, revision), {}).get(member_id)

    def default_for(self, definition_id, family):
        return self.defaults.get((definition_id, family))

    def document_selection_for(self, definition_id, family):
        return self.doc_selections.get((definition_id, family))

    def placement(self, path):
        return self._by_path.get(path)

    def placements_named(self, name):
        """Placements whose display name equals ``name``, in order."""
        return tuple(
            p for p in self.placements
            if _present(p.use.name) and p.use.name == name)


def build_index(doc):
    groups = {}
    for i, defn in enumerate(doc.definitions):
        groups.setdefault(defn.key, []).append(defn)
    definitions, members_by_key = {}, {}
    for key, revisions in groups.items():
        if len(revisions) != 1:
            continue
        defn = revisions[0]
        definitions[key] = defn
        counts = {}
        for member in defn.members:
            counts[member.id] = counts.get(member.id, 0) + 1
        members_by_key[key] = {
            m.id: m for m in defn.members if counts[m.id] == 1}
    defaults, conflicting_defaults = {}, set()
    grouped = {}
    for rec in doc.defaults:
        grouped.setdefault((rec.definition, rec.family), []).append(rec)
    for key, records in grouped.items():
        distinct = {(r.revision, r.member) for r in records}
        if len(distinct) == 1:
            defaults[key] = records[0]
        else:
            conflicting_defaults.add(key)
    doc_selections, conflicting_doc_selections = {}, set()
    grouped = {}
    for rec in doc.film.selection_records():
        grouped.setdefault((rec.definition, rec.family), []).append(rec)
    for key, records in grouped.items():
        distinct = {(r.revision, r.member) for r in records}
        if len(distinct) == 1:
            doc_selections[key] = records[0]
        else:
            conflicting_doc_selections.add(key)
    placements = []
    for ti, track in enumerate(doc.film.tracks):
        for ii, item in enumerate(track.items):
            if isinstance(item, UseItem):
                placements.append(Placement(
                    make_placement_path(doc.film.id, track.id,
                                        item.item_id),
                    doc.film.id, track.id, track.family, ti, ii,
                    item.item_id, item))
    counts = {}
    for placement in placements:
        counts[placement.path] = counts.get(placement.path, 0) + 1
    by_path = {p.path: p for p in placements if counts[p.path] == 1}
    existence_by_key = {}
    for defn in doc.definitions:
        members = existence_by_key.setdefault(defn.key, {})
        for member in defn.members:
            members.setdefault(member.id, member)
    return DocumentIndex(
        doc, definitions, members_by_key, defaults, doc_selections,
        frozenset(conflicting_defaults),
        frozenset(conflicting_doc_selections),
        frozenset(d.id for d in doc.definitions),
        tuple(placements), by_path, existence_by_key)


index_document = build_index


def find_placement(index, path):
    """Placement for a valid path, ``None`` for a valid absent path.

    A malformed path raises :class:`PlacementPathError`.
    """
    parse_placement_path(path)
    return index.placement(path)


@dataclass(frozen=True)
class IdentityResolution:
    """The selected ``(definition, revision, member)`` for one placement.

    This is the identity part of a Section 8 resolver result. It
    carries no source range: composing ranges needs clock conversion,
    which is outside this module.
    """

    placement: str
    family: str
    definition: str
    revision: object = None
    member: object = None
    digest: object = None
    selection_source: object = None
    status: str = "unresolved"
    code: object = None
    cause: object = None

    @property
    def is_pinned(self):
        return self.selection_source == "local-pin"

    @property
    def is_follower(self):
        return self.selection_source in (
            "local-selection", "composition-selection",
            "document-selection", "family-default")

    def to_dict(self):
        out = {"placement": self.placement, "family": self.family,
               "definition": self.definition, "revision": self.revision,
               "member": self.member, "digest": self.digest,
               "selection_source": self.selection_source,
               "status": self.status}
        if self.code is not None:
            out["code"] = self.code
        if self.cause is not None:
            out["cause"] = self.cause
        return out


def is_pinned_use(use):
    """True when a use carries at least one local pin record."""
    return bool(use.pin_records)


def _unresolved(placement, family, definition, code, source=None,
                cause=None):
    return IdentityResolution(
        placement.path, family, definition, None, None, None,
        source, "unresolved", code, cause)


def _lookup_member(index, definition_id, revision, member_id, family):
    # The existence map records every revision, including disputed
    # keys excluded from the trusted map, so a missing revision is
    # told apart from a missing member.
    cause = _dangling_triple(
        index.definition_ids, index._existence_by_key,
        definition_id, revision, member_id, family)
    return index.member(definition_id, revision, member_id), cause


def resolve_identity(index, placement):
    """Resolve one placement's identity by Section 8.2 precedence.

    First present wins and failure never falls through: a pin (or a
    local selection, composition selection, document selection, or
    default) that names a missing target leaves the placement
    unresolved instead of trying the next level.
    """
    if isinstance(placement, str):
        found = find_placement(index, placement)
        if found is None:
            raise PlacementPathError(
                placement, "no placement at this path")
        placement = found
    use, family = placement.use, placement.track_family
    definition_id = use.definition
    pins = [p for p in use.pin_records if p.family == family]
    selections = [s for s in use.selection_records
                  if s.family == family]
    chosen = None
    if pins:
        claims = {(p.definition, p.revision, p.member, p.digest_claim)
                  for p in pins}
        if len(claims) > 1:
            return _unresolved(placement, family, definition_id,
                               "CONFLICTING_SELECTION")
        pin = pins[0]
        chosen = (pin.definition, pin.revision, pin.member,
                  "local-pin", pin)
    elif selections:
        if len({s.member for s in selections}) > 1:
            return _unresolved(placement, family, definition_id,
                               "CONFLICTING_SELECTION")
        default = index.default_for(definition_id, family)
        if default is None:
            return _unresolved(placement, family, definition_id,
                               "UNRESOLVED", "local-selection",
                               "no-selection")
        chosen = (definition_id, default.revision, selections[0].member,
                  "local-selection", None)
    else:
        key = (definition_id, family)
        if key in index.conflicting_doc_selections:
            return _unresolved(placement, family, definition_id,
                               "CONFLICTING_SELECTION")
        doc_rec = index.document_selection_for(definition_id, family)
        default = index.default_for(definition_id, family)
        candidate = doc_rec.revision if doc_rec is not None \
            else default.revision if default is not None else None
        comp = []
        if candidate is not None:
            defn = index.definition_revision(definition_id, candidate)
            if defn is not None:
                comp = [s for s in defn.selection_records()
                        if s.family == family]
        if comp:
            if len({s.member for s in comp}) > 1:
                return _unresolved(placement, family, definition_id,
                                   "CONFLICTING_SELECTION")
            chosen = (definition_id, candidate, comp[0].member,
                      "composition-selection", None)
        elif doc_rec is not None:
            chosen = (doc_rec.definition, doc_rec.revision,
                      doc_rec.member, "document-selection", None)
        elif default is not None:
            chosen = (default.definition, default.revision,
                      default.member, "family-default", None)
        else:
            return _unresolved(placement, family, definition_id,
                               "UNRESOLVED", None, "no-selection")
    def_id, revision, member_id, source, pin = chosen
    member, cause = _lookup_member(index, def_id, revision, member_id,
                                   family)
    if member is None or cause is not None:
        return _unresolved(placement, family, def_id, "UNRESOLVED",
                           source, cause)
    if pin is not None and _present(pin.digest):
        if pin.digest is None:
            return _unresolved(placement, family, def_id,
                               "MISSING_DIGEST", source, "missing-digest")
        if pin.digest != member.digest:
            return _unresolved(placement, family, def_id,
                               "DIGEST_MISMATCH", source, "digest-mismatch")
    return IdentityResolution(
        placement.path, family, def_id, revision, member_id,
        member.digest, source, "resolved")


def resolve_identities(index):
    """Identity for every placement, in track then item order."""
    return tuple(resolve_identity(index, p) for p in index.placements)
