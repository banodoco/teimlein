"""Executable contract tests for the OCD-7 freeze (spec/contract.md).

These tests are the checker rules of the contract, kept test-local: they
load examples/tiny.json, derive every expected identity and time from the
written rules alone (rational composition, Section 6; selection
precedence, Section 8; error precedence, Section 7), and assert the
observable outcomes. Picture and music are independent tracks: picture
edits never mirror onto the score placement. PCM and plate checks are
synthetic expected-value comparisons (Section 6.1); no rendering,
decoding, or installation is claimed. No library code ships with this
freeze.
"""
import copy
import json
import math
import re
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "tiny.json"
SPEC = ROOT / "spec" / "contract.md"

PROFILE_ID = "provisional.open-timeline/otio-profile@0"
OTIO_PIN = "0.18.1"
DIGEST_A = "sha256:7e3a7400e6b4ad374e557d1e808dd69a8d3a25f48bf413f9fee353bd42c46b8f"
DIGEST_B = "sha256:6e3f79c2d7d25e288528ab6e60c4b823ff33f8be77169e774db00cd17c7be329"
DIGEST_S = "sha256:" + "5a" * 32
INT_STRING = re.compile(r"^-?(0|[1-9][0-9]*)$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
EXT_KEY_RE = re.compile(r"^[a-z][a-z0-9-]*\.[^.\s].*$")
DOC_ID_RE = re.compile(r"^doc/[a-z0-9]+(-[a-z0-9]+)*$")
FILM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
DEF_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
MEMBER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
LOCAL_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


def load_example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def load_spec():
    return SPEC.read_text(encoding="utf-8")


def rat(obj):
    """Exact rational value of a wire rational (Section 3.1)."""
    return Fraction(int(obj["num"]), int(obj["den"]))


def diag(stage, code, path, expected, actual, remedy, **extra):
    out = {"stage": stage, "code": code, "path": path,
           "expected": expected, "actual": actual, "remedy": remedy}
    out.update(extra)
    return out


def track_by_id(doc, track_id):
    return next(t for t in doc["film"]["tracks"] if t["id"] == track_id)


def pic_items(doc):
    return track_by_id(doc, "picture")["items"]


def music_items(doc):
    return track_by_id(doc, "music")["items"]


def score_item(doc):
    return music_items(doc)[0]


def placement_of(doc, track_id, item_id):
    return f"{doc['film']['id']}/{track_id}/{item_id}"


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
        if not re.match(r"^managed:[A-Za-z0-9][A-Za-z0-9._-]*$", value):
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
            _check_rational(fx.get("value"), f"{fpath}/value",
                            {"linear"}, diags)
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
                _check_rational(item.get("in"), f"{ipath}/in",
                                time_units, diags)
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
                _check_rational(item.get("in"), f"{ipath}/in",
                                time_units, diags)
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
                                      f"{ipath}/note", "string (absent means no note)",
                                      item["note"],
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
    if not _check_fields(doc, "document",
                         ["schema_version", "profile_id", "otio_version",
                          "document_id", "clock", "definitions", "defaults",
                          "film"], ["title"], diags):
        return diags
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
        if not isinstance(sr, int) or isinstance(sr, bool) or sr <= 0:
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
        if not isinstance(rev, int) or isinstance(rev, bool) or rev <= 0:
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
            if _check_fields(member, mpath,
                             ["id", "locator", "digest"],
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
                                  ["audio", "picture"], fam,
                                  "name a frozen family"))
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
    return sorted(diags, key=lambda d: (d["path"], d["code"],
                                        json.dumps(d["actual"], sort_keys=True,
                                                   ensure_ascii=False)))


# ---------------------------------------------------------------------------
# Identity, references, time, capability stages (Sections 7, 6, 9)
# ---------------------------------------------------------------------------

def definition_key_diagnostics(doc):
    """Stage 2: unique (definition, revision) keys, checked first."""
    by_key = {}
    for i, defn in enumerate(doc.get("definitions") or []):
        by_key.setdefault((defn.get("id"), defn.get("revision")), []).append(i)
    diags = []
    for (def_id, revision), indexes in sorted(by_key.items(),
                                              key=lambda kv: (str(kv[0]), kv[1])):
        if len(indexes) < 2:
            continue
        bodies = [doc["definitions"][i] for i in indexes]
        identical = all(b == bodies[0] for b in bodies[1:])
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
    """Stage 3: DUPLICATE_ID scopes and conflicting defaults."""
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
    """Stage 4: one nested level; a use inside a body is too deep."""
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


def _to_frames(value, doc):
    amount = rat(value)
    if value["unit"] == "seconds":
        return amount * rat(doc["clock"]["fps"])
    if value["unit"] == "samples":
        return amount * rat(doc["clock"]["fps"]) / doc["clock"]["sample_rate"]
    return amount


def _to_native(value, doc, family):
    """Exact amount in the track native unit (frames or samples)."""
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


def _native_to_frames(amount, family, doc):
    if family == "audio":
        return amount * rat(doc["clock"]["fps"]) / doc["clock"]["sample_rate"]
    return amount


def time_diagnostics(doc):
    """Stage 5: INVALID_TIME before any division or rounding (6.2)."""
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
    """Stage 6: unsupported effects, reported separately (Sections 7, 9)."""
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


def diagnose(doc, exact_windows=None):
    """Run stages in frozen precedence (Section 7).

    Returns (blocking, capability, results): blocking diagnostics stop the
    pipeline at the first failing stage; capability diagnostics never
    block resolution; results is None when a blocking stage failed.
    """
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
    results = None if blocking else resolve(doc, exact_windows)
    return blocking, capability, results


# ---------------------------------------------------------------------------
# Positions, resolution, probes, PCM (Sections 6, 8)
# ---------------------------------------------------------------------------

def _quantise(amount):
    """Nearest integer, ties toward later time (Section 6.1)."""
    floor = amount.numerator // amount.denominator
    return floor + 1 if amount - floor >= Fraction(1, 2) else floor


def film_positions(doc, track_id):
    """[(item, start, end)] in track-native units, plus derived trailing gap."""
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
            doc_selections[key] = None  # conflicting records, never last wins
    return definitions, defaults, doc_selections


def _unresolved(placement, family, definition, code, source=None):
    return {"placement": placement, "family": family,
            "definition": definition, "revision": None, "member": None,
            "digest": None, "selection_source": source,
            "status": "unresolved", "code": code, "source_range": None}


def resolve(doc, exact_windows=None):
    """Resolver results per placement (Sections 8.2-8.4)."""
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
            chosen = None  # (definition, revision, member, source, pinrec)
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
            # Compose through the one definition level (Section 6.1).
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
            if exact_windows is not None:
                exact_windows[placement] = (src_start, src_end - src_start)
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


def resolved_map(doc):
    return {r["placement"]: r for r in resolve(doc)}


def range_of(result):
    start = int(result["source_range"]["start"]["num"])
    duration = int(result["source_range"]["duration"]["num"])
    return start, start + duration


def _placement_parts(doc, placement):
    _film, track_id, item_id = placement.split("/")
    return track_id, item_id


def source_at(result, doc, position):
    """Mapped source unit at an active native position (floor, 6.1)."""
    track_id, item_id = _placement_parts(doc, result["placement"])
    item = next(it for it in track_by_id(doc, track_id)["items"]
                if it["item_id"] == item_id)
    start = next(s for it, s, e in film_positions(doc, track_id)
                 if it.get("item_id") == item_id)
    src0 = rat(result["source_range"]["start"])
    mapped = src0 + (Fraction(position) - start) * rat(item["speed"])
    return mapped.numerator // mapped.denominator


def frame_probe(doc, frame):
    """(placement, source frame or None) on the picture track."""
    doc_id = doc["film"]["id"]
    for item, start, end in film_positions(doc, "picture"):
        if start <= frame < end:
            placement = f"{doc_id}/picture/{item['item_id']}"
            if item.get("kind") != "use":
                return placement, None
            res = resolved_map(doc)[placement]
            return placement, source_at(res, doc, frame)
    return None, None


