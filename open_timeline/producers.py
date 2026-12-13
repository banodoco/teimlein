"""Producer capability declarations and the shared capability check (OCD-10b).

Run as ``python -m open_timeline.producers PATH [--json]`` with optional
scope flags (``--placement``, ``--family``, ``--alpha`` / ``--no-alpha``,
``--audio`` / ``--no-audio``, ``--access``, ``--proxy-policy``), or as
``python -m open_timeline.producers --capabilities --json`` to print the
capability set this freeze admits (none).

A producer declaration is data inside the editable view, under the one
extension key validation and rendering already interpret for this
purpose: ``vendor.producer`` on a document, film, track, definition,
use, or clip node. Its facets are plain JSON over the decoded editable
view:

- ``required``: only the exact boolean ``true`` makes a claim required.
  ``false``, absent, or any non-boolean value keeps the whole object
  inert opaque extension data (Section 10.2), preserved verbatim by
  formatting and inspection.
- ``producer``: optional producer identifier string.
- ``schema_version``: declaration schema; ``0`` when present.
- ``ports``: versioned ports, each ``{name, version, family, alpha,
  audio, sequence_only}`` with integer ``version`` of at least 1.
- ``inputs``: input slots, each ``{name, family}``.
- ``outputs``: declared outputs, shaped like ports; ``sequence_only``
  outputs can be consumed only in order.
- ``defaults``: per-name default values. Time-named defaults (``in``,
  ``duration``, ``start``, ``end``, ``at``) must be rational wire
  objects (Section 3.1); other defaults are opaque JSON.
- ``time_request``: ``{start, end, at, duration, access}`` where the
  time fields are rational wire objects and ``access`` is ``direct``,
  ``sequence``, or ``bounded-replay``.
- ``alpha`` / ``audio``: boolean top-level capability flags, combined
  with the same flags on ports and outputs.
- ``sequence_only``: boolean top-level sequence-only output flag.
- ``proxy_policy``: ``never``, ``declared-only``, or
  ``allow-substitution``. Absence is recorded as ``undeclared`` in the
  extracted requirements; no proxy substitution is admitted here.

Parsing, formatting, inspecting, validating, and rendering never
import, probe, install, fetch, or execute a referenced producer
(Section 9.2). This module executes nothing at import beyond defining
the shapes below, and :func:`invoke_producer` is the only invocation
entry point: a separately called function that refuses by default
(and, in this freeze, always; see Decisions) without side effects.

Decisions
---------
- The declaration stays under the legacy ``vendor.producer`` extension
  key, because validation and rendering already recognise a required
  claim there (Sections 9-10). Facets are plain editable-view JSON
  only: no interchange (OTIO) metadata conventions, logic, or imports
  appear in this module, and every entry point works over the decoded
  editable view.
- A claim is required only when its top-level ``required`` is the
  boolean ``True``. Every other shape at any ``vendor.producer``-like
  key stays inert and preserved, matching the Sections 9-10 boundary
  the existing text and render tests pin down.
- No producer capability is admitted in this freeze (Section 13 lists
  producers as unclaimed; Section 9.2 defines no invocation wire
  shape). Any in-scope required claim is therefore unsupported.
  Facets are parsed tolerantly only to extract requirements and to
  detect the sequence-only direct-access case; a malformed facet in a
  required claim collapses to the same ``UNSUPPORTED_PRODUCER``
  diagnostic (``actual`` is the whole claim), never a structure
  fault, and never an execution.
- ``UNSUPPORTED_SEEK`` replaces ``UNSUPPORTED_PRODUCER`` for one claim
  when sequence-only output meets a direct access request, whether
  the declaration itself declares ``time_request.access: direct`` or
  a scoped output request asks for ``access: direct`` (Section 9.2).
  The renderer makes no direct request of its own, so it sees
  ``UNSUPPORTED_SEEK`` only for declared-direct claims.
- :func:`invoke_producer` always raises ``EXECUTION_DENIED`` in this
  freeze, even when handed an executor or an admission object: it
  calls nothing, writes nothing, and installs nothing. The scheduler
  parameters are reserved so a future freeze that admits a producer
  kind can grant admission without changing the refusal path.
- Scoped checking is structural: placement paths, track families,
  effective status (Section 6.5), and definition-id references. A
  definition claim is in scope when any in-scope use references that
  definition id (any revision); revision-precise scoping would
  duplicate resolution and is deferred. Frame-range narrowing stays
  with the renderer, which checks claims per output segment.
- Floats are rejected as non-finite input at file loading (strict
  loading reused from ``open_timeline.inspect``) and are malformed
  when they appear in the declaration's own time fields, because
  exact rational time forbids floats there. Floats elsewhere in
  extension data remain opaque preserved JSON.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from dataclasses import dataclass
from decimal import Decimal

from open_timeline.identity import InvalidSchemaError
from open_timeline.identity import Rational

__all__ = [
    "PRODUCER_EXTENSION_KEY",
    "DECLARATION_SCHEMA_VERSION",
    "PROXY_POLICIES",
    "ACCESS_KINDS",
    "ADMITTED_REQUIREMENTS",
    "PortDeclaration",
    "ProducerDeclaration",
    "OutputRequest",
    "ProducerCapabilityError",
    "ProducerExecutionDenied",
    "is_required_claim",
    "parse_declaration",
    "capability_requirements",
    "unsupported_requirements",
    "claim_diagnostics",
    "node_diagnostics",
    "required_diagnostics",
    "scoped_diagnostics",
    "requirements_for",
    "diagnose",
    "capabilities",
    "invoke_producer",
    "load_document",
    "main",
]

PRODUCER_EXTENSION_KEY = "vendor.producer"
DECLARATION_SCHEMA_VERSION = 0
PROXY_POLICIES = ("never", "declared-only", "allow-substitution")
ACCESS_KINDS = ("direct", "sequence", "bounded-replay")
ADMITTED_REQUIREMENTS = frozenset()

_FAMILIES = ("picture", "audio")
_TIME_UNITS = ("frames", "seconds", "samples", "hertz", "frames_per_second")
_TIME_DEFAULT_KEYS = ("in", "duration", "start", "end", "at")
_TIME_REQUEST_KEYS = ("start", "end", "at", "duration")


class ProducerCapabilityError(ValueError):
    """A producer-capability failure carrying one Section 11 diagnostic."""

    code = "INVALID_RANGE"

    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        self.code = diagnostic["code"]
        super().__init__(
            f"{diagnostic['code']} {diagnostic['path']}: "
            f"{diagnostic['remedy']}")


class ProducerExecutionDenied(ProducerCapabilityError):
    """Refused producer invocation; nothing was launched or written."""

    code = "EXECUTION_DENIED"


_STAGES = {
    "INVALID_SCHEMA": "structure",
    "EXECUTION_DENIED": "operation",
    "INVALID_RANGE": "operation",
}


def _diag(code, path, expected, actual, remedy):
    return {
        "stage": _STAGES.get(code, "capability"),
        "code": code,
        "path": path,
        "expected": copy.deepcopy(expected),
        "actual": copy.deepcopy(actual),
        "remedy": remedy,
    }


def _sorted(diags):
    return sorted(
        diags,
        key=lambda d: (
            d["path"],
            d["code"],
            json.dumps(d["actual"], sort_keys=True, ensure_ascii=False,
                       default=str),
        ),
    )


def _assert_finite(data):
    """Reject non-finite numbers in already-decoded JSON input."""
    def walk(value, path):
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ProducerCapabilityError(_diag(
                    "INVALID_SCHEMA", path or "document",
                    "a finite JSON number",
                    "NaN" if math.isnan(value)
                    else ("Infinity" if value > 0 else "-Infinity"),
                    "encode the number as a finite JSON number"))
            return
        if isinstance(value, Decimal):
            if not value.is_finite():
                raise ProducerCapabilityError(_diag(
                    "INVALID_SCHEMA", path or "document",
                    "a finite JSON number", str(value),
                    "encode the number as a finite JSON number"))
            return
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}/{key}" if path else str(key))
            return
        if isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")

    walk(data, "")


def _is_rational_wire(value):
    try:
        Rational.from_wire(value, "value", _TIME_UNITS)
    except (InvalidSchemaError, ValueError, TypeError):
        return False
    return True


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_required_claim(claim):
    """True only for an object whose top-level ``required`` is boolean true."""
    return isinstance(claim, dict) and claim.get("required") is True


@dataclass(frozen=True)
class PortDeclaration:
    """One versioned port or declared output from a producer claim."""

    name: object = None
    version: object = None
    family: object = None
    alpha: bool = False
    audio: bool = False
    sequence_only: bool = False

    def requirement(self, kind):
        name = self.name if isinstance(self.name, str) and self.name else "?"
        if _is_int(self.version):
            return f"{kind}:{name}@{self.version}"
        return f"{kind}:{name}"


@dataclass(frozen=True)
class ProducerDeclaration:
    """Tolerantly parsed facets of one ``vendor.producer`` claim."""

    producer_id: object = None
    schema_version: object = None
    ports: tuple = ()
    inputs: tuple = ()
    outputs: tuple = ()
    defaults: object = None
    time_request: object = None
    alpha: bool = False
    audio: bool = False
    sequence_only: bool = False
    proxy_policy: object = None
    malformed: tuple = ()
    raw: object = None

    @property
    def direct_access(self):
        return isinstance(self.time_request, dict) \
            and self.time_request.get("access") == "direct"


def _parse_port(entry, kind, malformed):
    if not isinstance(entry, dict):
        malformed.append(f"{kind} entry is not an object")
        return PortDeclaration()
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        malformed.append(f"{kind} name must be a non-empty string")
    version = entry.get("version")
    if "version" in entry and not (_is_int(version) and version >= 1):
        malformed.append(f"{kind} version must be an integer of at least 1")
    family = entry.get("family")
    if family is not None and family not in _FAMILIES:
        malformed.append(f"{kind} family must be picture or audio")
    flags = {}
    for key in ("alpha", "audio", "sequence_only"):
        value = entry.get(key, False)
        if not isinstance(value, bool):
            malformed.append(f"{kind} {key} must be a boolean")
            value = False
        flags[key] = value
    return PortDeclaration(
        name=name, version=version if _is_int(version) else None,
        family=family, **flags)


def parse_declaration(claim):
    """Parse the facets of one claim tolerantly; never executes anything.

    Malformed facet descriptions are collected in
    ``ProducerDeclaration.malformed`` instead of raising, so a required
    claim with a bad facet is still recognised (and unsupported) by
    :func:`claim_diagnostics`. Optional claims parse the same way but
    produce no diagnostics and no requirements.
    """
    malformed = []
    if not isinstance(claim, dict):
        return ProducerDeclaration(
            malformed=("declaration is not an object",),
            raw=copy.deepcopy(claim))
    producer_id = claim.get("producer")
    if producer_id is not None \
            and not (isinstance(producer_id, str) and producer_id):
        malformed.append("producer must be a non-empty string")
    schema_version = claim.get("schema_version")
    if schema_version is not None \
            and schema_version != DECLARATION_SCHEMA_VERSION:
        malformed.append("schema_version must be 0")
    ports = []
    if "ports" in claim:
        if not isinstance(claim["ports"], list):
            malformed.append("ports must be an array")
        else:
            ports = [_parse_port(p, "port", malformed)
                     for p in claim["ports"]]
    outputs = []
    if "outputs" in claim:
        if not isinstance(claim["outputs"], list):
            malformed.append("outputs must be an array")
        else:
            outputs = [_parse_port(o, "output", malformed)
                       for o in claim["outputs"]]
    inputs = []
    if "inputs" in claim:
        if not isinstance(claim["inputs"], list):
            malformed.append("inputs must be an array")
        else:
            for entry in claim["inputs"]:
                if not isinstance(entry, dict) \
                        or not isinstance(entry.get("name"), str) \
                        or not entry.get("name"):
                    malformed.append(
                        "input slot name must be a non-empty string")
                    inputs.append("?")
                    continue
                if entry.get("family") is not None \
                        and entry.get("family") not in _FAMILIES:
                    malformed.append("input family must be picture or audio")
                inputs.append(entry["name"])
    defaults = claim.get("defaults")
    if defaults is not None:
        if not isinstance(defaults, dict):
            malformed.append("defaults must be an object")
            defaults = None
        else:
            for key in _TIME_DEFAULT_KEYS:
                if key in defaults and not _is_rational_wire(defaults[key]):
                    malformed.append(
                        f"defaults/{key} must be a rational wire object")
    time_request = claim.get("time_request")
    if time_request is not None:
        if not isinstance(time_request, dict):
            malformed.append("time_request must be an object")
            time_request = None
        else:
            access = time_request.get("access")
            if access is not None and access not in ACCESS_KINDS:
                malformed.append("time_request access is not a known kind")
            for key in _TIME_REQUEST_KEYS:
                if key in time_request \
                        and not _is_rational_wire(time_request[key]):
                    malformed.append(
                        f"time_request/{key} must be a rational wire object")
    alpha = claim.get("alpha", False)
    audio = claim.get("audio", False)
    sequence_only = claim.get("sequence_only", False)
    for key, value in (("alpha", alpha), ("audio", audio),
                       ("sequence_only", sequence_only)):
        if not isinstance(value, bool):
            malformed.append(f"{key} must be a boolean")
    proxy_policy = claim.get("proxy_policy")
    if proxy_policy is not None and proxy_policy not in PROXY_POLICIES:
        malformed.append("proxy_policy is not a declared policy")
    decl = ProducerDeclaration(
        producer_id=producer_id if isinstance(producer_id, str) else None,
        schema_version=schema_version if _is_int(schema_version) else None,
        ports=tuple(ports), inputs=tuple(inputs), outputs=tuple(outputs),
        defaults=copy.deepcopy(defaults),
        time_request=copy.deepcopy(time_request),
        alpha=alpha is True or any(p.alpha for p in ports + outputs),
        audio=audio is True or any(p.audio for p in ports + outputs),
        sequence_only=sequence_only is True
        or any(p.sequence_only for p in ports + outputs),
        proxy_policy=proxy_policy if isinstance(proxy_policy, str) else None,
        malformed=tuple(malformed), raw=copy.deepcopy(claim))
    return decl


def capability_requirements(decl):
    """Sorted capability requirement strings extracted from a declaration."""
    reqs = set()
    producer = decl.producer_id or "(unnamed)"
    reqs.add(f"producer:{producer}")
    if _is_int(decl.schema_version):
        reqs.add(f"schema:{decl.schema_version}")
    for port in decl.ports:
        reqs.add(port.requirement("port"))
    for name in decl.inputs:
        reqs.add(f"input:{name}")
    for output in decl.outputs:
        reqs.add(output.requirement("output"))
    if decl.alpha:
        reqs.add("alpha")
    if decl.audio:
        reqs.add("audio")
    if decl.sequence_only:
        reqs.add("sequence-only")
    if isinstance(decl.time_request, dict):
        access = decl.time_request.get("access")
        if access is not None:
            reqs.add(f"time-access:{access}")
    reqs.add(f"proxy:{decl.proxy_policy or 'undeclared'}")
    return tuple(sorted(reqs))


def unsupported_requirements(decl):
    """Requirements no renderer admits in this freeze (all of them)."""
    return tuple(req for req in capability_requirements(decl)
                 if req not in ADMITTED_REQUIREMENTS)


def claim_diagnostics(claim, path, *, access=None):
    """Capability diagnostics for one claim value at ``path``.

    This is the one shared check validation and rendering both call:
    a claim is a required capability exactly when
    :func:`is_required_claim` holds, and it is unsupported exactly
    when this function returns a diagnostic. Optional or absent
    claims return no diagnostics and stay inert. No producer is
    executed, probed, or installed here.
    """
    if not is_required_claim(claim):
        return ()
    decl = parse_declaration(claim)
    if decl.sequence_only and (decl.direct_access or access == "direct"):
        return (_diag(
            "UNSUPPORTED_SEEK", path,
            "sequential access to a sequence-only producer output",
            claim, "use bounded replay or materialise"),)
    return (_diag(
        "UNSUPPORTED_PRODUCER", path, "no required producer claim",
        claim, "strip the claim for a render claim"),)


def node_diagnostics(objects, where):
    """Diagnostics for required claims on raw nodes under ``where``.

    The renderer passes the raw objects it is about to render (track,
    use, definition, clip) and refuses on the first diagnostic; the
    codes come from the same :func:`claim_diagnostics` validation
    uses, so both recognise the same required capability identically.
    """
    diags = []
    for obj in objects or ():
        if not isinstance(obj, dict):
            continue
        extensions = obj.get("extensions")
        if not isinstance(extensions, dict):
            continue
        claim = extensions.get(PRODUCER_EXTENSION_KEY)
        diags.extend(claim_diagnostics(
            claim, f"{where}/extensions/{PRODUCER_EXTENSION_KEY}"))
    return tuple(_sorted(diags))


def _walk(data):
    """(node, path, kind, context) for every node that may carry a claim."""
    entries = []
    if not isinstance(data, dict):
        return entries
    definitions = data.get("definitions")
    if isinstance(definitions, list):
        for i, defn in enumerate(definitions):
            if not isinstance(defn, dict):
                continue
            entries.append((defn, f"definitions[{i}]", "definition",
                            {"definition": defn.get("id")}))
            body = defn.get("body")
            items = body.get("items") if isinstance(body, dict) else None
            if isinstance(items, list):
                for j, item in enumerate(items):
                    if isinstance(item, dict):
                        entries.append((
                            item, f"definitions[{i}]/body/items[{j}]",
                            "clip",
                            {"definition": defn.get("id"),
                             "status": item.get("status") or "output"}))
    film = data.get("film")
    if isinstance(film, dict):
        entries.append((film, "film", "film", {}))
        film_id = film.get("id")
        tracks = film.get("tracks")
        if isinstance(tracks, list):
            for ti, track in enumerate(tracks):
                if not isinstance(track, dict):
                    continue
                entries.append((
                    track, f"film/tracks[{ti}]", "track",
                    {"track_id": track.get("id"),
                     "family": track.get("family")}))
                items = track.get("items")
                if not isinstance(items, list):
                    continue
                for idx, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    placement = None
                    if isinstance(film_id, str) \
                            and isinstance(track.get("id"), str) \
                            and isinstance(item.get("item_id"), str):
                        placement = (
                            f"{film_id}/{track['id']}/{item['item_id']}")
                    entries.append((
                        item, f"film/tracks[{ti}]/items[{idx}]", "use",
                        {"placement": placement,
                         "track_id": track.get("id"),
                         "family": track.get("family"),
                         "definition": item.get("definition"),
                         "status": item.get("status")
                         or track.get("status") or "output"}))
    return entries


def _claim_of(node):
    extensions = node.get("extensions") if isinstance(node, dict) else None
    if isinstance(extensions, dict):
        return extensions.get(PRODUCER_EXTENSION_KEY)
    return None


@dataclass(frozen=True)
class OutputRequest:
    """A scoped output request: which placements and facets are asked for."""

    placements: object = None
    families: tuple = ()
    alpha: object = None
    audio: object = None
    access: object = None
    proxy_policy: object = None

    def __post_init__(self):
        def fail(path, expected, actual):
            raise ProducerCapabilityError(_diag(
                "INVALID_RANGE", path, expected, actual,
                "correct the operation fields"))

        placements = self.placements
        if placements is not None:
            if isinstance(placements, str) \
                    or not isinstance(placements, (list, tuple)) \
                    or not all(isinstance(p, str) for p in placements):
                fail("request/placements",
                     "placement paths or null", placements)
            object.__setattr__(self, "placements", tuple(placements))
        families = self.families
        if families is None:
            families = ()
        if not isinstance(families, (list, tuple)) \
                or any(f not in _FAMILIES for f in families):
            fail("request/families", "picture/audio families", families)
        object.__setattr__(self, "families", tuple(families))
        for field, value in (("alpha", self.alpha), ("audio", self.audio)):
            if value is not None and not isinstance(value, bool):
                fail(f"request/{field}", "boolean or null", value)
        if self.access is not None and self.access not in ACCESS_KINDS:
            fail("request/access", " ".join(ACCESS_KINDS), self.access)
        if self.proxy_policy is not None \
                and self.proxy_policy not in PROXY_POLICIES:
            fail("request/proxy_policy", " ".join(PROXY_POLICIES),
                 self.proxy_policy)

    def to_dict(self):
        out = {}
        if self.placements is not None:
            out["placements"] = list(self.placements)
        if self.families:
            out["families"] = list(self.families)
        for field in ("alpha", "audio", "access", "proxy_policy"):
            value = getattr(self, field)
            if value is not None:
                out[field] = value
        return out


def _scoped_entries(data, request):
    entries = _walk(data)
    if request is None:
        return entries
    if request.placements is not None and len(request.placements) == 0:
        return []

    def use_in_scope(ctx):
        if ctx["status"] != "output":
            return False
        if request.families and ctx["family"] not in request.families:
            return False
        if request.placements is not None \
                and ctx["placement"] not in request.placements:
            return False
        return True

    in_definitions = set()
    in_tracks = set()
    for _node, _path, kind, ctx in entries:
        if kind == "use" and use_in_scope(ctx):
            if isinstance(ctx["definition"], str):
                in_definitions.add(ctx["definition"])
            if isinstance(ctx["track_id"], str):
                in_tracks.add(ctx["track_id"])
    scoped = []
    for entry in entries:
        _node, _path, kind, ctx = entry
        if kind == "film":
            scoped.append(entry)
        elif kind == "use" and use_in_scope(ctx):
            scoped.append(entry)
        elif kind == "track" and ctx["track_id"] in in_tracks:
            scoped.append(entry)
        elif kind == "definition" \
                and ctx["definition"] in in_definitions:
            scoped.append(entry)
        elif kind == "clip" \
                and ctx["definition"] in in_definitions \
                and ctx["status"] == "output":
            scoped.append(entry)
    return scoped


def required_diagnostics(data):
    """Document-wide required-producer diagnostics (capability stage)."""
    _assert_finite(data)
    diags = []
    for node, path, _kind, _ctx in _walk(data):
        diags.extend(claim_diagnostics(
            _claim_of(node),
            f"{path}/extensions/{PRODUCER_EXTENSION_KEY}"))
    return tuple(_sorted(diags))


def scoped_diagnostics(data, request):
    """Required-producer diagnostics affecting one scoped output request."""
    if not isinstance(request, OutputRequest):
        raise ProducerCapabilityError(_diag(
            "INVALID_RANGE", "request", "an OutputRequest", None,
            "correct the operation fields"))
    _assert_finite(data)
    diags = []
    for node, path, _kind, _ctx in _scoped_entries(data, request):
        diags.extend(claim_diagnostics(
            _claim_of(node),
            f"{path}/extensions/{PRODUCER_EXTENSION_KEY}",
            access=request.access))
    return tuple(_sorted(diags))


def requirements_for(data, request=None):
    """Sorted unsupported requirements of required claims in scope."""
    _assert_finite(data)
    entries = _walk(data) if request is None \
        else _scoped_entries(data, request)
    reqs = set()
    for node, _path, _kind, _ctx in entries:
        claim = _claim_of(node)
        if is_required_claim(claim):
            reqs.update(unsupported_requirements(parse_declaration(claim)))
    return tuple(sorted(reqs))


def diagnose(data, request=None):
    """Capability diagnosis over the decoded editable view; runs nothing."""
    if request is None:
        diags = required_diagnostics(data)
    else:
        diags = scoped_diagnostics(data, request)
    return {
        "valid": not diags,
        "diagnostics": copy.deepcopy(list(diags)),
        "requirements": list(requirements_for(data, request)),
        "request": request.to_dict() if request is not None else None,
    }


def capabilities():
    """The producer capability set admitted in this freeze: none."""
    return {
        "schema_version": DECLARATION_SCHEMA_VERSION,
        "producer_extension_key": PRODUCER_EXTENSION_KEY,
        "admitted_producers": [],
        "admitted_requirements": sorted(ADMITTED_REQUIREMENTS),
        "proxy_policies": list(PROXY_POLICIES),
        "access_kinds": list(ACCESS_KINDS),
        "diagnostics": [
            "UNSUPPORTED_PRODUCER", "UNSUPPORTED_SEEK", "EXECUTION_DENIED",
        ],
    }


def invoke_producer(claim, request=None, *, executor=None, admission=None):
    """Refuse producer invocation without side effects (Section 9.2).

    This is the only invocation entry point, and it is deliberately
    separate from parsing, formatting, inspecting, validating, and
    rendering, none of which may call it. ``executor`` and
    ``admission`` are accepted so hosts and tests can prove refusal;
    both are ignored in this freeze, which admits no producer kind.
    Nothing is called, imported, probed, installed, fetched, or
    written on this path.
    """
    del executor, admission
    producer_id = None
    if isinstance(claim, dict) and isinstance(claim.get("producer"), str):
        producer_id = claim["producer"]
    path = f"extensions/{PRODUCER_EXTENSION_KEY}"
    raise ProducerExecutionDenied(_diag(
        "EXECUTION_DENIED", path,
        "explicitly admitted producer execution", producer_id,
        "admit explicitly or do not invoke"))


def load_document(path):
    """Load an editable view strictly (duplicate keys, non-finite numbers).

    Reuses the strict loader in ``open_timeline.inspect``, which also
    refuses OTIO profile documents: this module never reads
    interchange serialisations.
    """
    from open_timeline.inspect import load_raw

    return load_raw(path)


# ---------------------------------------------------------------------------
# Command line: producers PATH [--json] [scope flags], --capabilities
# ---------------------------------------------------------------------------

def _build_parser():
    parser = argparse.ArgumentParser(
        prog="open-timeline producers",
        description="Diagnose producer capability claims without "
                    "executing any producer.")
    parser.add_argument("path", nargs="?", help="editable view .json document")
    parser.add_argument("--capabilities", action="store_true",
                        help="print the admitted producer capability set")
    parser.add_argument("--placement", action="append", default=None,
                        metavar="PATH",
                        help="scope to one placement (repeatable)")
    parser.add_argument("--family", action="append", default=None,
                        choices=_FAMILIES, help="scope to a track family")
    parser.add_argument("--alpha", action=argparse.BooleanOptionalAction,
                        default=None, help="scoped output alpha request")
    parser.add_argument("--audio", action=argparse.BooleanOptionalAction,
                        default=None, help="scoped output audio request")
    parser.add_argument("--access", choices=ACCESS_KINDS, default=None,
                        help="scoped output access kind")
    parser.add_argument("--proxy-policy", choices=PROXY_POLICIES, default=None,
                        help="scoped output proxy policy")
    parser.add_argument("--json", action="store_true",
                        help="emit one JSON object")
    return parser


def _print_json(payload, stream):
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
          file=stream)


def main(argv=None):
    """Entry point for ``python -m open_timeline.producers``."""
    parser = _build_parser()
    args_list = list(sys.argv[1:] if argv is None else argv)
    try:
        args = parser.parse_args(args_list)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if args.capabilities:
        payload = capabilities()
        if args.json:
            _print_json(payload, sys.stdout)
        else:
            print("admitted producers: none")
            print(f"proxy policies: {', '.join(PROXY_POLICIES)}")
            print(f"access kinds: {', '.join(ACCESS_KINDS)}")
        return 0
    if not args.path:
        print("error: a document path is required", file=sys.stderr)
        return 2
    from open_timeline.inspect import InspectionError

    try:
        data = load_document(args.path)
    except InspectionError as exc:
        _print_json(exc.diagnostic, sys.stderr)
        return 1
    except OSError as exc:
        print(f"INVALID_SCHEMA: {exc.strerror or exc}", file=sys.stderr)
        return 1
    scoped = any((
        args.placement, args.family, args.alpha is not None,
        args.audio is not None, args.access is not None,
        args.proxy_policy is not None))
    request = OutputRequest(
        placements=tuple(args.placement) if args.placement else None,
        families=tuple(args.family or ()),
        alpha=args.alpha, audio=args.audio, access=args.access,
        proxy_policy=args.proxy_policy) if scoped else None
    try:
        result = diagnose(data, request)
    except ProducerCapabilityError as exc:
        _print_json(exc.diagnostic, sys.stderr)
        return 1
    if args.json:
        _print_json(result, sys.stdout)
    elif result["valid"]:
        print("valid")
    else:
        for diag in result["diagnostics"]:
            print(f"{diag['path']}: {diag['code']}: {diag['remedy']}")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())

