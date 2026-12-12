"""Read, validate, and format the compact JSON text view (Section 4).

Run as ``python -m open_timeline.text validate PATH --json`` or
``python -m open_timeline.text format PATH [--check]``. Formatting
writes the canonical text to stdout and never overwrites the input.

The parser is strict JSON with source positions: duplicate object
keys, non-finite numbers, invalid UTF-8, and malformed syntax are
``INVALID_SCHEMA`` diagnostics carrying the JSON path plus ``line``
and ``column``. Schema and identity faults come from
``open_timeline.identity``; track sums use exact conversions from
``open_timeline.clock``. Validation follows the Section 7 precedence
(structure, identity, references, time) and reports capability faults
(Section 9: an effect kind other than ``gain``) separately; those
block full validation but not formatting, because formatting
preserves the declaration verbatim. Extension values are opaque
(Section 10.2): the reader never interprets them, and formatting
preserves notes and extension data exactly rather than dropping it.
Rational ``num``/``den`` strings are preserved as authored; equality
always goes through ``fractions.Fraction``. Non-integer JSON numbers
are read as exact ``decimal.Decimal`` values carrying their authored
token, so formatting emits that token verbatim instead of a binary64
approximation. A caller-supplied binary64 float whose exact value
differs from its shortest decimal spelling cannot survive that
round trip, so formatting refuses it with ``PRESERVATION_REQUIRED``
rather than silently changing its meaning. An extension claim
``vendor.producer`` whose object carries boolean ``required: true``
is a required producer claim (Sections 9-10): full validation
declines it at the capability stage with ``UNSUPPORTED_PRODUCER``
while formatting preserves the declaration. Optional opaque data,
including ``required: false``, stays inert.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from open_timeline import identity
from open_timeline.clock import Clock as _PreciseClock

__all__ = [
    "TextParseError",
    "TextValidationError",
    "ValidationResult",
    "parse_text",
    "read_document",
    "validate_text",
    "validate_document",
    "format_text",
    "format_document",
    "main",
]

_EXT_KEY_RE = re.compile(r"^[a-z][a-z0-9-]*\.[^.\s].*$")
_NUMBER_RE = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")
_MAX_DEPTH = 200
_ADMITTED_EFFECTS = ("gain",)
_WHITESPACE = " \t\n\r"
_PRODUCER_KEY = "vendor.producer"


class _ExactNumber(Decimal):
    """A ``Decimal`` JSON number carrying its authored token verbatim."""

    raw = None


def _diag(stage, code, path, expected, actual, remedy, **extra):
    out = {"stage": stage, "code": code, "path": path}
    if "paths" in extra:
        out["paths"] = extra.pop("paths")
    if "kind" in extra:
        out["kind"] = extra.pop("kind")
    out["expected"] = copy.deepcopy(expected)
    out["actual"] = copy.deepcopy(actual)
    out["remedy"] = remedy
    out.update(extra)
    return out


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


class TextParseError(ValueError):
    """JSON text that cannot be read; ``diagnostic`` is Section 11 shaped."""

    code = "INVALID_SCHEMA"

    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__(
            f"{diagnostic['path']}: {diagnostic['code']} "
            f"at line {diagnostic.get('line')}, column {diagnostic.get('column')}")


class TextValidationError(ValueError):
    """A document with blocking diagnostics; nothing was rewritten."""

    code = "INVALID_SCHEMA"

    def __init__(self, result):
        self.result = result
        self.diagnostics = list(result.diagnostics)
        self.capability_diagnostics = list(result.capability_diagnostics)
        super().__init__("; ".join(
            f"{d['path']}: {d['code']}" for d in self.diagnostics))


# ---------------------------------------------------------------------------
# Strict JSON parser with source positions
# ---------------------------------------------------------------------------

def _line_col(text, pos):
    line = text.count("\n", 0, pos) + 1
    column = pos - text.rfind("\n", 0, pos)
    return line, column


class _Parser:
    def __init__(self, text):
        self.text = text
        self.end = len(text)
        self.pos = 0

    def _fail(self, path, expected, actual, remedy, pos=None):
        line, column = _line_col(self.text, self.pos if pos is None else pos)
        raise TextParseError(_diag(
            "structure", "INVALID_SCHEMA", path, expected, actual, remedy,
            line=line, column=column))

    def _skip(self):
        while self.pos < self.end and self.text[self.pos] in _WHITESPACE:
            self.pos += 1

    def parse(self):
        value = self._value("", 0)
        self._skip()
        if self.pos < self.end:
            self._fail("", "end of input", self.text[self.pos:self.pos + 1],
                       "remove the trailing data after the JSON value")
        return value

    def _value(self, path, depth):
        if depth > _MAX_DEPTH:
            self._fail(path, "JSON nesting within the supported depth",
                       "deeper nesting", "reduce the JSON nesting depth")
        self._skip()
        if self.pos >= self.end:
            self._fail(path, "a JSON value", "end of input",
                       "supply a JSON value")
        ch = self.text[self.pos]
        if ch == "{":
            return self._object(path, depth)
        if ch == "[":
            return self._array(path, depth)
        if ch == '"':
            return self._string(path)
        if ch == "t":
            return self._literal(path, "true", True)
        if ch == "f":
            return self._literal(path, "false", False)
        if ch == "n":
            return self._literal(path, "null", None)
        if ch == "N" and self.text.startswith("NaN", self.pos):
            self._fail(path, "a finite JSON number", "NaN",
                       "encode the number as a finite JSON number")
        if ch == "I" and self.text.startswith("Infinity", self.pos):
            self._fail(path, "a finite JSON number", "Infinity",
                       "encode the number as a finite JSON number")
        if ch == "-" or ch.isdigit():
            return self._number(path)
        self._fail(path, "a JSON value", ch, "supply a JSON value")

    def _literal(self, path, word, value):
        if not self.text.startswith(word, self.pos):
            self._fail(path, word, self.text[self.pos:self.pos + len(word)],
                       f"supply the literal {word}")
        self.pos += len(word)
        return value

    def _number(self, path):
        start = self.pos
        if self.text.startswith("-Infinity", start):
            self._fail(path, "a finite JSON number", "-Infinity",
                       "encode the number as a finite JSON number", pos=start)
        while self.pos < self.end and self.text[self.pos] in "-0123456789.eE+":
            self.pos += 1
        token = self.text[start:self.pos]
        if not _NUMBER_RE.fullmatch(token):
            self._fail(path, "a JSON number", token,
                       "encode the number in JSON number syntax", pos=start)
        if "." in token or "e" in token or "E" in token:
            try:
                value = _ExactNumber(token)
            except (InvalidOperation, ValueError, OverflowError):
                self._fail(path, "a finite JSON number", token,
                           "encode the number as a finite JSON number",
                           pos=start)
            try:
                as_float = float(value)
            except OverflowError:
                as_float = math.inf
            if not math.isfinite(as_float):
                self._fail(path, "a finite JSON number", token,
                           "encode the number as a finite JSON number",
                           pos=start)
            value.raw = token
            return value
        try:
            return int(token)
        except ValueError:
            self._fail(path, "a JSON number", token,
                       "encode the number in JSON number syntax", pos=start)

    def _string(self, path):
        self.pos += 1  # opening quote
        out = []
        while True:
            if self.pos >= self.end:
                self._fail(path, "a closing quote", "end of input",
                           "close the string")
            ch = self.text[self.pos]
            if ch == '"':
                self.pos += 1
                return "".join(out)
            if ch == "\\":
                out.append(self._escape(path))
                continue
            if ord(ch) < 0x20:
                self._fail(path, "a string character", ch,
                           "escape control characters in strings")
            out.append(ch)
            self.pos += 1

    def _escape(self, path):
        start = self.pos
        self.pos += 1
        if self.pos >= self.end:
            self._fail(path, "an escape sequence", "end of input",
                       "complete the escape sequence", pos=start)
        ch = self.text[self.pos]
        self.pos += 1
        simple = {'"': '"', "\\": "\\", "/": "/", "b": "\b",
                  "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
        if ch in simple:
            return simple[ch]
        if ch != "u":
            self._fail(path, "a valid escape sequence", "\\" + ch,
                       "use a JSON string escape", pos=start)
        code = self._hex4(path, start)
        if 0xD800 <= code <= 0xDBFF:
            pair = self.text[self.pos:self.pos + 2]
            if pair != "\\u":
                self._fail(path, "a surrogate pair escape", "lone surrogate",
                           "pair the high surrogate with a low surrogate",
                           pos=start)
            self.pos += 2
            low = self._hex4(path, start)
            if not 0xDC00 <= low <= 0xDFFF:
                self._fail(path, "a low surrogate escape", "lone surrogate",
                           "pair the high surrogate with a low surrogate",
                           pos=start)
            return chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00))
        if 0xDC00 <= code <= 0xDFFF:
            self._fail(path, "a surrogate pair escape", "lone surrogate",
                       "pair the low surrogate with its high surrogate",
                       pos=start)
        return chr(code)

    def _hex4(self, path, start):
        digits = self.text[self.pos:self.pos + 4]
        if len(digits) < 4 or any(c not in "0123456789abcdefABCDEF"
                                  for c in digits):
            self._fail(path, "four hexadecimal digits", digits,
                       "complete the \\u escape with four hex digits",
                       pos=start)
        self.pos += 4
        return int(digits, 16)

    def _array(self, path, depth):
        self.pos += 1
        items = []
        self._skip()
        if self.pos < self.end and self.text[self.pos] == "]":
            self.pos += 1
            return items
        while True:
            items.append(self._value(f"{path}[{len(items)}]", depth + 1))
            self._skip()
            if self.pos >= self.end:
                self._fail(path, '"," or "]"', "end of input",
                           "close the array")
            ch = self.text[self.pos]
            if ch == ",":
                self.pos += 1
                continue
            if ch == "]":
                self.pos += 1
                return items
            self._fail(path, '"," or "]"', ch, "separate array items with commas")

    def _object(self, path, depth):
        self.pos += 1
        obj = {}
        self._skip()
        if self.pos < self.end and self.text[self.pos] == "}":
            self.pos += 1
            return obj
        while True:
            self._skip()
            if self.pos >= self.end or self.text[self.pos] != '"':
                actual = ("end of input" if self.pos >= self.end
                          else self.text[self.pos])
                self._fail(path, "an object key string", actual,
                           "supply a quoted object key")
            key_start = self.pos
            key = self._string(path)
            member_path = f"{path}/{key}" if path else key
            if key in obj:
                self._fail(member_path, "unique object key", key,
                           "remove or rename the duplicate object key; "
                           "duplicate keys are never resolved by order",
                           pos=key_start)
            self._skip()
            if self.pos >= self.end or self.text[self.pos] != ":":
                actual = ("end of input" if self.pos >= self.end
                          else self.text[self.pos])
                self._fail(member_path, '":" after the object key', actual,
                           "separate the key from its value with ':'")
            self.pos += 1
            obj[key] = self._value(member_path, depth + 1)
            self._skip()
            if self.pos >= self.end:
                self._fail(path, '"," or "}"', "end of input",
                           "close the object")
            ch = self.text[self.pos]
            if ch == ",":
                self.pos += 1
                continue
            if ch == "}":
                self.pos += 1
                return obj
            self._fail(path, '"," or "}"', ch,
                       "separate object entries with commas")


def parse_text(text):
    """Parse JSON text strictly; duplicate keys and non-finite numbers fail."""
    if isinstance(text, (bytes, bytearray)):
        text = _decode(bytes(text))
    return _Parser(text).parse()


def _decode(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        prefix = raw[:exc.start].decode("utf-8")
        line, column = _line_col(prefix, len(prefix))
        raise TextParseError(_diag(
            "structure", "INVALID_SCHEMA", "", "UTF-8 JSON text",
            "invalid UTF-8", "encode the document as UTF-8",
            line=line, column=column)) from exc


def _read_source(path):
    return _decode(Path(path).read_bytes())


def read_document(path):
    """Read and syntactically parse the text view at ``path`` (no validation)."""
    return parse_text(_read_source(path))


# ---------------------------------------------------------------------------
# Validation: structure, identity, references, time, capability (Section 7)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ValidationResult:
    data: object = None
    document: object = None
    diagnostics: tuple = ()
    capability_diagnostics: tuple = ()

    @property
    def valid(self):
        return not self.diagnostics and not self.capability_diagnostics

    def to_dict(self):
        return {
            "valid": self.valid,
            "diagnostics": copy.deepcopy(list(self.diagnostics)),
            "capability_diagnostics": copy.deepcopy(
                list(self.capability_diagnostics)),
        }


def _value_at(data, path):
    """Value at an identity-style JSON path, or ``None`` when unreachable."""
    if path == "document":
        return data
    if path.startswith("document/"):
        path = path[len("document/"):]
    node = data
    for token in re.findall(r"[^/\[\]]+|\[[0-9]+\]", path):
        try:
            if token.startswith("["):
                node = node[int(token[1:-1])]
            else:
                node = node[token]
        except (KeyError, IndexError, TypeError):
            return None
    return node


def _json_like_diagnostics(data):
    diags = []

    def walk(value, path):
        if value is None or isinstance(value, (str, bool, int)):
            return
        if isinstance(value, float):
            if not math.isfinite(value):
                diags.append(_diag(
                    "structure", "INVALID_SCHEMA", path,
                    "a finite JSON number", str(value),
                    "encode the number as a finite JSON number"))
            return
        if isinstance(value, Decimal):
            if not value.is_finite():
                diags.append(_diag(
                    "structure", "INVALID_SCHEMA", path,
                    "a finite JSON number", str(value),
                    "encode the number as a finite JSON number"))
            return
        if isinstance(value, list):
            for i, item in enumerate(value):
                walk(item, f"{path}[{i}]")
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    diags.append(_diag(
                        "structure", "INVALID_SCHEMA", path,
                        "a string object key", repr(key),
                        "encode object keys as strings"))
                    continue
                walk(item, f"{path}/{key}" if path else key)
            return
        diags.append(_diag("structure", "INVALID_SCHEMA", path,
                           "a JSON value", type(value).__name__,
                           "encode the document as plain JSON values"))

    walk(data, "")
    return _sorted(diags)


def _extension_diagnostics(data):
    """Section 10.2 envelope rules identity does not check (on raw data)."""
    diags = []

    def check_node(node, path):
        if not isinstance(node, dict) or "extensions" not in node:
            return
        ext = node["extensions"]
        if not isinstance(ext, dict):
            diags.append(_diag("structure", "INVALID_SCHEMA",
                               f"{path}/extensions", "object", ext,
                               "use the Section 10.2 envelope"))
            return
        for key in sorted(ext):
            if not _EXT_KEY_RE.match(key):
                diags.append(_diag(
                    "structure", "INVALID_SCHEMA", f"{path}/extensions/{key}",
                    "namespaced extension key (<prefix>.<name>)", key,
                    "move profile fields out of extensions and namespace the key"))

    def check_items(items, path):
        for i, item in enumerate(items or []):
            ipath = f"{path}[{i}]"
            check_node(item, ipath)
            for j, fx in enumerate(item.get("effects") or []):
                if not isinstance(fx.get("kind"), str):
                    diags.append(_diag(
                        "structure", "INVALID_SCHEMA",
                        f"{ipath}/effects[{j}]/kind", "string", fx.get("kind"),
                        "supply an effect kind string"))

    for i, defn in enumerate(data.get("definitions") or []):
        check_node(defn, f"definitions[{i}]")
        check_items((defn.get("body") or {}).get("items"),
                    f"definitions[{i}]/body/items")
    check_node(data.get("film"), "film")
    for i, track in enumerate((data.get("film") or {}).get("tracks") or []):
        check_node(track, f"film/tracks[{i}]")
        check_items(track.get("items"), f"film/tracks[{i}]/items")
    return _sorted(diags)


def _required_producer_diagnostics(data):
    """Section 9-10 capability faults for explicit required producer claims.

    Only the exact ``vendor.producer`` extension key whose value is an
    object carrying boolean ``required: true`` counts. Optional opaque
    data (``required`` absent, false, or non-boolean, any other key, or
    a nested ``required`` inside another value) stays inert, and no
    producer is ever executed or probed here.
    """
    diags = []
    if not isinstance(data, dict):
        return diags

    def check_node(node, path):
        if not isinstance(node, dict):
            return
        ext = node.get("extensions")
        if not isinstance(ext, dict):
            return
        claim = ext.get(_PRODUCER_KEY)
        if isinstance(claim, dict) and claim.get("required") is True:
            diags.append(_diag(
                "capability", "UNSUPPORTED_PRODUCER",
                f"{path}/extensions/{_PRODUCER_KEY}",
                "no required producer claim", copy.deepcopy(claim),
                "strip the claim for a render claim"))

    def check_items(items, path):
        if not isinstance(items, list):
            return
        for i, item in enumerate(items):
            check_node(item, f"{path}[{i}]")

    definitions = data.get("definitions")
    if isinstance(definitions, list):
        for i, defn in enumerate(definitions):
            check_node(defn, f"definitions[{i}]")
            if isinstance(defn, dict):
                body = defn.get("body")
                if isinstance(body, dict):
                    check_items(body.get("items"),
                                f"definitions[{i}]/body/items")
    film = data.get("film")
    check_node(film, "film")
    if isinstance(film, dict):
        tracks = film.get("tracks")
        if isinstance(tracks, list):
            for i, track in enumerate(tracks):
                check_node(track, f"film/tracks[{i}]")
                if isinstance(track, dict):
                    check_items(track.get("items"), f"film/tracks[{i}]/items")
    return _sorted(diags)


def _fraction(wire):
    return Fraction(int(wire["num"]), int(wire["den"]))


def _time_diagnostics(data):
    diags = []

    def check_item(item, path):
        if "speed" in item and _fraction(item["speed"]) <= 0:
            diags.append(_diag("time", "INVALID_TIME", f"{path}/speed",
                               "positive speed", item["speed"],
                               "supply a positive speed"))
        if "duration" in item and _fraction(item["duration"]) < 0:
            diags.append(_diag("time", "INVALID_TIME", f"{path}/duration",
                               "nonnegative duration", item["duration"],
                               "correct the named time field"))
        if "in" in item and _fraction(item["in"]) < 0:
            diags.append(_diag("time", "INVALID_TIME", f"{path}/in",
                               "nonnegative in-point", item["in"],
                               "correct the named time field"))

    fps_wire = data["clock"]["fps"]
    fps = _fraction(fps_wire)
    clock = None
    if fps <= 0:
        diags.append(_diag("time", "INVALID_TIME", "clock/fps",
                           "positive fps", fps_wire,
                           "supply a positive rate"))
    else:
        clock = _PreciseClock(fps, data["clock"]["sample_rate"])
    film_duration = data["film"]["duration"]
    if _fraction(film_duration) < 0:
        diags.append(_diag("time", "INVALID_TIME", "film/duration",
                           "nonnegative duration", film_duration,
                           "supply a nonnegative film duration"))
    for i, defn in enumerate(data.get("definitions") or []):
        for j, member in enumerate(defn.get("members") or []):
            for extent in ("frames", "samples"):
                if extent in member and _fraction(member[extent]) <= 0:
                    diags.append(_diag(
                        "time", "INVALID_TIME",
                        f"definitions[{i}]/members[{j}]/{extent}",
                        "positive extent", member[extent],
                        "supply a positive extent"))
        for j, item in enumerate((defn.get("body") or {}).get("items") or []):
            check_item(item, f"definitions[{i}]/body/items[{j}]")
    for ti, track in enumerate((data.get("film") or {}).get("tracks") or []):
        items = track.get("items") or []
        for idx, item in enumerate(items):
            check_item(item, f"film/tracks[{ti}]/items[{idx}]")
        if clock is None:
            continue
        try:
            total = sum((clock.native(item["duration"], track["family"])
                         for item in items), Fraction(0))
            declared = clock.native(film_duration, track["family"])
        except ValueError:
            continue  # the named sign fault above already reports this track
        if total > declared:
            diags.append(_diag(
                "time", "INVALID_TIME", f"film/tracks[{ti}]/duration",
                "items sum within declared duration",
                {"track": track.get("id"), "items": str(total),
                 "declared": str(declared)},
                "trim items or raise the declared film duration"))
    return _sorted(diags)


def _capability_diagnostics(document):
    diags = []

    def scan(items, path):
        for i, item in enumerate(items):
            effects = getattr(item, "effects", identity.ABSENT)
            if isinstance(effects, identity.Absent):
                continue
            for j, fx in enumerate(effects):
                if fx.kind not in _ADMITTED_EFFECTS:
                    diags.append(_diag(
                        "capability", "UNSUPPORTED_EFFECT",
                        f"{path}[{i}]/effects[{j}]",
                        list(_ADMITTED_EFFECTS), fx.kind,
                        "remove the effect or claim no render for this placement"))

    for i, defn in enumerate(document.definitions):
        scan(defn.body.items, f"definitions[{i}]/body/items")
    for ti, track in enumerate(document.film.tracks):
        scan(track.items, f"film/tracks[{ti}]/items")
    return _sorted(diags)


def validate_document(data):
    """Validate parsed JSON data through Sections 7 stages 1-6.

    Returns a ``ValidationResult``; ``diagnostics`` holds the first
    failing blocking stage (structure, identity, references, or time)
    and ``capability_diagnostics`` is reported separately. Resolution
    of placements to members is a separate question answered by
    ``open_timeline.identity``.
    """
    like = _json_like_diagnostics(data)
    if like:
        return ValidationResult(data=data, diagnostics=tuple(like))
    try:
        document = identity.parse_document(data)
    except identity.InvalidSchemaError as exc:
        message = str(exc)
        prefix = f"{exc.path}: "
        if message.startswith(prefix):
            message = message[len(prefix):]
        diag = _diag("structure", "INVALID_SCHEMA", exc.path, message,
                     _value_at(data, exc.path), "fix the named field")
        return ValidationResult(data=data, diagnostics=(diag,))
    except ValueError as exc:  # e.g. an integer-string past the digit limit
        diag = _diag("structure", "INVALID_SCHEMA", "",
                     "a document within supported integer-string limits",
                     str(exc), "fix the named field")
        return ValidationResult(data=data, diagnostics=(diag,))
    envelope = _extension_diagnostics(data)
    if envelope:
        return ValidationResult(data=data, document=document,
                                diagnostics=tuple(envelope))
    blocking = [d.to_dict() for d in identity.identity_diagnostics(document)]
    if blocking:
        return ValidationResult(data=data, document=document,
                                diagnostics=tuple(blocking))
    times = _time_diagnostics(data)
    if times:
        return ValidationResult(data=data, document=document,
                                diagnostics=tuple(times))
    capability = _sorted(
        [*_capability_diagnostics(document),
         *_required_producer_diagnostics(data)])
    return ValidationResult(data=data, document=document,
                            capability_diagnostics=tuple(capability))


def validate_text(text):
    """Parse and validate JSON text; syntax faults are one diagnostic."""
    try:
        data = parse_text(text)
    except TextParseError as exc:
        return ValidationResult(diagnostics=(exc.diagnostic,))
    return validate_document(data)


# ---------------------------------------------------------------------------
# Canonical formatting (Section 4 catalogue order, two-space indent)
# ---------------------------------------------------------------------------

def _opaque(value):
    """Canonical opaque JSON: object keys sorted, array order preserved."""
    if isinstance(value, dict):
        return {key: _opaque(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_opaque(item) for item in value]
    if isinstance(value, Decimal):
        return value
    return copy.deepcopy(value)


def _ordered(obj, order, transforms=None):
    transforms = transforms or {}
    out = {}
    for key in order:
        if key in obj:
            transform = transforms.get(key)
            out[key] = transform(obj[key]) if transform else copy.deepcopy(obj[key])
    for key in sorted(set(obj) - set(order)):
        out[key] = _opaque(obj[key])
    return out


def _rational(obj):
    return _ordered(obj, ("num", "den", "unit"))


def _extensions(obj):
    return {key: _opaque(obj[key]) for key in sorted(obj)}


def _effect(obj):
    return _ordered(obj, ("id", "kind", "family", "value", "enabled"),
                    {"value": _rational})


def _effects(items):
    return [_effect(item) for item in items]


def _member_selection(obj):
    return _ordered(obj, ("family", "member"))


def _pin(obj):
    return _ordered(obj, ("family", "definition", "revision", "member", "digest"))


def _item(obj):
    kind = obj.get("kind")
    ext = {"extensions": _extensions}
    if kind == "gap":
        return _ordered(obj, ("item_id", "kind", "duration", "status", "extensions"),
                        {**ext, "duration": _rational})
    if kind == "clip":
        return _ordered(
            obj,
            ("item_id", "kind", "member", "in", "duration", "speed",
             "effects", "status", "extensions"),
            {**ext, "in": _rational, "duration": _rational,
             "speed": _rational, "effects": _effects})
    return _ordered(
        obj,
        ("item_id", "kind", "name", "definition", "in", "duration", "speed",
         "pins", "selections", "note", "effects", "status", "extensions"),
        {**ext, "in": _rational, "duration": _rational, "speed": _rational,
         "pins": lambda pins: [_pin(pin) for pin in pins],
         "selections": lambda sels: [_member_selection(s) for s in sels],
         "effects": _effects})


def _member(obj):
    return _ordered(
        obj, ("id", "locator", "digest", "frames", "samples", "sample_rate"),
        {"frames": _rational, "samples": _rational})


def _definition(obj):
    return _ordered(
        obj,
        ("id", "revision", "members", "body", "selections", "extensions"),
        {"members": lambda ms: [_member(m) for m in ms],
         "body": lambda body: _ordered(
             body, ("items",),
             {"items": lambda items: [_item(item) for item in items]}),
         "selections": lambda sels: [_member_selection(s) for s in sels],
         "extensions": _extensions})


def _default(obj):
    return _ordered(obj, ("definition", "family", "revision", "member"))


def _document_selection(obj):
    return _ordered(obj, ("family", "definition", "revision", "member"))


def _track(obj):
    return _ordered(
        obj, ("id", "family", "items", "status", "extensions"),
        {"items": lambda items: [_item(item) for item in items],
         "extensions": _extensions})


def _canonical_data(data):
    return _ordered(
        data,
        ("schema_version", "profile_id", "otio_version", "document_id",
         "title", "clock", "definitions", "defaults", "film"),
        {"clock": lambda clock: _ordered(
            clock, ("fps", "sample_rate"), {"fps": _rational}),
         "definitions": lambda defs: [_definition(d) for d in defs],
         "defaults": lambda defs: [_default(d) for d in defs],
         "film": lambda film: _ordered(
             film, ("id", "duration", "selections", "extensions", "tracks"),
             {"duration": _rational,
              "selections": lambda sels: [_document_selection(s) for s in sels],
              "extensions": _extensions,
              "tracks": lambda tracks: [_track(t) for t in tracks]})})


def _preservation_diagnostics(data):
    """Numbers whose exact value a canonical rewrite would change.

    Exact ``Decimal`` values (including every non-integer token read
    by ``parse_text``) are emitted verbatim, so they never appear
    here within the finite range. A binary64 ``float`` whose exact
    binary value differs from its shortest decimal spelling (for
    example a caller-supplied ``0.1234567890123456789`` literal, or
    any non-dyadic decimal such as ``0.1``) would re-read as a
    different exact decimal, so the rewrite is refused instead.
    Overflow ``Decimal`` values outside the finite supported range
    are refused the same way. Inspection and validation still work;
    only the rewrite is declined.
    """
    diags = []

    def walk(value, path):
        if value is None or isinstance(value, (str, bool, int)):
            return
        if isinstance(value, Decimal):
            if not value.is_finite():
                return
            try:
                finite = math.isfinite(float(value))
            except OverflowError:
                finite = False
            if not finite:
                diags.append(_diag(
                    "operation", "PRESERVATION_REQUIRED", path,
                    "a finite JSON number within the supported range",
                    str(value), "keep the data or refuse the edit"))
            return
        if isinstance(value, float):
            if math.isfinite(value) and \
                    Fraction(value) != Fraction(Decimal(repr(value))):
                diags.append(_diag(
                    "operation", "PRESERVATION_REQUIRED", path,
                    "a number whose exact value survives the canonical "
                    "rewrite", value, "keep the data or refuse the edit"))
            return
        if isinstance(value, list):
            for i, item in enumerate(value):
                walk(item, f"{path}[{i}]")
            return
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}/{key}" if path else str(key))

    walk(data, "")
    return _sorted(diags)


def _dump_canonical(value, level=0):
    """``json.dumps(..., indent=2)`` shape, with exact-number tokens.

    ``Decimal`` values emit their authored token (or their exact
    decimal spelling), never a binary64 approximation. Everything
    else follows the standard two-space rendering byte for byte.
    """
    indent = "  " * level
    inner = "  " * (level + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        parts = [
            f"{inner}{json.dumps(key, ensure_ascii=False)}: "
            f"{_dump_canonical(item, level + 1)}"
            for key, item in value.items()
        ]
        return "{\n" + ",\n".join(parts) + f"\n{indent}" + "}"
    if isinstance(value, list):
        if not value:
            return "[]"
        parts = [f"{inner}{_dump_canonical(item, level + 1)}"
                 for item in value]
        return "[\n" + ",\n".join(parts) + f"\n{indent}" + "]"
    if isinstance(value, Decimal):
        raw = getattr(value, "raw", None)
        if isinstance(raw, str) and raw:
            return raw
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if value is True or value is False or value is None:
        return json.dumps(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return json.dumps(value)
    raise TypeError(f"not a JSON value: {type(value).__name__}")


def _canonical_text(data):
    return _dump_canonical(_canonical_data(data)) + "\n"


def format_document(data):
    """Canonical text for a document with no blocking diagnostics.

    Capability faults (unsupported effects, required producer claims)
    do not block formatting: the declaration is preserved verbatim.
    Raises ``TextValidationError`` when a blocking stage fails, rather
    than discarding unknown data to make the document pass, and with
    ``PRESERVATION_REQUIRED`` when a rewrite would change the exact
    meaning of a number it cannot carry (see
    ``_preservation_diagnostics``).
    """
    result = validate_document(data)
    if result.diagnostics:
        raise TextValidationError(result)
    preservation = _preservation_diagnostics(data)
    if preservation:
        raise TextValidationError(ValidationResult(
            data=data, document=result.document,
            capability_diagnostics=result.capability_diagnostics,
            diagnostics=tuple(preservation)))
    return _canonical_text(data)


def format_text(text):
    """Canonical text for JSON text; a second pass changes nothing."""
    data = parse_text(text)
    return format_document(data)


# ---------------------------------------------------------------------------
# Command line: validate PATH --json, format PATH [--check] (Section 14)
# ---------------------------------------------------------------------------

def _print_diagnostics(diags, stream):
    print(json.dumps(list(diags), ensure_ascii=False, indent=2, default=str),
          file=stream)


def _validate_command(path, as_json):
    try:
        text = _read_source(path)
    except OSError as exc:
        print(f"error: cannot read document: {exc.strerror or exc}",
              file=sys.stderr)
        return 2
    except TextParseError as exc:
        result = ValidationResult(diagnostics=(exc.diagnostic,))
        if as_json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
        else:
            diag = exc.diagnostic
            print(f"{diag['path']}: {diag['code']}: {diag['remedy']}")
        return 1
    result = validate_text(text)
    if as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
    elif result.valid:
        print("valid")
    else:
        for diag in (*result.diagnostics, *result.capability_diagnostics):
            print(f"{diag['path']}: {diag['code']}: {diag['remedy']}")
    return 0 if result.valid else 1


def _format_command(path, check):
    try:
        text = _read_source(path)
    except OSError as exc:
        print(f"error: cannot read document: {exc.strerror or exc}",
              file=sys.stderr)
        return 2
    except TextParseError as exc:
        _print_diagnostics([exc.diagnostic], sys.stderr)
        return 1
    try:
        formatted = format_text(text)
    except TextParseError as exc:
        _print_diagnostics([exc.diagnostic], sys.stderr)
        return 1
    except TextValidationError as exc:
        _print_diagnostics(exc.diagnostics, sys.stderr)
        return 1
    if check:
        if text != formatted:
            print("noncanonical: input differs from the canonical format",
                  file=sys.stderr)
            return 1
        return 0
    sys.stdout.write(formatted)
    return 0


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="open-timeline", description="Open Timeline text view tools")
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate", help="validate a text view document")
    validate.add_argument("path")
    validate.add_argument("--json", action="store_true",
                          help="emit diagnostics as JSON")
    fmt = sub.add_parser("format", help="print a document in canonical format")
    fmt.add_argument("path")
    fmt.add_argument("--check", action="store_true",
                     help="exit nonzero when the input is not canonical")
    return parser


def main(argv=None):
    """Entry point for ``python -m open_timeline.text``; returns an exit code."""
    args = list(sys.argv[1:] if argv is None else argv)
    # Accept both the argv[1:] convention and a full sys.argv-style list.
    if len(args) >= 2 and args[0] not in ("validate", "format") \
            and args[1] in ("validate", "format"):
        args = args[1:]
    try:
        parsed = _build_parser().parse_args(args)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if parsed.command == "validate":
        return _validate_command(parsed.path, parsed.json)
    return _format_command(parsed.path, parsed.check)


if __name__ == "__main__":
    sys.exit(main())
