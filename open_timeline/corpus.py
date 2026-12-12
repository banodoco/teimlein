"""Offline reference corpus runner (contract Section 14.1).

Run from the checkout root as ``python -m open_timeline.corpus
corpus/cafe/manifest.json``. The runner is read-only: it verifies the
SHA-256 of synthesized media, applies any batch operations, computes the
normalized view, resolution, frame probes, and PCM hashes from Sections
6-8 and 12, and compares them exactly (types, presence, array order;
object key order ignored) with each case's expected JSON. It prints one
JSON object and exits zero only for a nonempty run where every case
passes. Standard library only; no network, no writes.
"""
import copy
import hashlib
import json
import re
import struct
import sys
from fractions import Fraction
from pathlib import Path

PROFILE_ID = "provisional.open-timeline/otio-profile@0"
OTIO_PIN = "0.18.1"
INT_STRING = re.compile(r"^-?(0|[1-9][0-9]*)$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
EXT_KEY_RE = re.compile(r"^[a-z][a-z0-9-]*\.[^.\s].*$")
DOC_ID_RE = re.compile(r"^doc/[a-z0-9]+(-[a-z0-9]+)*$")
FILM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
DEF_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
MEMBER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
LOCAL_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
MANAGED_RE = re.compile(r"^managed:[A-Za-z0-9][A-Za-z0-9._-]*$")
PATH_TOKEN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)((?:\[\d+\])*)$")


def rat(obj):
    return Fraction(int(obj["num"]), int(obj["den"]))


def diag(stage, code, path, expected, actual, remedy, **extra):
    out = {"stage": stage, "code": code, "path": path,
           "expected": expected, "actual": actual, "remedy": remedy}
    out.update(extra)
    return out


def sorted_diags(diags):
    return sorted(diags, key=lambda d: (d["path"], d["code"],
                                        json.dumps(d["actual"], sort_keys=True,
                                                   ensure_ascii=False)))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Structure stage (Section 7 stage 1, Section 4 catalogue)
# ---------------------------------------------------------------------------

def _check_rational(obj, path, units, diags):
    if not isinstance(obj, dict) or set(obj) != {"num", "den", "unit"}:
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "rational {num, den, unit}", obj,
                          "use the Section 3.1 rational wire shape"))
        return
    for key in ("num", "den"):
        if not isinstance(obj[key], str) or not INT_STRING.match(obj[key]) \
                or obj[key] == "-0":
            diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/{key}",
                              "integer-string", obj[key],
                              "encode numerator and denominator as integer strings"))
    if isinstance(obj.get("den"), str) and INT_STRING.match(obj["den"]) \
            and int(obj["den"]) <= 0:
        diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/den",
                          "positive denominator", obj["den"],
                          "use a positive denominator"))
    if obj.get("unit") not in units:
        diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/unit",
                          sorted(units), obj.get("unit"),
                          "use a unit from the field catalogue"))


def _check_fields(obj, path, required, optional, diags):
    if not isinstance(obj, dict):
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "object", obj, "use an object"))
        return False
    allowed = set(required) | set(optional)
    for key in sorted(set(obj) - allowed):
        diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/{key}",
                          "catalogued fields only", key,
                          "move unknown data into the extensions envelope"))
    for key in required:
        if key not in obj:
            diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/{key}",
                              "required field present", "absent",
                              "supply the required field"))
    return True


def _check_extensions(obj, path, diags, protected=()):
    if "extensions" not in obj:
        return
    ext = obj["extensions"]
    if not isinstance(ext, dict):
        diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/extensions",
                          "object", ext, "use the Section 10.2 envelope"))
        return
    for key in sorted(ext):
        if not EXT_KEY_RE.match(key) or key in protected:
            diags.append(diag("structure", "INVALID_SCHEMA",
                              f"{path}/extensions/{key}",
                              "namespaced extension key (<prefix>.<name>)", key,
                              "move profile fields out of extensions and namespace the key"))


def _check_id(value, path, pattern, label, diags):
    if not isinstance(value, str) or not pattern.match(value):
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          f"{label} identifier grammar", value,
                          "fix the identifier to its Section 3.3 grammar"))


def _check_locator(value, path, diags):
    if not isinstance(value, str) or not value:
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "locator string", value, "supply a locator"))
        return
    if value.startswith("managed:"):
        if not MANAGED_RE.match(value):
            diags.append(diag("structure", "INVALID_SCHEMA", path,
                              "managed:<id>", value, "fix the managed ID"))
        return
    if value.startswith("/") or "\\" in value or "://" in value \
            or ".." in value.split("/"):
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "document-relative path without '..' segments", value,
                          "use a portable document-relative locator"))


def _check_selection_list(items, path, fields, diags, allow_null_digest=False,
                          family=None):
    if not isinstance(items, list):
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "array", items, "use an array of selection records"))
        return
    for i, rec in enumerate(items):
        rpath = f"{path}[{i}]"
        if not _check_fields(rec, rpath, fields,
                             ["digest"] if allow_null_digest else [], diags):
            continue
        if "family" in rec and rec["family"] not in ("picture", "audio"):
            diags.append(diag("structure", "INVALID_SCHEMA", f"{rpath}/family",
                              ["audio", "picture"], rec["family"],
                              "name a frozen family"))
        elif family is not None and rec.get("family") != family:
            diags.append(diag("structure", "INVALID_SCHEMA", f"{rpath}/family",
                              family, rec.get("family"),
                              "selection family must equal its owning track family"))
        if allow_null_digest and "digest" in rec and rec["digest"] is not None:
            if not isinstance(rec["digest"], str) or not DIGEST_RE.match(rec["digest"]):
                diags.append(diag("structure", "INVALID_SCHEMA",
                                  f"{rpath}/digest", "sha256:<64 lowercase hex>",
                                  rec["digest"], "fix the digest pin"))


def _check_effects(items, path, diags, family=None):
    if not isinstance(items, list):
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "array", items, "use an array of effects"))
        return
    for i, fx in enumerate(items):
        fpath = f"{path}[{i}]"
        if _check_fields(fx, fpath, ["id", "kind", "family", "value", "enabled"],
                         [], diags):
            _check_rational(fx.get("value"), f"{fpath}/value", {"linear"}, diags)
            _check_id(fx.get("id"), f"{fpath}/id", LOCAL_ID_RE, "effect", diags)
            if family is not None and fx.get("family") != family:
                diags.append(diag("structure", "INVALID_SCHEMA",
                                  f"{fpath}/family", family, fx.get("family"),
                                  "effect family must equal its owning track family"))