def picture_pixel(doc, frame):
    """Plate-A synthetic pixel at a film frame; black in a picture gap."""
    _placement, source = frame_probe(doc, frame)
    if source is None:
        return (0, 0, 0)
    return (source + 1, 0, 0)


def expected_score_pcm():
    """Score S per Section 6.1: left = (n mod 257) - 128, right = -left."""
    out = []
    for n in range(288000):
        left = (n % 257) - 128
        out.append((left, -left))
    return out


def score_pcm(doc):
    """Full stereo PCM of the music track under the written rules.

    Composes the resolved score placement sample-for-sample (gain effects
    applied, gaps as silence). Fails loudly if the score does not resolve
    to member S, so a shifted-out-of-range score cannot pass silently.
    """
    results = resolved_map(doc)
    declared = int(_to_native(doc["film"]["duration"], doc, "audio"))
    out = [(0, 0)] * declared
    for track in doc["film"]["tracks"]:
        if track["family"] != "audio":
            continue
        for item, start, end in film_positions(doc, track["id"]):
            if item.get("kind") != "use":
                continue
            placement = placement_of(doc, track["id"], item["item_id"])
            res = results[placement]
            assert res["status"] == "resolved" and res["member"] == "S", res
            gain = Fraction(1)
            for fx in item.get("effects") or []:
                if fx.get("kind") == "gain" and fx.get("enabled"):
                    gain *= rat(fx["value"])
            src0 = rat(res["source_range"]["start"])
            speed = rat(item["speed"])
            for pos in range(int(start), int(end)):
                src = src0 + (Fraction(pos) - start) * speed
                n = src.numerator // src.denominator
                left = (n % 257) - 128
                out[pos] = (int(left * gain), int(-left * gain))
    return out


def output_placements(doc):
    """Resolved placements whose effective status is output (6.5)."""
    keep = set()
    for track in doc["film"]["tracks"]:
        track_status = track.get("status", "output")
        for item in track["items"]:
            if item.get("kind") != "use":
                continue
            if item.get("status", track_status) != "output":
                continue
            keep.add(placement_of(doc, track["id"], item["item_id"]))
    return {p for p in resolved_map(doc) if p in keep}


def before_document():
    """The Section 8.5 basis, derived by reversing Steps T and P."""
    doc = load_example()
    u1, u2 = pic_items(doc)
    u1.pop("pins", None)
    u2["duration"] = {"num": "72", "den": "1", "unit": "frames"}
    for rec in doc["defaults"]:
        if rec["definition"] == "cafe" and rec["family"] == "picture":
            rec["revision"], rec["member"] = 7, "A"
    return doc


def trimmed_document():
    """Basis plus Step T only: picture trim on A, pin/default untouched."""
    doc = before_document()
    pic_items(doc)[1]["duration"] = {"num": "60", "den": "1", "unit": "frames"}
    return doc


def op_target_diagnostic(doc, target):
    """Write addressing rule (Section 8.4): paths only, never names."""
    film_id = doc["film"]["id"]
    paths = {f"{film_id}/{t['id']}/{it['item_id']}"
             for t in doc["film"]["tracks"] for it in t["items"]
             if it.get("kind") == "use"}
    if "/" in target:
        if target in paths:
            return None
        return diag("operation", "MISSING_MEDIA", "target", sorted(paths),
                    target, "retarget to an existing placement")
    named = sorted({f"{film_id}/{t['id']}/{it['item_id']}"
                    for t in doc["film"]["tracks"] for it in t["items"]
                    if it.get("name") == target})
    return diag("operation", "AMBIGUOUS_TARGET", "target", named, target,
                "address the placement path, not the display name")


def trim_preview(doc, placement, duration, expected_duration):
    """Guarded trim preview (Section 12): dry-run, input untouched.

    Returns (status, changed_ids, proposed_or_diagnostic).
    """
    film_id, track_id, item_id = placement.split("/")
    tracks = doc["film"]["tracks"]
    track = next((t for t in tracks if t["id"] == track_id), None)
    item = None
    if film_id == doc["film"]["id"] and track is not None:
        item = next((it for it in track["items"]
                     if it["item_id"] == item_id and it["kind"] == "use"), None)
    if item is None:
        return "refused", [], diag("operation", "MISSING_MEDIA", "target",
                                    placement, placement,
                                    "retarget to an existing placement")
    if rat(item["duration"]) != expected_duration:
        ti = tracks.index(track)
        ii = track["items"].index(item)
        return "refused", [], diag(
            "operation", "STALE_BASIS", f"film/tracks[{ti}]/items[{ii}]/duration",
            {"num": str(expected_duration.numerator),
             "den": str(expected_duration.denominator), "unit": "frames"},
            item["duration"], "re-inspect and reissue the batch")
    proposed = copy.deepcopy(doc)
    p_item = next(it for it in track_by_id(proposed, track_id)["items"]
                  if it["item_id"] == item_id)
    unit = "frames" if track["family"] == "picture" else "samples"
    p_item["duration"] = {"num": str(duration), "den": "1", "unit": unit}
    changed = [placement]
    spans = {it["item_id"]: (s, e) for it, s, e in
             film_positions(proposed, track_id)}
    declared = _to_native(proposed["film"]["duration"], proposed,
                           track["family"])
    _start, end = spans[item_id]
    if end < declared:
        changed.append(f"{film_id}/{track_id}/gap/trailing")
    return "previewed", changed, proposed


def codes(diags):
    return [d["code"] for d in diags]


# ---------------------------------------------------------------------------
# The valid versioned example (Sections 1, 3, 4)
# ---------------------------------------------------------------------------

def test_example_is_valid_versioned_view():
    doc = load_example()
    assert doc["schema_version"] == 0
    assert doc["profile_id"] == PROFILE_ID
    assert doc["otio_version"] == OTIO_PIN
    assert doc["document_id"] == "doc/cafe-twice"
    assert doc["title"] == "Café twice"
    assert doc["film"]["id"] == "C0"
    blocking, capability, results = diagnose(doc)
    assert blocking == []
    assert capability == []
    assert results is not None and len(results) == 3
    assert [r["placement"] for r in results] == [
        "C0/picture/u1", "C0/picture/u2", "C0/music/score"]


def test_example_rational_wire_format_everywhere():
    doc = load_example()

    def walk(node):
        if isinstance(node, dict):
            if set(node) >= {"num", "den", "unit"}:
                assert set(node) == {"num", "den", "unit"}
                assert INT_STRING.match(node["num"]) and node["num"] != "-0"
                assert INT_STRING.match(node["den"]) and node["den"] != "0"
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(doc)


def test_example_versions_are_pinned_in_spec():
    spec = load_spec()
    assert f"OpenTimelineIO {OTIO_PIN}" in spec or f"`{OTIO_PIN}`" in spec
    for text in ("provisional.open-timeline/otio-profile@0",
                 "SerializableCollection.1", "Clip.2", "media_references",
                 "active_media_reference_key", "metadata.p",
                 "gap/trailing", "local-pin > local-selection",
                 "C0/picture/u2", "C0/music/score"):
        assert text in spec, text
    for text in ("plans/", "evidence/", "Clip.1", "sound/u1"):
        assert text not in spec, text


def test_wrong_schema_version_rejected():
    doc = load_example()
    doc["schema_version"] = 1
    blocking, _, results = diagnose(doc)
    assert codes(blocking) == ["INVALID_SCHEMA"]
    assert results is None


def test_wrong_otio_pin_rejected():
    doc = load_example()
    doc["otio_version"] = "0.17.0"
    assert codes(diagnose(doc)[0]) == ["INVALID_SCHEMA"]