def _check_items(items, path, kinds, diags, family=None):
    if not isinstance(items, list):
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "array", items, "use an array of items"))
        return
    time_units = {"frames", "seconds"} if family == "picture" \
        else {"frames", "seconds", "samples"}
    for i, item in enumerate(items):
        ipath = f"{path}[{i}]"
        if not isinstance(item, dict):
            diags.append(diag("structure", "INVALID_SCHEMA", ipath,
                              "object", item, "use an object"))
            continue
        kind = item.get("kind")
        common = ["item_id", "kind"]
        _check_id(item.get("item_id"), f"{ipath}/item_id", LOCAL_ID_RE,
                  "item", diags)
        _check_extensions(item, ipath, diags,
                          protected=("item_id", "kind", "status", "extensions"))
        if kind == "gap":
            if _check_fields(item, ipath, common + ["duration"],
                             ["status", "extensions"], diags):
                _check_rational(item.get("duration"), f"{ipath}/duration",
                                time_units, diags)
        elif kind == "clip":
            if _check_fields(item, ipath,
                             common + ["member", "in", "duration", "speed"],
                             ["status", "extensions", "effects"], diags):
                _check_rational(item.get("in"), f"{ipath}/in", time_units, diags)
                _check_rational(item.get("duration"), f"{ipath}/duration",
                                time_units, diags)
                _check_rational(item.get("speed"), f"{ipath}/speed",
                                {"multiplier"}, diags)
                if "effects" in item:
                    _check_effects(item["effects"], f"{ipath}/effects", diags,
                                   family=family)
        elif kind == "use":
            if _check_fields(item, ipath,
                             common + ["definition", "in", "duration", "speed"],
                             ["name", "status", "extensions", "pins",
                              "selections", "note", "effects"], diags):
                _check_id(item.get("definition"), f"{ipath}/definition",
                          DEF_ID_RE, "definition", diags)
                _check_rational(item.get("in"), f"{ipath}/in", time_units, diags)
                _check_rational(item.get("duration"), f"{ipath}/duration",
                                time_units, diags)
                _check_rational(item.get("speed"), f"{ipath}/speed",
                                {"multiplier"}, diags)
                if "name" in item and not isinstance(item["name"], str):
                    diags.append(diag("structure", "INVALID_SCHEMA",
                                      f"{ipath}/name", "string", item["name"],
                                      "omit the field or supply a name"))
                if "note" in item and not isinstance(item["note"], str):
                    diags.append(diag("structure", "INVALID_SCHEMA",
                                      f"{ipath}/note",
                                      "string (absent means no note)", item["note"],
                                      "omit the field or supply annotation text"))
                if "pins" in item:
                    _check_selection_list(
                        item["pins"], f"{ipath}/pins",
                        ["family", "definition", "revision", "member"],
                        diags, allow_null_digest=True, family=family)
                if "selections" in item:
                    _check_selection_list(item["selections"],
                                          f"{ipath}/selections",
                                          ["family", "member"], diags,
                                          family=family)
                if "effects" in item:
                    _check_effects(item["effects"], f"{ipath}/effects", diags,
                                   family=family)
        if kind not in ("use", "clip", "gap"):
            diags.append(diag("structure", "INVALID_SCHEMA", f"{ipath}/kind",
                              sorted(kinds), kind,
                              "items must be use, clip, or gap; placement of a "
                              "known kind is checked at the references stage"))


def _member_family(member):
    if not isinstance(member, dict):
        return None
    if "samples" in member:
        return "audio"
    if "frames" in member:
        return "picture"
    return None


def structure_diagnostics(doc):
    diags = []
    if not isinstance(doc, dict):
        return [diag("structure", "INVALID_SCHEMA", "document", "object", doc,
                     "use an object")]
    if not _check_fields(doc, "document",
                         ["schema_version", "profile_id", "otio_version",
                          "document_id", "clock", "definitions", "defaults",
                          "film"], ["title"], diags):
        return sorted_diags(diags)
    if doc.get("schema_version") != 0 or isinstance(doc.get("schema_version"), bool):
        diags.append(diag("structure", "INVALID_SCHEMA", "schema_version", 0,
                          doc.get("schema_version"), "support schema version 0 only"))
    if doc.get("profile_id") != PROFILE_ID:
        diags.append(diag("structure", "INVALID_SCHEMA", "profile_id",
                          PROFILE_ID, doc.get("profile_id"),
                          "use the frozen profile identifier"))
    if doc.get("otio_version") != OTIO_PIN:
        diags.append(diag("structure", "INVALID_SCHEMA", "otio_version",
                          OTIO_PIN, doc.get("otio_version"),
                          f"use the pinned OpenTimelineIO {OTIO_PIN}"))
    _check_id(doc.get("document_id"), "document_id", DOC_ID_RE, "document", diags)
    clock = doc.get("clock") or {}
    if _check_fields(clock, "clock", ["fps", "sample_rate"], [], diags):
        _check_rational(clock.get("fps"), "clock/fps",
                        {"frames_per_second"}, diags)
        sr = clock.get("sample_rate")
        if not _is_int(sr) or sr <= 0:
            diags.append(diag("structure", "INVALID_SCHEMA", "clock/sample_rate",
                              "positive integer", sr,
                              "supply the PCM sample rate"))
    for i, defn in enumerate(doc.get("definitions") or []):
        dpath = f"definitions[{i}]"
        if not _check_fields(defn, dpath,
                             ["id", "revision", "members", "body"],
                             ["selections", "extensions"], diags):
            continue
        _check_id(defn.get("id"), f"{dpath}/id", DEF_ID_RE, "definition", diags)
        rev = defn.get("revision")
        if not _is_int(rev) or rev <= 0:
            diags.append(diag("structure", "INVALID_SCHEMA", f"{dpath}/revision",
                              "positive integer", rev,
                              "supply a positive revision"))
        _check_extensions(defn, dpath, diags,
                          protected=("id", "revision", "members", "body",
                                     "selections", "extensions"))
        if not defn.get("members"):
            diags.append(diag("structure", "INVALID_SCHEMA", f"{dpath}/members",
                              "non-empty array", [], "supply a member"))
        for j, member in enumerate(defn.get("members") or []):
            mpath = f"{dpath}/members[{j}]"
            if _check_fields(member, mpath, ["id", "locator", "digest"],
                             ["frames", "samples", "sample_rate"], diags):
                _check_id(member.get("id"), f"{mpath}/id", MEMBER_ID_RE,
                          "member", diags)
                _check_locator(member.get("locator"), f"{mpath}/locator", diags)
                if not isinstance(member.get("digest"), str) \
                        or not DIGEST_RE.match(member["digest"]):
                    diags.append(diag("structure", "INVALID_SCHEMA",
                                      f"{mpath}/digest", "sha256:<64 lowercase hex>",
                                      member.get("digest"), "supply the member digest"))
                has_frames, has_samples = "frames" in member, "samples" in member
                if has_frames == has_samples:
                    diags.append(diag("structure", "INVALID_SCHEMA", mpath,
                                      "exactly one of frames/samples",
                                      sorted(member),
                                      "a member supplies exactly one family extent"))
                if has_frames:
                    _check_rational(member.get("frames"), f"{mpath}/frames",
                                    {"frames"}, diags)
                    if "sample_rate" in member:
                        diags.append(diag("structure", "INVALID_SCHEMA",
                                          f"{mpath}/sample_rate",
                                          "absent for a picture member",
                                          member["sample_rate"],
                                          "picture members carry no sample_rate"))
                if has_samples:
                    _check_rational(member.get("samples"), f"{mpath}/samples",
                                    {"samples"}, diags)
                    if member.get("sample_rate") != clock.get("sample_rate"):
                        diags.append(diag("structure", "INVALID_SCHEMA",
                                          f"{mpath}/sample_rate",
                                          clock.get("sample_rate"),
                                          member.get("sample_rate"),
                                          "audio member sample_rate must equal the clock"))
        if "selections" in defn:
            _check_selection_list(defn["selections"], f"{dpath}/selections",
                                  ["family", "member"], diags)
        body = defn.get("body") or {}
        if _check_fields(body, f"{dpath}/body", ["items"], [], diags):
            members = defn.get("members") or []
            body_family = _member_family(members[0]) if members else None
            _check_items(body.get("items"), f"{dpath}/body/items",
                         {"clip", "gap"}, diags, family=body_family)
    for i, rec in enumerate(doc.get("defaults") or []):
        rpath = f"defaults[{i}]"
        if _check_fields(rec, rpath,
                         ["definition", "family", "revision", "member"], [], diags):
            if rec.get("family") not in ("picture", "audio"):
                diags.append(diag("structure", "INVALID_SCHEMA", f"{rpath}/family",
                                  ["audio", "picture"], rec.get("family"),
                                  "name a frozen family"))
    film = doc.get("film") or {}
    if _check_fields(film, "film", ["id", "duration", "tracks"],
                     ["selections", "extensions"], diags):
        _check_id(film.get("id"), "film/id", FILM_ID_RE, "film", diags)
        _check_extensions(film, "film", diags,
                          protected=("id", "duration", "tracks", "selections",
                                     "extensions"))
        _check_rational(film.get("duration"), "film/duration",
                        {"frames", "seconds"}, diags)
        if "selections" in film:
            _check_selection_list(film["selections"], "film/selections",
                                  ["family", "definition", "revision", "member"],
                                  diags)
        tracks = film.get("tracks")
        if not isinstance(tracks, list) or not tracks:
            diags.append(diag("structure", "INVALID_SCHEMA", "film/tracks",
                              "non-empty array of tracks", tracks,
                              "supply at least one track"))
            tracks = []
        for i, track in enumerate(tracks):
            tpath = f"film/tracks[{i}]"
            if not _check_fields(track, tpath, ["id", "family", "items"],
                                 ["status", "extensions"], diags):
                continue
            _check_id(track.get("id"), f"{tpath}/id", LOCAL_ID_RE, "track", diags)
            fam = track.get("family")
            if fam not in ("picture", "audio"):
                diags.append(diag("structure", "INVALID_SCHEMA", f"{tpath}/family",
                                  ["audio", "picture"], fam, "name a frozen family"))
                fam = None
            if "status" in track and track["status"] not in ("output", "draft", "guide"):
                diags.append(diag("structure", "INVALID_SCHEMA", f"{tpath}/status",
                                  ["draft", "guide", "output"], track["status"],
                                  "use a frozen status"))
            _check_extensions(track, tpath, diags,
                              protected=("id", "family", "items", "status",
                                         "extensions"))
            _check_items(track.get("items"), f"{tpath}/items", {"use", "gap"},
                         diags, family=fam)
    return sorted_diags(diags)