def test_absolute_and_escaping_locators_rejected():
    for bad in ("/media/cafe-a.mov", "../cafe-a.mov", "media/../cafe-a.mov"):
        doc = load_example()
        doc["definitions"][0]["members"][0]["locator"] = bad
        assert "INVALID_SCHEMA" in codes(diagnose(doc)[0]), bad


def test_bad_rational_wire_rejected():
    doc = load_example()
    pic_items(doc)[0]["duration"] = {"num": "072", "den": "1",
                                     "unit": "frames"}
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    pic_items(doc)[0]["duration"] = {"num": "72", "den": "0",
                                     "unit": "frames"}
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])


def test_stray_field_and_null_note_rejected():
    doc = load_example()
    pic_items(doc)[1]["bogus"] = 1
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    pic_items(doc)[1]["note"] = None
    blocking = diagnose(doc)[0]
    assert "INVALID_SCHEMA" in codes(blocking)
    assert any(d["path"].endswith("/note") for d in blocking)


def test_identifiers_follow_grammar():
    doc = load_example()
    doc["film"]["id"] = "9C0"
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    doc["film"]["tracks"][0]["id"] = "Picture"
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    pic_items(doc)[0]["item_id"] = "U1"
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    doc["definitions"][0]["id"] = "9cafe"
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    # The frozen paths themselves agree with the grammar.
    for placement in ("C0/picture/u1", "C0/picture/u2", "C0/music/score"):
        film_id, track_id, item_id = placement.split("/")
        assert FILM_ID_RE.match(film_id)
        assert LOCAL_ID_RE.match(track_id)
        assert LOCAL_ID_RE.match(item_id)


def test_member_supplies_exactly_one_family_extent():
    doc = load_example()
    doc["definitions"][0]["members"][0]["samples"] = {
        "num": "192000", "den": "1", "unit": "samples"}
    doc["definitions"][0]["members"][0]["sample_rate"] = 48000
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    member = doc["definitions"][2]["members"][0]
    del member["samples"]
    member["frames"] = {"num": "144", "den": "1", "unit": "frames"}
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    del doc["definitions"][2]["members"][0]["sample_rate"]
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    doc["definitions"][0]["members"][0]["sample_rate"] = 48000
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])


# ---------------------------------------------------------------------------
# Duplicate (definition, revision) keys rejected before resolution (Sec. 7)
# ---------------------------------------------------------------------------

def test_identical_duplicate_definition_rejected_before_resolution():
    doc = load_example()
    doc["definitions"].append(copy.deepcopy(doc["definitions"][0]))
    # Even with an otherwise unresolvable reference, identity comes first.
    pic_items(doc)[1]["definition"] = "no-such-definition"
    blocking, _, results = diagnose(doc)
    assert results is None
    assert codes(blocking) == ["DEFINITION_CONFLICT"]
    only = blocking[0]
    assert only["kind"] == "identical_duplicate"
    assert only["paths"] == ["definitions[0]", "definitions[3]"]
    assert only["actual"] == {"definition": "cafe", "revision": 7, "count": 2}


def test_conflicting_duplicate_definition_rejected_before_resolution():
    doc = load_example()
    rival = copy.deepcopy(doc["definitions"][0])
    rival["members"][0]["locator"] = "media/cafe-rival.mov"
    doc["definitions"].append(rival)
    pic_items(doc)[0]["in"] = {"num": "-5", "den": "1", "unit": "frames"}
    blocking, _, results = diagnose(doc)
    assert results is None
    assert codes(blocking) == ["DEFINITION_CONFLICT"]
    assert blocking[0]["kind"] == "conflicting_duplicate"
    assert blocking[0]["paths"] == ["definitions[0]", "definitions[3]"]


def test_duplicate_definition_diagnostic_is_deterministic():
    doc = load_example()
    doc["definitions"].append(copy.deepcopy(doc["definitions"][1]))
    first = json.dumps(diagnose(copy.deepcopy(doc))[0], sort_keys=True,
                       ensure_ascii=False)
    second = json.dumps(diagnose(copy.deepcopy(doc))[0], sort_keys=True,
                        ensure_ascii=False)
    assert first == second
    parsed = json.loads(first)
    assert parsed[0]["kind"] == "identical_duplicate"
    assert parsed[0]["actual"]["revision"] == 8


def test_duplicate_definition_precedes_duplicate_id_and_time():
    doc = load_example()
    doc["definitions"].append(copy.deepcopy(doc["definitions"][0]))
    pic_items(doc)[1]["item_id"] = "u1"
    pic_items(doc)[1]["speed"] = {"num": "0", "den": "1",
                                  "unit": "multiplier"}
    blocking, _, results = diagnose(doc)
    assert results is None
    assert codes(blocking) == ["DEFINITION_CONFLICT"]


def test_duplicate_item_and_member_ids_rejected():
    doc = load_example()
    pic_items(doc)[1]["item_id"] = "u1"
    blocking, _, _ = diagnose(doc)
    assert codes(blocking) == ["DUPLICATE_ID"]
    doc = load_example()
    doc["definitions"][0]["members"].append(
        copy.deepcopy(doc["definitions"][0]["members"][0]))
    assert codes(diagnose(doc)[0]) == ["DUPLICATE_ID"]
    doc = load_example()
    doc["film"]["tracks"][1]["id"] = "picture"
    assert codes(diagnose(doc)[0]) == ["DUPLICATE_ID"]


def test_structure_precedes_definition_identity():
    doc = load_example()
    doc["schema_version"] = 9
    doc["definitions"].append(copy.deepcopy(doc["definitions"][0]))
    assert codes(diagnose(doc)[0]) == ["INVALID_SCHEMA"]


# ---------------------------------------------------------------------------
# Café twice traces: basis, Step T trim only, Step P pin/default (8.5)
# ---------------------------------------------------------------------------

def test_after_state_identities_and_sources():
    doc = load_example()
    results = resolved_map(doc)
    u1, u2 = results["C0/picture/u1"], results["C0/picture/u2"]
    assert (u1["definition"], u1["revision"], u1["member"]) == ("cafe", 7, "A")
    assert u1["selection_source"] == "local-pin"
    assert u1["digest"] == DIGEST_A
    assert range_of(u1) == (24, 96)
    assert u1["source_range"]["unit"] == "frames"
    assert (u2["definition"], u2["revision"], u2["member"]) == ("cafe", 8, "B")
    assert u2["selection_source"] == "family-default"
    assert u2["digest"] == DIGEST_B
    assert range_of(u2) == (24, 84)
    score = results["C0/music/score"]
    assert (score["definition"], score["revision"], score["member"]) == \
        ("score", 1, "S")
    assert score["family"] == "audio"
    assert score["selection_source"] == "family-default"
    assert score["digest"] == DIGEST_S
    assert range_of(score) == (0, 288000)
    assert score["source_range"]["unit"] == "samples"
    assert [r["placement"] for r in resolve(doc)] == [
        "C0/picture/u1", "C0/picture/u2", "C0/music/score"]
    assert not any(p.startswith("sound/") for p in results)


def test_before_state_identities_and_sources():
    doc = before_document()
    results = resolved_map(doc)
    for placement in ("C0/picture/u1", "C0/picture/u2"):
        res = results[placement]
        assert (res["revision"], res["member"]) == (7, "A")
        assert res["selection_source"] == "family-default"
        assert range_of(res) == (24, 96)
    assert range_of(results["C0/music/score"]) == (0, 288000)
    assert [it["item_id"] for it, _, _ in film_positions(doc, "picture")] == \
        ["u1", "u2"]
    assert [it["item_id"] for it, _, _ in film_positions(doc, "music")] == \
        ["score"]


def test_after_positions_and_derived_trailing_gap():
    doc = load_example()
    spans = [(it["item_id"], int(s), int(e))
             for it, s, e in film_positions(doc, "picture")]
    assert spans == [("u1", 0, 72), ("u2", 72, 132), ("gap/trailing", 132, 144)]
    music = [(it["item_id"], int(s), int(e))
             for it, s, e in film_positions(doc, "music")]
    assert music == [("score", 0, 288000)]