def _definition_equal(left, right):
    """Section 7 treats integers and floats as JSON numbers, excluding booleans."""
    if type(left) is not type(right):
        return {type(left), type(right)} == {int, float} and left == right
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _definition_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _definition_equal(a, b) for a, b in zip(left, right))
    return left == right


def definition_key_diagnostics(doc):
    by_key = {}
    for i, defn in enumerate(doc.get("definitions") or []):
        by_key.setdefault((defn.get("id"), defn.get("revision")), []).append(i)
    diags = []
    for (def_id, revision), indexes in sorted(by_key.items(),
                                              key=lambda kv: (str(kv[0]), kv[1])):
        if len(indexes) < 2:
            continue
        bodies = [doc["definitions"][i] for i in indexes]
        identical = all(_definition_equal(b, bodies[0]) for b in bodies[1:])
        diags.append(diag(
            "identity", "DEFINITION_CONFLICT", f"definitions/{def_id}@{revision}",
            "unique (definition, revision) key",
            {"definition": def_id, "revision": revision, "count": len(indexes)},
            "keep one body for (%s, %s) and renumber or remove the other"
            % (def_id, revision),
            paths=[f"definitions[{i}]" for i in indexes],
            kind="identical_duplicate" if identical else "conflicting_duplicate"))
    return diags


def local_identity_diagnostics(doc):
    diags = []

    def duplicates(values, path, label):
        seen, reported = set(), set()
        for value in values:
            if value in seen and value not in reported:
                reported.add(value)
                diags.append(diag("identity", "DUPLICATE_ID", path,
                                  f"unique {label}", value,
                                  f"rename or remove the duplicate {label}"))
            seen.add(value)

    def scan_items(items, path):
        duplicates([it.get("item_id") for it in items or []], path, "item_id")
        for item in items or []:
            duplicates([e.get("id") for e in item.get("effects") or []],
                       f"{path}/{item.get('item_id')}/effects", "effect id")

    for i, defn in enumerate(doc.get("definitions") or []):
        duplicates([m.get("id") for m in defn.get("members") or []],
                   f"definitions[{i}]/members", "member id")
        scan_items((defn.get("body") or {}).get("items") or [],
                   f"definitions[{i}]/body/items")
    tracks = (doc.get("film") or {}).get("tracks") or []
    duplicates([t.get("id") for t in tracks], "film/tracks", "track id")
    for track in tracks:
        scan_items(track.get("items") or [], f"film/tracks/{track.get('id')}/items")
    defaults = {}
    for rec in doc.get("defaults") or []:
        key = (rec.get("definition"), rec.get("family"))
        value = (rec.get("revision"), rec.get("member"))
        if key in defaults and defaults[key] != value:
            diags.append(diag("identity", "CONFLICTING_SELECTION",
                              f"defaults/{key[0]}/{key[1]}",
                              "one default per (definition, family)",
                              {"definition": rec.get("definition"),
                               "family": rec.get("family"),
                               "revision": rec.get("revision"),
                               "member": rec.get("member")},
                              "keep one default per (definition, family)"))
        defaults.setdefault(key, value)
    return sorted(diags, key=lambda d: (d["path"], d["code"]))


def reference_diagnostics(doc):
    diags = []
    for i, defn in enumerate(doc.get("definitions") or []):
        for j, item in enumerate((defn.get("body") or {}).get("items") or []):
            if item.get("kind") == "use":
                diags.append(diag(
                    "references", "NESTING_TOO_DEEP",
                    f"definitions[{i}]/body/items[{j}]",
                    "at most one definition level", item.get("definition"),
                    "flatten the nested use to one definition level"))
    return diags


def track_by_id(doc, track_id):
    return next(t for t in doc["film"]["tracks"] if t["id"] == track_id)


def _to_frames(value, doc):
    amount = rat(value)
    if value["unit"] == "seconds":
        return amount * rat(doc["clock"]["fps"])
    if value["unit"] == "samples":
        return amount * rat(doc["clock"]["fps"]) / doc["clock"]["sample_rate"]
    return amount


def _to_native(value, doc, family):
    amount = rat(value)
    fps = rat(doc["clock"]["fps"])
    sr = Fraction(doc["clock"]["sample_rate"])
    if family == "picture":
        if value["unit"] == "seconds":
            return amount * fps
        if value["unit"] == "samples":
            return amount * fps / sr
        return amount
    if value["unit"] == "seconds":
        return amount * sr
    if value["unit"] == "frames":
        return amount * sr / fps
    return amount


def time_diagnostics(doc):
    diags = []
    if rat(doc["clock"]["fps"]) <= 0:
        return [diag("time", "INVALID_TIME", "clock/fps", "positive fps",
                     doc["clock"]["fps"], "supply a positive rate")]
    if rat(doc["film"]["duration"]) < 0:
        return [diag("time", "INVALID_TIME", "film/duration",
                     "nonnegative duration", doc["film"]["duration"],
                     "supply a nonnegative film duration")]

    def check_item(item, path):
        try:
            if "speed" in item and rat(item["speed"]) <= 0:
                diags.append(diag("time", "INVALID_TIME", f"{path}/speed",
                                  "positive speed", item["speed"],
                                  "supply a positive speed"))
            if "duration" in item and rat(item["duration"]) < 0:
                diags.append(diag("time", "INVALID_TIME", f"{path}/duration",
                                  "nonnegative duration", item["duration"],
                                  "correct the named time field"))
            if "in" in item and rat(item["in"]) < 0:
                diags.append(diag("time", "INVALID_TIME", f"{path}/in",
                                  "nonnegative in-point", item["in"],
                                  "correct the named time field"))
        except Exception:
            pass

    for i, defn in enumerate(doc.get("definitions") or []):
        for j, member in enumerate(defn["members"]):
            extent = "frames" if "frames" in member else "samples"
            if rat(member[extent]) <= 0:
                diags.append(diag("time", "INVALID_TIME",
                                  f"definitions[{i}]/members[{j}]/{extent}",
                                  "positive extent", member[extent],
                                  "supply a positive extent"))
        for j, item in enumerate((defn.get("body") or {}).get("items") or []):
            check_item(item, f"definitions[{i}]/body/items[{j}]")
    for ti, track in enumerate((doc.get("film") or {}).get("tracks") or []):
        for idx, item in enumerate(track.get("items") or []):
            check_item(item, f"film/tracks[{ti}]/items[{idx}]")
        try:
            total = sum((_to_frames(it["duration"], doc)
                         for it in track.get("items") or []
                         if "duration" in it), Fraction(0))
            declared = _to_frames(doc["film"]["duration"], doc)
            if total > declared:
                diags.append(diag("time", "INVALID_TIME",
                                  f"film/tracks/{track.get('id')}/duration",
                                  "items sum within declared duration",
                                  {"track": track.get("id"),
                                   "items": str(total), "declared": str(declared)},
                                  "trim items or raise the declared film duration"))
        except Exception:
            pass
    return diags


def capability_diagnostics(doc):
    diags = []
    admitted = {"gain"}

    def scan(items, path):
        for item in items or []:
            for fx in item.get("effects") or []:
                if fx.get("kind") not in admitted:
                    diags.append(diag(
                        "capability", "UNSUPPORTED_EFFECT",
                        f"{path}/{item.get('item_id')}/effects/{fx.get('id')}",
                        sorted(admitted), fx.get("kind"),
                        "remove the effect or claim no render for this placement"))

    for track in (doc.get("film") or {}).get("tracks") or []:
        scan(track.get("items") or [], f"film/tracks/{track.get('id')}/items")
    for defn in doc.get("definitions") or []:
        scan((defn.get("body") or {}).get("items") or [],
             f"definitions/{defn.get('id')}@{defn.get('revision')}/body/items")
    return diags


def _quantise(amount):
    floor = amount.numerator // amount.denominator
    return floor + 1 if amount - floor >= Fraction(1, 2) else floor


def film_positions(doc, track_id):
    track = track_by_id(doc, track_id)
    family = track["family"]
    out, cursor = [], Fraction(0)
    for item in track["items"]:
        span = _to_native(item["duration"], doc, family)
        out.append((item, cursor, cursor + span))
        cursor += span
    declared = _to_native(doc["film"]["duration"], doc, family)
    if cursor < declared:
        gap_amount = declared - cursor
        out.append(({"item_id": "gap/trailing", "kind": "gap",
                     "duration": {"num": str(gap_amount.numerator),
                                  "den": str(gap_amount.denominator),
                                  "unit": "frames" if family == "picture"
                                  else "samples"},
                     "derived": True}, cursor, declared))
    return out


def body_layout(defn, doc):
    members = defn.get("members") or []
    family = _member_family(members[0]) if members else "picture"
    out, cursor = [], Fraction(0)
    for item in defn["body"]["items"]:
        span = _to_native(item["duration"], doc, family)
        out.append((item, cursor, cursor + span))
        cursor += span
    return out, family


def _index(doc):
    definitions = {(d["id"], d["revision"]): d for d in doc["definitions"]}
    defaults = {(r["definition"], r["family"]): r for r in doc["defaults"]}
    doc_selections = {}
    for rec in doc["film"].get("selections", []):
        key = rec["definition"], rec["family"]
        if doc_selections.setdefault(key, rec) != rec:
            doc_selections[key] = None
    return definitions, defaults, doc_selections


def _unresolved(placement, family, definition, code, source=None):
    return {"placement": placement, "family": family,
            "definition": definition, "revision": None, "member": None,
            "digest": None, "selection_source": source,
            "status": "unresolved", "code": code, "source_range": None}