def test_frame_probes_after_trim():
    doc = trimmed_document()
    assert frame_probe(doc, 71) == ("C0/picture/u1", 95)
    assert frame_probe(doc, 72) == ("C0/picture/u2", 24)
    assert frame_probe(doc, 131) == ("C0/picture/u2", 83)
    assert frame_probe(doc, 132) == ("C0/picture/gap/trailing", None)
    assert frame_probe(doc, 143) == ("C0/picture/gap/trailing", None)
    final = load_example()
    assert frame_probe(final, 132) == ("C0/picture/gap/trailing", None)


def test_frame_probes_before_trim():
    doc = before_document()
    assert frame_probe(doc, 71) == ("C0/picture/u1", 95)
    assert frame_probe(doc, 72) == ("C0/picture/u2", 24)
    assert frame_probe(doc, 143) == ("C0/picture/u2", 95)


def test_plate_pixels_after_trim():
    doc = trimmed_document()
    assert picture_pixel(doc, 71) == (96, 0, 0)
    assert picture_pixel(doc, 72) == (25, 0, 0)
    assert picture_pixel(doc, 131) == (84, 0, 0)
    assert picture_pixel(doc, 132) == (0, 0, 0)
    assert picture_pixel(before_document(), 143) == (96, 0, 0)


def test_step_t_trim_only_leaves_music_and_pcm_unchanged():
    before, trimmed = before_document(), trimmed_document()
    assert pic_items(before)[1]["duration"] == \
        {"num": "72", "den": "1", "unit": "frames"}
    assert pic_items(trimmed)[1]["duration"] == \
        {"num": "60", "den": "1", "unit": "frames"}
    # Only u2 changes: u1 and the whole music track are deep-equal.
    assert pic_items(trimmed)[0] == pic_items(before)[0]
    assert track_by_id(trimmed, "music") == track_by_id(before, "music")
    assert trimmed["defaults"] == before["defaults"]
    assert resolved_map(trimmed)["C0/music/score"] == \
        resolved_map(before)["C0/music/score"]
    before_u2 = resolved_map(before)["C0/picture/u2"]
    trimmed_u2 = resolved_map(trimmed)["C0/picture/u2"]
    assert range_of(before_u2) == (24, 96)
    assert range_of(trimmed_u2) == (24, 84)
    assert (trimmed_u2["revision"], trimmed_u2["member"]) == (7, "A")
    # Full deterministic PCM is bit-identical, final 24,000 included.
    assert score_pcm(trimmed) == score_pcm(before) == expected_score_pcm()


def test_step_p_pin_and_default_separate_from_trim():
    trimmed, final = trimmed_document(), load_example()
    # Pin: u1 picture pin only; default: cafe picture only.
    assert pic_items(final)[0]["pins"] == [{
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "A", "digest": DIGEST_A}]
    assert "pins" not in pic_items(trimmed)[0]
    final_defaults = {(r["definition"], r["family"]): r for r in final["defaults"]}
    trimmed_defaults = {(r["definition"], r["family"]): r
                        for r in trimmed["defaults"]}
    assert final_defaults[("cafe", "picture")] == {
        "definition": "cafe", "family": "picture", "revision": 8, "member": "B"}
    assert trimmed_defaults[("cafe", "picture")]["revision"] == 7
    assert final_defaults[("score", "audio")] == \
        trimmed_defaults[("score", "audio")]
    assert set(final_defaults) == {("cafe", "picture"), ("score", "audio")}
    # Music track and PCM untouched by the pin/default step.
    assert track_by_id(final, "music") == track_by_id(trimmed, "music")
    assert resolved_map(final)["C0/music/score"] == \
        resolved_map(trimmed)["C0/music/score"]
    assert score_pcm(final) == score_pcm(trimmed) == expected_score_pcm()
    # Picture followers now split: pinned u1 stays A7, u2 follows B8.
    results = resolved_map(final)
    assert results["C0/picture/u1"]["selection_source"] == "local-pin"
    assert (results["C0/picture/u2"]["revision"],
            results["C0/picture/u2"]["member"]) == (8, "B")


def test_score_starts_at_zero_not_source_24():
    doc = load_example()
    item = score_item(doc)
    assert item["in"] == {"num": "0", "den": "1", "unit": "samples"}
    assert item["duration"] == {"num": "288000", "den": "1", "unit": "samples"}
    res = resolved_map(doc)["C0/music/score"]
    assert res["source_range"]["start"] == \
        {"num": "0", "den": "1", "unit": "samples"}
    for use in pic_items(doc):
        assert use["in"] == {"num": "24", "den": "1", "unit": "frames"}


def test_score_pcm_full_deterministic_content():
    pcm = score_pcm(load_example())
    expected = expected_score_pcm()
    assert len(pcm) == 288000
    assert pcm == expected
    assert pcm[0] == (-128, 128)
    assert pcm[256] == (128, -128)
    assert pcm[257] == (-128, 128)
    # Final 24,000 stereo samples: present, exact, and non-silent.
    assert pcm[264000:] == expected[264000:]
    assert len(pcm[264000:]) == 24000
    assert pcm[264000] == (-67, 67)
    assert pcm[287999] == (31, -31)
    assert any(left != 0 for left, _right in pcm[264000:])


def test_shifted_shortened_or_muted_score_fails_despite_same_count():
    expected = expected_score_pcm()
    final_pcm = score_pcm(load_example())

    shifted = load_example()
    item = score_item(shifted)
    item["in"] = {"num": "2000", "den": "1", "unit": "samples"}
    item["duration"] = {"num": "286000", "den": "1", "unit": "samples"}
    assert diagnose(shifted)[0] == []
    assert range_of(resolved_map(shifted)["C0/music/score"]) == (2000, 288000)
    pcm = score_pcm(shifted)
    assert len(pcm) == 288000
    assert pcm != expected and pcm != final_pcm
    assert pcm[-2000:] == [(0, 0)] * 2000

    at24 = load_example()
    item = score_item(at24)
    item["in"] = {"num": "24", "den": "1", "unit": "frames"}
    item["duration"] = {"num": "120", "den": "1", "unit": "frames"}
    assert range_of(resolved_map(at24)["C0/music/score"]) == (48000, 288000)
    assert score_pcm(at24) != expected

    shortened = load_example()
    score_item(shortened)["duration"] = \
        {"num": "264000", "den": "1", "unit": "samples"}
    pcm = score_pcm(shortened)
    assert len(pcm) == 288000
    assert pcm[:264000] == expected[:264000]
    assert pcm[264000:] == [(0, 0)] * 24000
    assert pcm != expected and pcm != final_pcm

    muted = load_example()
    score_item(muted)["effects"][0]["value"] = \
        {"num": "0", "den": "1", "unit": "linear"}
    pcm = score_pcm(muted)
    assert len(pcm) == 288000
    assert pcm == [(0, 0)] * 288000
    assert pcm != expected and pcm != final_pcm


def test_trace_numbers_present_in_spec():
    spec = load_spec()
    for text in ("[24,96)", "[24,84)", "[72,132)", "[132,144)",
                 "288,000", "24,000", "two visits", "vendor.extra",
                 "C0/music/score", "288000", "(84, 0, 0)"):
        assert text in spec, text


def test_note_and_extensions_only_on_u2_and_verbatim():
    doc = load_example()
    u1, u2 = pic_items(doc)
    assert "note" not in u1 and "extensions" not in u1
    assert "note" not in score_item(doc)
    assert "extensions" not in score_item(doc)
    assert u2["note"] == "two visits"
    extra = u2["extensions"]["vendor.extra"]
    assert extra == {"k": [0, False, "é"]}
    assert type(extra["k"][0]) is int
    assert type(extra["k"][1]) is bool
    # JSON round-trip preserves the extension verbatim (Section 10.2).
    again = json.loads(json.dumps(doc, ensure_ascii=False))
    assert pic_items(again)[1]["extensions"]["vendor.extra"] == extra
    for state in (before_document(), trimmed_document()):
        assert pic_items(state)[1]["extensions"]["vendor.extra"] == extra
        assert pic_items(state)[1]["note"] == "two visits"