def resolve(doc):
    definitions, defaults, doc_selections = _index(doc)
    film_id = doc["film"]["id"]
    results = []
    for track in doc["film"]["tracks"]:
        family = track["family"]
        unit = "frames" if family == "picture" else "samples"
        for item, start, end in film_positions(doc, track["id"]):
            if item.get("kind") != "use":
                continue
            placement = f"{film_id}/{track['id']}/{item['item_id']}"
            definition_id = item["definition"]
            chosen = None
            code = None
            pins = [p for p in item.get("pins") or [] if p["family"] == family]
            selections = [s for s in item.get("selections") or []
                          if s["family"] == family]
            if pins:
                def claim(p):
                    return (p["definition"], p["revision"], p["member"],
                            ("absent", None) if "digest" not in p
                            else ("present", p["digest"]))
                if len({claim(p) for p in pins}) > 1:
                    code = "CONFLICTING_SELECTION"
                else:
                    p = pins[0]
                    chosen = (p["definition"], p["revision"], p["member"],
                              "local-pin", p)
            elif selections:
                if len({s["member"] for s in selections}) > 1:
                    code = "CONFLICTING_SELECTION"
                elif (definition_id, family) in defaults:
                    rev = defaults[(definition_id, family)]["revision"]
                    chosen = (definition_id, rev, selections[0]["member"],
                              "local-selection", None)
                else:
                    code = "UNRESOLVED"
            else:
                candidate = None
                if (definition_id, family) in doc_selections:
                    record = doc_selections[(definition_id, family)]
                    if record is None:
                        results.append(_unresolved(placement, family, definition_id,
                                                   "CONFLICTING_SELECTION"))
                        continue
                    candidate = record["revision"]
                elif (definition_id, family) in defaults:
                    candidate = defaults[(definition_id, family)]["revision"]
                comp = []
                if candidate is not None and (definition_id, candidate) in definitions:
                    comp = [s for s in definitions[(definition_id, candidate)]
                            .get("selections") or [] if s["family"] == family]
                if comp:
                    if len({s["member"] for s in comp}) > 1:
                        code = "CONFLICTING_SELECTION"
                    else:
                        chosen = (definition_id, candidate, comp[0]["member"],
                                  "composition-selection", None)
                elif (definition_id, family) in doc_selections:
                    r = doc_selections[(definition_id, family)]
                    chosen = (r["definition"], r["revision"], r["member"],
                              "document-selection", None)
                elif (definition_id, family) in defaults:
                    r = defaults[(definition_id, family)]
                    chosen = (r["definition"], r["revision"], r["member"],
                              "family-default", None)
                else:
                    code = "UNRESOLVED"
            if code == "CONFLICTING_SELECTION":
                results.append(_unresolved(placement, family, definition_id, code))
                continue
            if chosen is None:
                results.append(_unresolved(placement, family, definition_id,
                                           code or "UNRESOLVED",
                                           "local-selection" if selections else None))
                continue
            def_id, revision, member_id, source, pinrec = chosen
            defn = definitions.get((def_id, revision))
            member = None
            if defn is not None:
                member = next((m for m in defn["members"]
                               if m["id"] == member_id), None)
            if defn is None or member is None:
                results.append(_unresolved(placement, family, def_id,
                                           "UNRESOLVED", source))
                continue
            want = "frames" if family == "picture" else "samples"
            if want not in member:
                results.append(_unresolved(placement, family, def_id,
                                           "UNRESOLVED", source))
                continue
            if pinrec is not None and "digest" in pinrec:
                if pinrec["digest"] is None:
                    res = _unresolved(placement, family, def_id, "MISSING_DIGEST")
                    res["selection_source"] = source
                    results.append(res)
                    continue
                if pinrec["digest"] != member["digest"]:
                    res = _unresolved(placement, family, def_id, "DIGEST_MISMATCH")
                    res["selection_source"] = source
                    results.append(res)
                    continue
            layout, body_family = body_layout(defn, doc)
            if body_family != family:
                results.append(_unresolved(placement, family, def_id,
                                           "UNRESOLVED", source))
                continue
            body_start = _to_native(item["in"], doc, family)
            body_end = body_start + _to_native(item["duration"], doc, family) \
                * rat(item["speed"])
            body_total = layout[-1][2] if layout else Fraction(0)
            if body_end > body_total:
                res = _unresolved(placement, family, def_id,
                                  "RANGE_EXCEEDS_MEMBER")
                res["selection_source"] = source
                results.append(res)
                continue
            src_start = src_end = None
            for clip, cstart, cend in layout:
                if clip.get("kind") != "clip":
                    continue
                lo, hi = max(body_start, cstart), min(body_end, cend)
                if lo >= hi:
                    continue
                if not any(m["id"] == clip["member"] and _member_family(m) == family
                           for m in defn["members"]):
                    code = "UNRESOLVED"
                    break
                speed = rat(clip["speed"])
                m_start = _to_native(clip["in"], doc, family) + (lo - cstart) * speed
                m_end = _to_native(clip["in"], doc, family) + (hi - cstart) * speed
                src_start = m_start if src_start is None else min(src_start, m_start)
                src_end = m_end if src_end is None else max(src_end, m_end)
            if code:
                results.append(_unresolved(placement, family, def_id, code, source))
                continue
            available = rat(member[want])
            if src_start is None or src_start < 0 or src_end > available:
                res = _unresolved(placement, family, def_id,
                                  "RANGE_EXCEEDS_MEMBER")
                res["selection_source"] = source
                results.append(res)
                continue
            q_start, q_end = _quantise(src_start), _quantise(src_end)
            results.append({
                "placement": placement, "family": family,
                "definition": def_id, "revision": revision,
                "member": member_id, "digest": member["digest"],
                "selection_source": source, "status": "resolved",
                "source_range": {
                    "start": {"num": str(q_start), "den": "1", "unit": unit},
                    "duration": {"num": str(q_end - q_start), "den": "1",
                                 "unit": unit},
                    "unit": unit}})
    return results


def diagnose(doc):
    blocking = structure_diagnostics(doc)
    if not blocking:
        blocking = definition_key_diagnostics(doc)
    if not blocking:
        blocking = local_identity_diagnostics(doc)
    if not blocking:
        blocking = reference_diagnostics(doc)
    if not blocking:
        blocking = time_diagnostics(doc)
    capability = capability_diagnostics(doc) if not blocking else []
    results = None if blocking else resolve(doc)
    return blocking, capability, results


def _effective_output(doc, track, item):
    if item.get("status") is not None:
        return item["status"] == "output"
    return track.get("status", "output") == "output"


def _floor_frac(amount):
    return amount.numerator // amount.denominator


def frames_payload(doc, results):
    by_placement = {r["placement"]: r for r in results}
    film_id = doc["film"]["id"]
    picture = next((t for t in doc["film"]["tracks"]
                    if t.get("family") == "picture"), None)
    if picture is None:
        return {}
    declared = _to_native(doc["film"]["duration"], doc, "picture")
    count = int(declared) if declared.denominator == 1 else _quantise(declared)
    if count < 0:
        count = 0
    spans = film_positions(doc, picture["id"])
    frames = {}
    for frame in range(count):
        hit = None
        for item, start, end in spans:
            if start <= frame < end:
                hit = (item, start, end)
                break
        if hit is None:
            frames[str(frame)] = {
                "placement": f"{film_id}/{picture['id']}/gap/trailing",
                "label": None, "rgb": [0, 0, 0]}
            continue
        item, start, _end = hit
        placement = f"{film_id}/{picture['id']}/{item['item_id']}"
        label = None
        if item.get("kind") == "use" and _effective_output(doc, picture, item):
            res = by_placement.get(placement)
            if res is not None and res.get("status") == "resolved":
                src0 = rat(res["source_range"]["start"])
                mapped = src0 + (Fraction(frame) - start) * rat(item["speed"])
                label = _floor_frac(mapped)
        if label is None:
            frames[str(frame)] = {"placement": placement, "label": None,
                                  "rgb": [0, 0, 0]}
        else:
            frames[str(frame)] = {"placement": placement, "label": label,
                                  "rgb": [label + 1, 0, 0]}
    return frames