def test_extension_key_must_be_namespaced():
    doc = load_example()
    pic_items(doc)[1]["extensions"] = {"duration": 5}
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    pic_items(doc)[1]["extensions"] = {"vendor.extra": [1, 2]}
    assert diagnose(doc)[0] == []


def test_authored_interior_gap_shifts_picture_only():
    doc = before_document()
    pic_items(doc)[1]["duration"] = {"num": "60", "den": "1", "unit": "frames"}
    track_by_id(doc, "picture")["items"].insert(1, {
        "item_id": "g1", "kind": "gap",
        "duration": {"num": "12", "den": "1", "unit": "frames"}})
    spans = [(it["item_id"], int(s), int(e))
             for it, s, e in film_positions(doc, "picture")]
    assert spans == [("u1", 0, 72), ("g1", 72, 84), ("u2", 84, 144)]
    assert frame_probe(doc, 75) == ("C0/picture/g1", None)
    assert frame_probe(doc, 84) == ("C0/picture/u2", 24)
    music = [(it["item_id"], int(s), int(e))
             for it, s, e in film_positions(doc, "music")]
    assert music == [("score", 0, 288000)]
    assert score_pcm(doc) == expected_score_pcm()


# ---------------------------------------------------------------------------
# Resolver precedence, failures, no fall-through, no clamping (Sec. 8)
# ---------------------------------------------------------------------------

def _extra_member(doc, revision_index, member_id="C"):
    doc["definitions"][revision_index]["members"].append({
        "id": member_id, "locator": f"media/cafe-{member_id.lower()}.mov",
        "digest": "sha256:" + "0" * 63 + "1",
        "frames": {"num": "96", "den": "1", "unit": "frames"}})


def test_local_selection_beats_family_default():
    doc = before_document()
    _extra_member(doc, 0)
    pic_items(doc)[1]["selections"] = [{"family": "picture", "member": "C"}]
    res = resolved_map(doc)["C0/picture/u2"]
    assert (res["member"], res["revision"]) == ("C", 7)
    assert res["selection_source"] == "local-selection"


def test_local_pin_beats_everything():
    doc = load_example()
    pic_items(doc)[1]["pins"] = [{
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "A", "digest": DIGEST_A}]
    res = resolved_map(doc)["C0/picture/u2"]
    assert (res["member"], res["revision"]) == ("A", 7)
    assert res["selection_source"] == "local-pin"
    assert range_of(res) == (24, 84)


def test_composition_selection_beats_document_selection_member():
    doc = before_document()
    _extra_member(doc, 1)
    doc["definitions"][1]["selections"] = [{"family": "picture",
                                            "member": "C"}]
    doc["film"]["selections"] = [{"family": "picture", "definition": "cafe",
                                  "revision": 8, "member": "B"}]
    res = resolved_map(doc)["C0/picture/u2"]
    assert (res["member"], res["revision"]) == ("C", 8)
    assert res["selection_source"] == "composition-selection"


def test_document_selection_beats_family_default():
    doc = before_document()
    doc["film"]["selections"] = [{"family": "picture", "definition": "cafe",
                                  "revision": 8, "member": "B"}]
    res = resolved_map(doc)["C0/picture/u2"]
    assert (res["member"], res["revision"]) == ("B", 8)
    assert res["selection_source"] == "document-selection"


def test_failure_never_falls_through_to_default():
    doc = load_example()
    pic_items(doc)[1]["pins"] = [{
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "ZZZ"}]
    res = resolved_map(doc)["C0/picture/u2"]
    assert res["status"] == "unresolved"
    assert res["code"] == "UNRESOLVED"
    assert res["member"] is None and res["source_range"] is None