def pcm_payload(doc, results):
    by_placement = {r["placement"]: r for r in results}
    definitions = {(d["id"], d["revision"]): d for d in doc["definitions"]}
    film_id = doc["film"]["id"]
    declared = _to_native(doc["film"]["duration"], doc, "audio")
    total = int(declared) if declared.denominator == 1 else _quantise(declared)
    if total < 0:
        total = 0
    out = [(0, 0)] * total
    for track in doc["film"]["tracks"]:
        if track.get("family") != "audio":
            continue
        for item, start, end in film_positions(doc, track["id"]):
            if item.get("kind") != "use":
                continue
            if not _effective_output(doc, track, item):
                continue
            placement = f"{film_id}/{track['id']}/{item['item_id']}"
            res = by_placement.get(placement)
            if res is None or res.get("status") != "resolved":
                continue
            defn = definitions.get((res["definition"], res["revision"]))
            if defn is None:
                continue
            layout, _fam = body_layout(defn, doc)
            gain = Fraction(1)
            for fx in item.get("effects") or []:
                if fx.get("kind") == "gain" and fx.get("enabled"):
                    gain *= rat(fx["value"])
            use_in = _to_native(item["in"], doc, "audio")
            use_speed = rat(item["speed"])
            clips = [(c, cs, ce, _to_native(c["in"], doc, "audio"), rat(c["speed"]))
                     for c, cs, ce in layout if c.get("kind") == "clip"]
            lo_i, hi_i = int(start), int(end)
            if lo_i < 0:
                lo_i = 0
            if hi_i > total:
                hi_i = total
            integral = use_speed == 1 and start.denominator == 1 \
                and use_in.denominator == 1 and all(
                    cspeed == 1 and cs.denominator == 1
                    and ce.denominator == 1 and cin.denominator == 1
                    for _c, cs, ce, cin, cspeed in clips)
            if integral:
                start_i, use_in_i = int(start), int(use_in)
                clips_i = [(int(cs), int(ce), int(cin))
                           for _c, cs, ce, cin, _s in clips]
                for pos in range(lo_i, hi_i):
                    body_pos = use_in_i + (pos - start_i)
                    sample = None
                    for cs, ce, cin in clips_i:
                        if cs <= body_pos < ce:
                            sample = cin + (body_pos - cs)
                            break
                    if sample is None or sample < 0:
                        continue
                    left = (sample % 257) - 128
                    out[pos] = (left, -left) if gain == 1 else \
                        (int(left * gain), int(-left * gain))
            else:
                for pos in range(lo_i, hi_i):
                    body_pos = use_in + (Fraction(pos) - start) * use_speed
                    sample = None
                    for _clip, cs, ce, cin, cspeed in clips:
                        if cs <= body_pos < ce:
                            sample = _floor_frac(cin + (body_pos - cs) * cspeed)
                            break
                    if sample is None or sample < 0:
                        continue
                    left = (sample % 257) - 128
                    out[pos] = (left, -left) if gain == 1 else \
                        (int(left * gain), int(-left * gain))
    left_h = hashlib.sha256()
    right_h = hashlib.sha256()
    stereo_h = hashlib.sha256()
    left_h.update(struct.pack(f"<{len(out)}h", *[left for left, _r in out]))
    right_h.update(struct.pack(f"<{len(out)}h", *[_r for _l, _r in out]))
    stereo_h.update(struct.pack(f"<{2 * len(out)}h",
                                *[v for pair in out for v in pair]))
    return {
        "samples_per_channel": total,
        "left_sha256": "sha256:" + left_h.hexdigest(),
        "right_sha256": "sha256:" + right_h.hexdigest(),
        "stereo_sha256": "sha256:" + stereo_h.hexdigest(),
    }


def compute_payload(doc):
    blocking, capability, results = diagnose(doc)
    if blocking:
        return {"view": doc, "diagnostics": blocking}
    payload = {"view": doc, "resolution": results,
               "frames": frames_payload(doc, results),
               "pcm": pcm_payload(doc, results)}
    if capability:
        payload = {"view": doc, "resolution": results, "capability": capability,
                   "frames": payload["frames"], "pcm": payload["pcm"]}
    return payload


_MISSING = object()


def strict_eq(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, dict):
        return set(actual) == set(expected) and all(
            strict_eq(actual[k], expected[k]) for k in actual)
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(
            strict_eq(a, e) for a, e in zip(actual, expected))
    return actual == expected


def read_path(doc, path):
    if not isinstance(path, str) or not path:
        return _MISSING
    node = doc
    for token in path.split("/"):
        match = PATH_TOKEN_RE.match(token)
        if match is None:
            return _MISSING
        name, brackets = match.group(1), match.group(2)
        if not isinstance(node, dict) or name not in node:
            return _MISSING
        node = node[name]
        for index_text in re.findall(r"\[(\d+)\]", brackets):
            index = int(index_text)
            if not isinstance(node, list) or index >= len(node):
                return _MISSING
            node = node[index]
    return node


def _op_diag(code, index, path, expected, actual, remedy):
    out = {"stage": "operation", "code": code, "path": path,
           "expected": expected, "actual": actual, "remedy": remedy}
    if index is not None:
        out = {"stage": "operation", "code": code, "operation_index": index,
               "path": path, "expected": expected, "actual": actual,
               "remedy": remedy}
    return out


def _find_use(doc, target, index):
    """Return (track, item) or a refusal diagnostic for a write target."""
    film_id = doc["film"]["id"]
    if not isinstance(target, str) or "/" not in target:
        named = sorted({f"{film_id}/{t['id']}/{it['item_id']}"
                        for t in doc["film"]["tracks"] for it in t["items"]
                        if it.get("name") == target and it.get("kind") == "use"})
        return _op_diag("AMBIGUOUS_TARGET", index, "target", named, target,
                        "address the placement path, not the display name")
    parts = target.split("/")
    if len(parts) != 3 or parts[0] != film_id:
        return _op_diag("MISSING_MEDIA", index, "target", target, target,
                        "retarget to an existing placement")
    track = next((t for t in doc["film"]["tracks"] if t["id"] == parts[1]), None)
    item = None
    if track is not None:
        item = next((it for it in track["items"]
                     if it["item_id"] == parts[2] and it["kind"] == "use"), None)
    if item is None:
        return _op_diag("MISSING_MEDIA", index, "target", target, target,
                        "retarget to an existing placement")
    return track, item