def test_conflicting_pins_refused_whole():
    doc = load_example()
    pic_items(doc)[0]["pins"].append({
        "family": "picture", "definition": "cafe", "revision": 8,
        "member": "B"})
    res = resolved_map(doc)["C0/picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "CONFLICTING_SELECTION"


def test_pins_differing_only_by_digest_claim_conflict():
    # Same member, different digest claim: cannot silently agree (8.2.1).
    doc = load_example()
    pic_items(doc)[0]["pins"].append({
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "A", "digest": DIGEST_B})
    res = resolved_map(doc)["C0/picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "CONFLICTING_SELECTION"
    doc = load_example()
    pic_items(doc)[0]["pins"].append({
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "A"})
    res = resolved_map(doc)["C0/picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "CONFLICTING_SELECTION"


def test_conflicting_defaults_refused_at_identity_stage():
    doc = load_example()
    doc["defaults"].append({"definition": "cafe", "family": "picture",
                            "revision": 7, "member": "A"})
    blocking, _, results = diagnose(doc)
    assert codes(blocking) == ["CONFLICTING_SELECTION"]
    assert results is None


def test_missing_digest_claim_stays_unresolved_but_parses():
    doc = load_example()
    pic_items(doc)[0]["pins"][0]["digest"] = None
    blocking, _, results = diagnose(doc)
    assert blocking == []
    res = {r["placement"]: r for r in results}["C0/picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "MISSING_DIGEST"
    assert res["member"] is None and res["digest"] is None


def test_digest_mismatch_refused_without_fall_forward():
    doc = load_example()
    pic_items(doc)[0]["pins"][0]["digest"] = DIGEST_B
    res = resolved_map(doc)["C0/picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "DIGEST_MISMATCH"


def test_range_exceeds_member_never_clamped():
    doc = load_example()
    pic_items(doc)[1]["duration"] = {"num": "80", "den": "1",
                                     "unit": "frames"}
    res = resolved_map(doc)["C0/picture/u2"]
    assert res["status"] == "unresolved"
    assert res["code"] == "RANGE_EXCEEDS_MEMBER"
    assert res["source_range"] is None


def test_no_selection_is_unresolved_not_guessed():
    doc = before_document()
    doc["defaults"] = [r for r in doc["defaults"]
                       if not (r["definition"] == "cafe"
                               and r["family"] == "picture")]
    res = resolved_map(doc)["C0/picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "UNRESOLVED"
    # The score default is a separate record and still resolves.
    assert resolved_map(doc)["C0/music/score"]["status"] == "resolved"


def test_wrong_family_member_never_resolves():
    doc = load_example()
    score_item(doc)["pins"] = [{
        "family": "audio", "definition": "cafe", "revision": 7,
        "member": "A", "digest": DIGEST_A}]
    res = resolved_map(doc)["C0/music/score"]
    assert res["status"] == "unresolved"
    assert res["code"] == "UNRESOLVED"
    assert res["member"] is None and res["source_range"] is None


def test_pin_family_must_match_owning_track():
    doc = load_example()
    pic_items(doc)[1]["pins"] = [{
        "family": "audio", "definition": "score", "revision": 1,
        "member": "S"}]
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])


def test_trim_offset_speed_gain_and_note_select_nothing():
    doc = load_example()
    stripped = copy.deepcopy(doc)
    pic_items(stripped)[1].pop("note")
    assert resolved_map(stripped)["C0/picture/u2"] == \
        resolved_map(doc)["C0/picture/u2"]
    stripped2 = copy.deepcopy(doc)
    score_item(stripped2).pop("effects")
    assert resolved_map(stripped2)["C0/music/score"] == \
        resolved_map(doc)["C0/music/score"]
    assert score_pcm(stripped2) == score_pcm(doc)


def test_draft_status_never_insulates_identity():
    doc = before_document()
    pic_items(doc)[1]["status"] = "draft"
    res = resolved_map(doc)["C0/picture/u2"]
    assert res["status"] == "resolved" and res["member"] == "A"
    outputs = output_placements(doc)
    assert "C0/picture/u2" not in outputs
    assert "C0/picture/u1" in outputs
    assert "C0/music/score" in outputs
    assert score_pcm(doc) == expected_score_pcm()


# ---------------------------------------------------------------------------
# Time, nesting, effects, names, operations (Sections 6, 9, 12)
# ---------------------------------------------------------------------------

def test_nonpositive_speed_and_negative_duration_are_invalid_time():
    doc = load_example()
    pic_items(doc)[0]["speed"] = {"num": "0", "den": "1",
                                  "unit": "multiplier"}
    blocking, _, results = diagnose(doc)
    assert codes(blocking) == ["INVALID_TIME"]
    assert results is None
    doc = load_example()
    pic_items(doc)[0]["duration"] = {"num": "-1", "den": "1",
                                     "unit": "frames"}
    assert codes(diagnose(doc)[0]) == ["INVALID_TIME"]


def test_reversed_bound_rejected_regardless_of_hold_extension():
    doc = load_example()
    pic_items(doc)[0]["in"] = {"num": "-24", "den": "1", "unit": "frames"}
    pic_items(doc)[0]["extensions"] = {"vendor.hold": 1}
    assert codes(diagnose(doc)[0]) == ["INVALID_TIME"]
    assert "INVALID_TIME" in load_spec()


def test_items_exceeding_declared_duration_are_invalid_time():
    doc = before_document()
    pic_items(doc)[1]["duration"] = {"num": "80", "den": "1",
                                     "unit": "frames"}
    assert codes(diagnose(doc)[0]) == ["INVALID_TIME"]


def test_nested_use_inside_body_is_too_deep():
    doc = load_example()
    doc["definitions"][0]["body"]["items"][0] = {
        "item_id": "c1", "kind": "use", "definition": "cafe",
        "in": {"num": "0", "den": "1", "unit": "frames"},
        "duration": {"num": "96", "den": "1", "unit": "frames"},
        "speed": {"num": "1", "den": "1", "unit": "multiplier"}}
    blocking, _, results = diagnose(doc)
    assert codes(blocking) == ["NESTING_TOO_DEEP"]
    assert results is None


def test_unknown_effect_is_capability_only_and_preserved():
    doc = load_example()
    score_item(doc)["effects"][0]["kind"] = "blur"
    blocking, capability, results = diagnose(doc)
    assert blocking == []
    assert codes(capability) == ["UNSUPPORTED_EFFECT"]
    res = {r["placement"]: r for r in results}["C0/music/score"]
    assert res["status"] == "resolved" and res["member"] == "S"
    assert score_item(doc)["effects"][0]["kind"] == "blur"


def test_gain_effect_does_not_change_resolution_or_samples():
    doc = load_example()
    fx = score_item(doc)["effects"][0]
    assert fx == {"id": "gain-score", "kind": "gain", "family": "audio",
                  "value": {"num": "1", "den": "1", "unit": "linear"},
                  "enabled": True}
    assert diagnose(doc)[1] == []
    assert score_pcm(doc) == expected_score_pcm()


def test_name_query_returns_both_uses():
    doc = load_example()
    named = [it["item_id"] for it in pic_items(doc)
             if it.get("name") == "Café"]
    assert named == ["u1", "u2"]
    assert "name" not in score_item(doc)
    results = resolved_map(doc)
    assert [range_of(results[f"C0/picture/{i}"]) for i in named] == \
        [(24, 96), (24, 84)]


def test_name_only_write_is_ambiguous_target():
    doc = load_example()
    d = op_target_diagnostic(doc, "Café")
    assert d["code"] == "AMBIGUOUS_TARGET"
    assert d["expected"] == ["C0/picture/u1", "C0/picture/u2"]
    assert op_target_diagnostic(doc, "C0/picture/u1") is None
    assert op_target_diagnostic(doc, "C0/music/score") is None
    assert op_target_diagnostic(doc, "C0/picture/u9")["code"] == "MISSING_MEDIA"


def test_stale_basis_shape_frozen_in_spec():
    spec = load_spec()
    for text in ("STALE_BASIS", "operation_index", "changed_ids",
                 "refuses the whole batch", "trim_use", "set_pin",
                 "set_default", "expected_duration", "C0/picture/u2",
                 "C0/picture/gap/trailing"):
        assert text in spec, text
    doc = load_example()
    actual = pic_items(doc)[1]["duration"]
    expected = {"num": "72", "den": "1", "unit": "frames"}
    assert actual != expected  # trim guard would stale-report at 72 now
    assert actual == {"num": "60", "den": "1", "unit": "frames"}
    request, response = [json.loads(block) for block in
                         re.findall(r"```json\n(.*?)\n```", spec.split("## 12. ")[1], re.S)]
    assert request["basis"] == response["basis"] == {
        "document_id": doc["document_id"], "basis_id": doc["film"]["id"]}
    op, = request["operations"]
    assert op["op"] == "trim_use" and op["target"] == "C0/picture/u2"
    assert op["duration"] == actual and op["expected_duration"] == expected
    status, changed, diagnostic = trim_preview(
        doc, op["target"], rat(op["duration"]), rat(op["expected_duration"]))
    assert request["expected_reads"] == [{"path": diagnostic["path"], "value": expected}]
    assert response["status"] == status == "refused"
    assert response["results"] == [{"id": op["id"], "status": status,
                                    "changed_ids": changed,
                                    "diagnostics": [dict(diagnostic, operation_index=0)]}]


def test_trim_preview_accepted_and_scoped_to_picture():
    before = before_document()
    snapshot = copy.deepcopy(before)
    status, changed, proposed = trim_preview(before, "C0/picture/u2", 60, 72)
    assert status == "previewed"
    assert changed == ["C0/picture/u2", "C0/picture/gap/trailing"]
    assert before == snapshot  # preview leaves the input untouched
    spans = {it["item_id"]: (int(s), int(e)) for it, s, e in
             film_positions(proposed, "picture")}
    assert spans["u2"] == (72, 132)
    assert spans["gap/trailing"] == (132, 144)
    assert track_by_id(proposed, "music") == track_by_id(before, "music")
    assert score_pcm(proposed) == expected_score_pcm()
    # Stale expectation and missing target refuse the whole preview.
    status, changed, refused = trim_preview(before, "C0/picture/u2", 60, 60)
    assert status == "refused" and changed == []
    assert refused["code"] == "STALE_BASIS"
    status, changed, refused = trim_preview(before, "C0/picture/u9", 60, 72)
    assert status == "refused" and changed == []
    assert refused["code"] == "MISSING_MEDIA"


# ---------------------------------------------------------------------------
# OTIO 0.18.1 Clip.2 mapping reversibility (Section 5.2)
# ---------------------------------------------------------------------------

def _binary64(exact):
    try:
        projected = float(exact)  # Fraction rounds once, nearest, ties to even.
    except OverflowError as exc:
        raise ValueError("INVALID_TIME") from exc
    if not math.isfinite(projected) or (exact and not projected):
        raise ValueError("INVALID_TIME")
    return projected


def _otio_range(doc, start, duration):
    rate = _binary64(rat(doc["clock"]["fps"]))

    def time(frames):
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate,
                "value": _binary64(frames)}

    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(start),
            "duration": time(duration)}


def _otio_reference(doc, key, member):
    definition, revision, _ = key
    if member is None:
        return {"OTIO_SCHEMA": "MissingReference.1", "metadata": {}, "name": "",
                "available_range": None, "available_image_bounds": None}
    data = dict(member, definition=definition, revision=revision)
    data["member_id"] = data.pop("id")
    extent = member["samples"] if "samples" in member else member["frames"]
    return {"OTIO_SCHEMA": "ExternalReference.1", "name": "",
            "target_url": data.pop("locator"), "available_image_bounds": None,
            "available_range": _otio_range(doc, 0, _to_frames(extent, doc)),
            "metadata": {"p": data}}


def _otio_item(schema, name, data=None, **fields):
    return {"OTIO_SCHEMA": schema, "name": name, "source_range": None,
            "effects": [], "markers": [], "enabled": True, "color": None,
            "metadata": {} if data is None else {"p": data}, **fields}


def _otio_clip(doc, item, members, key, window=None):
    """Duplicate the exact consumed window, never the rounded resolver report."""
    ref = _otio_reference(doc, key, members.get(key))
    active = key[2]
    if ref["OTIO_SCHEMA"] == "MissingReference.1":
        active = "DEFAULT_MEDIA"
        window = 0, _to_frames(item["duration"], doc)
    elif window is None:  # body clip
        window = (_to_frames(item["in"], doc),
                  _to_frames(item["duration"], doc) * rat(item["speed"]))
    return _otio_item("Clip.2", item.get("name", item["item_id"]), item,
                      source_range=_otio_range(doc, *window),
                      media_references={active: ref}, active_media_reference_key=active)


def _otio_profile(doc):
    """Expected Section 5 tree, built only from the editable facts."""
    doc = copy.deepcopy(doc)
    windows = {}
    blocking, _, resolved = diagnose(doc, windows)
    if blocking:
        raise ValueError(blocking[0]["code"])
    members = {(d["id"], d["revision"], m["id"]): m
               for d in doc["definitions"] for m in d["members"]}
    results = {r["placement"]: r for r in resolved}

    def track(items, family, data=None, pair=None):
        children = []
        for item in items:
            if item["kind"] == "gap":
                gap = dict(item, derived=item.get("derived", False))
                if gap["derived"]:
                    del gap["duration"]
                span = _otio_range(doc, 0, _to_frames(item["duration"], doc))
                children.append(_otio_item("Gap.1", item["item_id"], gap,
                                           source_range=span))
            elif pair:
                children.append(_otio_clip(doc, item, members, (*pair, item["member"])))
            else:
                path = placement_of(doc, data["track_id"], item["item_id"])
                result = results[path]
                key = result["definition"], result["revision"], result["member"]
                window = tuple(_native_to_frames(x, family, doc)
                               for x in windows[path]) if path in windows else None
                children.append(_otio_clip(doc, item, members, key, window))
        return _otio_item("Track.1", data["track_id"] if data else "", data,
                          kind="Video" if family == "picture" else "Audio",
                          children=children)

    tracks = []
    for original in doc["film"]["tracks"]:
        data = dict(original)
        del data["items"]
        data["track_id"] = data.pop("id")
        items = [item for item, _, _ in film_positions(doc, data["track_id"])]
        tracks.append(track(items, data["family"], data))
    film = doc.pop("film")
    del film["tracks"]
    film["film_id"] = film.pop("id")
    film["defaults"] = doc.pop("defaults")
    timeline = {"OTIO_SCHEMA": "Timeline.1", "name": film["film_id"],
                "metadata": {"p": film}, "global_start_time": None,
                "tracks": _otio_item("Stack.1", "tracks", children=tracks)}
    children = [timeline]
    for defn in doc.pop("definitions"):
        pair = defn.pop("id"), defn["revision"]
        defn["definition"] = pair[0]
        family = _member_family(defn["members"][0])
        body = track(defn.pop("body")["items"], family, pair=pair)
        children.append(_otio_item("Stack.1", f"{pair[0]}@{pair[1]}", defn,
                                   children=[body]))
    return {"OTIO_SCHEMA": "SerializableCollection.1", "metadata": {"p": doc},
            "name": doc.get("title", doc["document_id"]), "children": children}


def _checked_view(profile):
    """Recover test metadata and refuse inconsistent native duplicates."""
    def metadata(node):
        return copy.deepcopy(node["metadata"]["p"])

    def items(track):
        result = []
        for child in track["children"]:
            item = metadata(child)
            if not item.pop("derived", False):
                result.append(item)
        return result

    timeline, *stacks = profile["children"]
    doc, film = metadata(profile), metadata(timeline)
    doc.update(film=film, defaults=film.pop("defaults"), definitions=[])
    film.update(id=film.pop("film_id"), tracks=[])
    for node in timeline["tracks"]["children"]:
        track = metadata(node)
        track.update(id=track.pop("track_id"), items=items(node))
        film["tracks"].append(track)
    for stack in stacks:
        defn = metadata(stack)
        defn.update(id=defn.pop("definition"), body={"items": items(stack["children"][0])})
        doc["definitions"].append(defn)
    if not _matches_projection(profile, _otio_profile(doc)):
        raise ValueError("INVALID_SCHEMA")
    return doc


def _matches_projection(actual, expected):
    # Native numeric literals like 24 and 24.0 denote the same binary64.
    # Metadata remains opaque and type-sensitive.
    if isinstance(expected, float):
        try:
            return type(actual) in (int, float) and float(actual).hex() == expected.hex()
        except OverflowError:
            return False
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _matches_projection(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _matches_projection(a, b) for a, b in zip(actual, expected))
    return actual == expected


def _assert_refused(function, value, code):
    try:
        function(value)
    except ValueError as exc:
        assert str(exc) == code
    else:
        raise AssertionError(f"expected {code}")


def _film_tracks(profile):
    return profile["children"][0]["tracks"]["children"]


def test_otio_clip2_mapping_is_reversible_for_every_view_field():
    spec = load_spec()
    for text in ("Clip.2", "media_references", "active_media_reference_key",
                 "ExternalReference.1", "Track.1", "cafe@7", "score@1",
                 "never mirrored", "speaker/track"):
        assert text in spec, text
    doc = load_example()
    profile = _otio_profile(doc)
    assert _checked_view(json.loads(json.dumps(profile))) == doc
    results = resolved_map(doc)
    for track, native in zip(doc["film"]["tracks"], _film_tracks(profile), strict=True):
        assert native["name"] == track["id"]
        assert native["metadata"]["p"]["family"] == track["family"]
        assert (native["kind"] == "Video") == (track["family"] == "picture")
        for item, clip in zip(track["items"], native["children"]):
            res = results[placement_of(doc, track["id"], item["item_id"])]
            assert clip["OTIO_SCHEMA"] == "Clip.2"
            assert set(clip["media_references"]) == {res["member"]}
            assert clip["active_media_reference_key"] == res["member"]
            assert "media_reference" not in clip
            ref = clip["media_references"][res["member"]]
            assert ref["OTIO_SCHEMA"] == "ExternalReference.1"
            assert clip["name"] == item.get("name", item["item_id"])
            assert clip["metadata"]["p"] == item  # includes every optional key
            assert clip["source_range"]["start_time"]["rate"] == 24.0
    picture, music = _film_tracks(profile)
    first = picture["children"][0]
    assert first["source_range"] == {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": 24.0},
        "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": 72.0}}
    score = music["children"][0]
    assert score["source_range"] == score["media_references"]["S"]["available_range"] == {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": 0.0},
        "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": 144.0}}
    for defn, stack in zip(doc["definitions"], profile["children"][1:], strict=True):
        assert stack["name"] == f"{defn['id']}@{defn['revision']}"
        assert stack["name"] in spec
        clip_item = defn["body"]["items"][0]
        clip = stack["children"][0]["children"][0]
        assert clip["OTIO_SCHEMA"] == "Clip.2"
        assert clip["active_media_reference_key"] == clip_item["member"]
        assert clip["metadata"]["p"] == clip_item


def test_otio_pin_and_default_preserve_music_and_optional_data():
    basis, trimmed, final = map(_otio_profile, (before_document(), trimmed_document(),
                                               load_example()))
    assert _film_tracks(basis)[1] == _film_tracks(trimmed)[1] == _film_tracks(final)[1]
    for profile, keys in ((basis, ["A", "A"]), (trimmed, ["A", "A"]), (final, ["A", "B"])):
        clips = _film_tracks(profile)[0]["children"]
        assert [c["active_media_reference_key"] for c in clips[:2]] == keys
        assert clips[1]["metadata"]["p"]["extensions"] == {"vendor.extra": {"k": [0, False, "é"]}}
    doc = load_example()
    del doc["title"]
    doc["film"].update(extensions={"vendor.flag": [None, False, 0, "", []]}, selections=[])
    pic_items(doc)[0].update(name="", status="output", note="", effects=[], selections=[])
    score_item(doc)["name"] = "score"  # same native name as the absent fallback
    track_by_id(doc, "music").update(status="output", extensions={})
    doc["definitions"][0].update(selections=[], extensions={})
    _extra_member(doc, 0)  # unused member, still catalogued
    profile = _otio_profile(doc)
    assert profile["name"] == doc["document_id"]
    assert profile["children"][0]["metadata"]["p"]["extensions"] == doc["film"]["extensions"]
    assert profile["children"][1]["metadata"]["p"]["members"] == doc["definitions"][0]["members"]
    assert json.dumps(_checked_view(profile), sort_keys=True) == json.dumps(doc, sort_keys=True)