def _valid_rational(value):
    return isinstance(value, dict) and set(value) == {"num", "den", "unit"} \
        and isinstance(value["num"], str) and INT_STRING.match(value["num"]) \
        and value["num"] != "-0" and isinstance(value["den"], str) \
        and INT_STRING.match(value["den"]) and int(value["den"]) > 0 \
        and value["unit"] in ("frames", "seconds", "frames_per_second",
                              "samples", "hertz", "multiplier", "linear")


def apply_operations(doc, batch):
    """Apply a Section 12 batch to a copy; first failure refuses whole."""
    if not isinstance(batch, dict):
        return doc, [_op_diag("INVALID_SCHEMA", None, "batch", "object", batch,
                              "supply a batch object")]
    if batch.get("schema_version") != 0 or isinstance(batch.get("schema_version"), bool):
        return doc, [_op_diag("INVALID_SCHEMA", None, "schema_version", 0,
                              batch.get("schema_version"),
                              "support schema version 0 only")]
    if batch.get("profile_id") != PROFILE_ID:
        return doc, [_op_diag("INVALID_SCHEMA", None, "profile_id", PROFILE_ID,
                              batch.get("profile_id"),
                              "use the frozen profile identifier")]
    basis = batch.get("basis") or {}
    if not isinstance(basis, dict) or basis.get("document_id") != doc.get("document_id"):
        return doc, [_op_diag("STALE_BASIS", None, "basis/document_id",
                              doc.get("document_id"), basis.get("document_id")
                              if isinstance(basis, dict) else basis,
                              "re-inspect and reissue the batch")]
    if isinstance(basis, dict) and "basis_id" in basis \
            and basis["basis_id"] != (doc.get("film") or {}).get("id"):
        return doc, [_op_diag("STALE_BASIS", None, "basis/basis_id",
                              (doc.get("film") or {}).get("id"), basis["basis_id"],
                              "re-inspect and reissue the batch")]
    policy = batch.get("clock_policy") or {}
    if isinstance(policy, dict) and "fps" in policy:
        try:
            same = _valid_rational(policy["fps"]) \
                and rat(policy["fps"]) == rat(doc["clock"]["fps"])
        except Exception:
            same = False
        if not same:
            return doc, [_op_diag("INVALID_SCHEMA", None, "clock_policy/fps",
                                  doc["clock"]["fps"], policy["fps"],
                                  "use the document clock fps")]
    reads = batch.get("expected_reads", [])
    if not isinstance(reads, list):
        return doc, [_op_diag("INVALID_SCHEMA", None, "expected_reads", "array",
                              reads, "supply a list of expected reads")]
    for entry in reads:
        if not isinstance(entry, dict) or "path" not in entry or "value" not in entry:
            return doc, [_op_diag("INVALID_SCHEMA", None, "expected_reads",
                                  "{path, value}", entry,
                                  "supply path and value for each read")]
        actual = read_path(doc, entry["path"])
        if actual is _MISSING or not strict_eq(actual, entry["value"]):
            return doc, [_op_diag(
                "STALE_BASIS", None, entry["path"], entry["value"],
                None if actual is _MISSING else actual,
                "re-inspect and reissue the batch")]
    operations = batch.get("operations")
    if not isinstance(operations, list):
        return doc, [_op_diag("INVALID_SCHEMA", None, "operations", "array",
                              operations, "supply a list of operations")]
    seen_ids = set()
    for op in operations:
        if not isinstance(op, dict) or not isinstance(op.get("id"), str) \
                or op["id"] in seen_ids:
            return doc, [_op_diag("INVALID_SCHEMA", None, "operations",
                                  "unique operation id",
                                  op.get("id") if isinstance(op, dict) else op,
                                  "give each operation a unique stable id")]
        seen_ids.add(op["id"])
    proposed = copy.deepcopy(doc)
    for index, op in enumerate(operations):
        kind = op.get("op")
        if kind == "set_default":
            if op.get("target") is not None:
                return doc, [_op_diag("INVALID_SCHEMA", index,
                                      f"operations[{index}]/target", None,
                                      op.get("target"),
                                      "set_default requires a null target")]
            family = op.get("family")
            if family not in ("picture", "audio") or not _is_int(op.get("revision")) \
                    or op.get("revision", 0) <= 0 \
                    or not isinstance(op.get("definition"), str) \
                    or not isinstance(op.get("member"), str):
                return doc, [_op_diag("INVALID_RANGE", index,
                                      f"operations[{index}]",
                                      "valid (definition, family, revision, member)",
                                      op, "correct the operation fields")]
            record = next((r for r in proposed["defaults"]
                           if r["definition"] == op["definition"]
                           and r["family"] == family), None)
            if record is None:
                proposed["defaults"].append(
                    {"definition": op["definition"], "family": family,
                     "revision": op["revision"], "member": op["member"]})
            else:
                record["revision"] = op["revision"]
                record["member"] = op["member"]
            continue
        found = _find_use(proposed, op.get("target"), index)
        if not isinstance(found, tuple):
            return doc, [found]
        track, item = found
        if kind == "trim_use":
            if not _valid_rational(op.get("duration")) \
                    or not _valid_rational(op.get("expected_duration")):
                return doc, [_op_diag("INVALID_RANGE", index,
                                      f"operations[{index}]",
                                      "rational duration and expected_duration",
                                      op, "correct the operation fields")]
            if rat(item["duration"]) != rat(op["expected_duration"]):
                ti = proposed["film"]["tracks"].index(track)
                ii = track["items"].index(item)
                return doc, [_op_diag(
                    "STALE_BASIS", index,
                    f"film/tracks[{ti}]/items[{ii}]/duration",
                    op["expected_duration"], item["duration"],
                    "re-inspect and reissue the batch")]
            if rat(op["duration"]) < 0:
                return doc, [_op_diag("INVALID_RANGE", index,
                                      f"operations[{index}]/duration",
                                      "nonnegative duration", op["duration"],
                                      "correct the operation fields")]
            item["duration"] = copy.deepcopy(op["duration"])
        elif kind == "set_pin":
            family = op.get("family")
            if family != track["family"] \
                    or not isinstance(op.get("definition"), str) \
                    or not _is_int(op.get("revision")) \
                    or not isinstance(op.get("member"), str) \
                    or ("digest" in op and op["digest"] is not None
                        and not (isinstance(op["digest"], str)
                                 and DIGEST_RE.match(op["digest"]))):
                return doc, [_op_diag("INVALID_RANGE", index,
                                      f"operations[{index}]",
                                      "valid pin for the owning track family",
                                      op, "correct the operation fields")]
            pin = {"family": family, "definition": op["definition"],
                   "revision": op["revision"], "member": op["member"]}
            if "digest" in op:
                pin["digest"] = copy.deepcopy(op["digest"])
            kept = [p for p in item.get("pins") or [] if p.get("family") != family]
            item["pins"] = kept + [pin]
        elif kind == "clear_pin":
            if op.get("family") not in ("picture", "audio"):
                return doc, [_op_diag("INVALID_RANGE", index,
                                      f"operations[{index}]/family",
                                      ["audio", "picture"], op.get("family"),
                                      "correct the operation fields")]
            kept = [p for p in item.get("pins") or []
                    if p.get("family") != op["family"]]
            if kept:
                item["pins"] = kept
            else:
                item.pop("pins", None)
        elif kind == "annotate":
            if "note" not in op or not (isinstance(op["note"], str)
                                        or op["note"] is None):
                return doc, [_op_diag("INVALID_RANGE", index,
                                      f"operations[{index}]/note",
                                      "string or null", op.get("note"),
                                      "correct the operation fields")]
            if op["note"] is None:
                item.pop("note", None)
            else:
                item["note"] = op["note"]
        else:
            return doc, [_op_diag("INVALID_SCHEMA", index,
                                  f"operations[{index}]/op",
                                  ["annotate", "clear_pin", "set_default",
                                   "set_pin", "trim_use"], kind,
                                  "use a catalogued operation")]
    return proposed, []


# ---------------------------------------------------------------------------
# Media recipes, exact comparison, manifest runner (Section 14.1)
# ---------------------------------------------------------------------------

def media_digest(recipe):
    """SHA-256 of the bytes synthesized from a small checked-in recipe."""
    if not isinstance(recipe, dict):
        raise ValueError("recipe must be an object")
    kind = recipe.get("kind")
    digest = hashlib.sha256()
    if kind == "plate":
        frames = recipe.get("frames")
        if not _is_int(frames) or frames <= 0 or frames > 255:
            raise ValueError("plate recipe needs frames in 1..255")
        for n in range(frames):
            digest.update(bytes((n + 1, 0, 0)))
    elif kind == "pcm":
        samples = recipe.get("samples")
        if not _is_int(samples) or samples <= 0 \
                or not _is_int(recipe.get("sample_rate")) \
                or recipe.get("sample_rate", 0) <= 0 \
                or recipe.get("channels") != 2:
            raise ValueError("pcm recipe needs samples, sample_rate, channels=2")
        block = b"".join(struct.pack("<hh", (k % 257) - 128, -((k % 257) - 128))
                         for k in range(257))
        digest.update(block * (samples // 257))
        rest = samples % 257
        if rest:
            digest.update(block[:rest * 4])
    else:
        raise ValueError("unknown media recipe kind")
    return "sha256:" + digest.hexdigest()


def compare(actual, expected, path="", out=None):
    if out is None:
        out = set()
    if path == "frames" and isinstance(actual, dict) and isinstance(expected, dict):
        for key in set(actual) | set(expected):
            if key not in actual or key not in expected \
                    or not strict_eq(actual[key], expected[key]):
                out.add(f"frames/{key}")
        return out
    if isinstance(actual, dict) and isinstance(expected, dict):
        for key in set(actual) | set(expected):
            sub = f"{path}/{key}" if path else key
            if key not in actual or key not in expected:
                out.add(sub)
            else:
                compare(actual[key], expected[key], sub, out)
        return out
    if isinstance(actual, list) and isinstance(expected, list):
        if len(actual) != len(expected):
            out.add(path)
            return out
        for i, (a_item, e_item) in enumerate(zip(actual, expected)):
            compare(a_item, e_item, f"{path}/{i}", out)
        return out
    if not strict_eq(actual, expected):
        out.add(path)
    return out


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _relative_ok(base, rel):
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
        return False
    if ".." in Path(rel).parts:
        return False
    try:
        return (base / rel).resolve().is_relative_to(base.resolve())
    except Exception:
        return False


def _manifest_cases(manifest, base):
    """Validated case list, or None when the manifest is malformed."""
    if not isinstance(manifest, dict):
        return None
    if type(manifest.get("schema_version")) is not int \
            or manifest.get("schema_version") != 0:
        return None
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        return None
    seen = set()
    for case in cases:
        if not isinstance(case, dict):
            return None
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id or case_id in seen:
            return None
        seen.add(case_id)
        if not _relative_ok(base, case.get("input")) \
                or not _relative_ok(base, case.get("expected")):
            return None
        if "operations" in case and case["operations"] is not None \
                and not _relative_ok(base, case["operations"]):
            return None
        media = case.get("media")
        if not isinstance(media, list):
            return None
        for entry in media:
            if not isinstance(entry, dict) \
                    or not _relative_ok(base, entry.get("path")) \
                    or not isinstance(entry.get("digest"), str) \
                    or not DIGEST_RE.match(entry["digest"]):
                return None
    return cases


def _run_case(base, case):
    differences = set()
    for entry in case["media"]:
        try:
            actual_digest = media_digest(_load_json(base / entry["path"]))
        except Exception:
            actual_digest = None
        if actual_digest != entry["digest"]:
            differences.add(f"media/{entry['path']}")
    if differences:
        return {"id": case["id"], "passed": False,
                "differences": sorted(differences)}
    try:
        doc = _load_json(base / case["input"])
    except Exception:
        return {"id": case["id"], "passed": False, "differences": ["input"]}
    if case.get("operations"):
        try:
            batch = _load_json(base / case["operations"])
        except Exception:
            return {"id": case["id"], "passed": False,
                    "differences": ["operations"]}
        view, op_diags = apply_operations(doc, batch)
        actual = {"view": doc, "diagnostics": op_diags} if op_diags \
            else compute_payload(view)
    else:
        actual = compute_payload(doc)
    try:
        expected = _load_json(base / case["expected"])
    except Exception:
        return {"id": case["id"], "passed": False, "differences": ["expected"]}
    differences = compare(actual, expected)
    return {"id": case["id"], "passed": not differences,
            "differences": sorted(differences)}


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if len(argv) != 2:
        print(json.dumps({"schema_version": 0, "cases": []},
                         ensure_ascii=False, separators=(",", ":")))
        return 2
    manifest_path = Path(argv[1])
    try:
        manifest = _load_json(manifest_path)
        base = manifest_path.resolve().parent
    except Exception:
        print(json.dumps({"schema_version": 0, "cases": []},
                         ensure_ascii=False, separators=(",", ":")))
        return 2
    cases = _manifest_cases(manifest, base)
    if cases is None:
        print(json.dumps({"schema_version": 0, "cases": []},
                         ensure_ascii=False, separators=(",", ":")))
        return 2
    results = []
    for case in cases:
        try:
            results.append(_run_case(base, case))
        except Exception:
            results.append({"id": case["id"], "passed": False,
                            "differences": ["input"]})
    print(json.dumps({"schema_version": 0, "cases": results},
                     ensure_ascii=False, separators=(",", ":")))
    return 0 if results and all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