def test_otio_reference_is_scoped_to_definition_revision_and_member():
    doc = load_example()
    revision = doc["definitions"][1]
    revision["members"][0]["id"] = revision["body"]["items"][0]["member"] = "A"
    doc["defaults"][0]["member"] = "A"
    profile = _otio_profile(doc)
    first, second, _ = _film_tracks(profile)[0]["children"]
    for clip, stack, rev, digest in ((first, profile["children"][1], 7, DIGEST_A),
                                     (second, profile["children"][2], 8, DIGEST_B)):
        ref = clip["media_references"]["A"]
        assert ref["metadata"]["p"]["revision"] == rev
        assert ref["metadata"]["p"]["digest"] == digest
        assert ref["target_url"] == ("media/cafe-a.mov" if rev == 7 else "media/cafe-b.mov")
        body_clip = stack["children"][0]["children"][0]
        assert ref == body_clip["media_references"]["A"]
    assert _checked_view(profile) == doc
    second["media_references"] = first["media_references"]
    _assert_refused(_checked_view, profile, "INVALID_SCHEMA")


def test_otio_missing_selection_and_missing_target_preserve_unresolved_uses():
    doc = load_example()
    doc["defaults"].pop(0)
    pic_items(doc)[0]["pins"][0]["member"] = "absent"
    profile = _otio_profile(doc)
    picture, music = _film_tracks(profile)
    for clip, length in zip(picture["children"][:2], (72, 60)):
        assert clip["active_media_reference_key"] == "DEFAULT_MEDIA"
        ref = clip["media_references"]["DEFAULT_MEDIA"]
        assert ref["OTIO_SCHEMA"] == "MissingReference.1"
        assert "target_url" not in ref and ref["available_range"] is None
        assert clip["source_range"]["duration"]["value"] == length
    assert music == _film_tracks(_otio_profile(load_example()))[1]
    assert _checked_view(profile) == doc
    assert [r["status"] for r in resolve(doc)] == ["unresolved", "unresolved", "resolved"]
    doc["film"]["selections"] = [
        {"definition": "cafe", "family": "picture", "revision": 7, "member": "A"},
        {"definition": "cafe", "family": "picture", "revision": 8, "member": "B"}]
    assert resolve(doc)[1]["code"] == "CONFLICTING_SELECTION"
    assert _checked_view(_otio_profile(doc)) == doc


def test_otio_fractional_rate_and_sample_reject_one_ulp_native_changes():
    for rate, samples, native_rate, native_frames in (
            ((24000, 1001), 288000, 23.976023976023978, 143.85614385614386),
            ((24, 1), 1, 24.0, 0.0005)):
        doc = load_example()
        doc["clock"]["fps"].update(num=str(rate[0]), den=str(rate[1]))
        score_item(doc)["duration"]["num"] = str(samples)
        profile = json.loads(json.dumps(_otio_profile(doc)))
        score = _film_tracks(profile)[1]["children"][0]
        timing = score["source_range"]["duration"]
        available = score["media_references"]["S"]["available_range"]["duration"]
        assert timing == {"OTIO_SCHEMA": "RationalTime.1", "rate": native_rate,
                          "value": native_frames}
        assert available["rate"] == native_rate
        assert available["value"] == (143.85614385614386 if samples > 1 else 144.0)
        reopened = _checked_view(profile)
        assert reopened == doc
        assert rat(reopened["clock"]["fps"]) == Fraction(*rate)
        exact = _to_frames(score_item(reopened)["duration"], reopened)
        assert exact == Fraction(samples, 48000) * Fraction(*rate)
        assert exact != Fraction(native_frames)
        for obj, key in ((timing, "rate"), (timing, "value"), (available, "rate"),
                         (available, "value")):
            original = obj[key]
            obj[key] = math.nextafter(original, math.inf)
            _assert_refused(_checked_view, profile, "INVALID_SCHEMA")
            obj[key] = original


def test_otio_projection_uses_exact_two_level_speed_before_rounding():
    doc = load_example()
    use = pic_items(doc)[0]
    use["speed"]["den"] = "2"
    body = doc["definitions"][0]["body"]["items"][0]
    body["speed"]["den"] = "5"
    profile = _otio_profile(doc)
    first = _film_tracks(profile)[0]["children"][0]
    assert first["source_range"]["start_time"]["value"] == 4.8
    assert first["source_range"]["duration"]["value"] == 7.2
    assert range_of(resolve(doc)[0]) == (5, 12)
    assert film_positions(_checked_view(profile), "picture")[1][1] == 72
    assert _binary64(Fraction(2**53 + 1, 2**53)) == 1.0
    for amount in (Fraction(10**400), Fraction(1, 10**400)):
        _assert_refused(_binary64, amount, "INVALID_TIME")
    doc["clock"]["fps"]["num"] = "0"
    _assert_refused(_otio_profile, doc, "INVALID_TIME")


# ---------------------------------------------------------------------------
# Spec completeness: catalogues and capability table (Sections 11, 13)
# ---------------------------------------------------------------------------

EXPECTED_CODES = {
    "INVALID_SCHEMA", "DEFINITION_CONFLICT", "DUPLICATE_ID",
    "CONFLICTING_SELECTION", "REFERENCE_CYCLE", "NESTING_TOO_DEEP",
    "INVALID_TIME", "UNSUPPORTED_EFFECT", "UNSUPPORTED_PRODUCER",
    "UNSUPPORTED_SEEK", "MISSING_DIGEST", "DIGEST_MISMATCH", "UNRESOLVED",
    "RANGE_EXCEEDS_MEMBER", "STALE_BASIS", "INVALID_RANGE",
    "MISSING_MEDIA", "AMBIGUOUS_TARGET", "PRESERVATION_REQUIRED",
    "EXECUTION_DENIED",
}


def test_diagnostic_code_catalogue_matches_spec():
    spec = load_spec()
    section = spec.split("### 11.2 Code catalogue")[1].split("## 12.")[0]
    found = set(re.findall(r"`([A-Z_]+)`", section))
    table_codes = {line.split("`")[1] for line in section.splitlines()
                   if line.startswith("| `")}
    assert table_codes == EXPECTED_CODES
    assert found == EXPECTED_CODES


def test_capability_table_and_freeze_boundaries_in_spec():
    spec = load_spec()
    assert "## 13. Capability table" in spec
    for text in ("**Reader**", "**Editor**", "**Validator**", "**Renderer**",
                 "supported", "export-only", "refused", "unclaimed",
                 "requires-convention", "PRESERVATION_REQUIRED",
                 "stock OTIO", "never labelled editable or lossless"):
        assert text in spec, text


def test_error_precedence_listed_in_spec():
    spec = load_spec()
    for text in ("1. **Structure**", "2. **Definition identity**",
                 "3. **Local identity**", "4. **References**",
                 "5. **Time**", "6. **Capability**", "7. **Resolution**",
                 "identical_duplicate", "conflicting_duplicate"):
        assert text in spec, text
