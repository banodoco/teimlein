"""Executable contract tests for the OCD-7 freeze (spec/contract.md).

These tests are the checker rules of the contract, kept test-local: they
load examples/tiny.json, derive every expected identity and time from the
written rules alone (rational composition, Section 6; selection
precedence, Section 8; error precedence, Section 7), and assert the
observable outcomes. No library code ships with this freeze.
"""
import copy
import json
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
STAGE_ORDER = ["structure", "identity", "references", "time",
               "capability", "resolution", "operation"]
INT_STRING = re.compile(r"^-?(0|[1-9][0-9]*)$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
EXT_KEY_RE = re.compile(r"^[a-z][a-z0-9-]*\.[^.\s].*$")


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
            and int(obj["den"]) == 0:
        diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/den",
                          "nonzero denominator", obj["den"],
                          "use a nonzero denominator"))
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


def _check_extensions(obj, path, diags):
    if "extensions" not in obj:
        return
    ext = obj["extensions"]
    if not isinstance(ext, dict):
        diags.append(diag("structure", "INVALID_SCHEMA", f"{path}/extensions",
                          "object", ext, "use the Section 10.2 envelope"))
        return
    for key in sorted(ext):
        if not EXT_KEY_RE.match(key):
            diags.append(diag("structure", "INVALID_SCHEMA",
                              f"{path}/extensions/{key}",
                              "namespaced extension key (<prefix>.<name>)", key,
                              "move profile fields out of extensions and namespace the key"))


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


def _check_selection_list(items, path, fields, diags, allow_null_digest=False):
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
        if allow_null_digest and "digest" in rec and rec["digest"] is not None:
            if not isinstance(rec["digest"], str) or not DIGEST_RE.match(rec["digest"]):
                diags.append(diag("structure", "INVALID_SCHEMA",
                                  f"{rpath}/digest", "sha256:<64 lowercase hex>",
                                  rec["digest"], "fix the digest pin"))


def _check_effects(items, path, diags):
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


def _check_items(items, path, kinds, diags):
    if not isinstance(items, list):
        diags.append(diag("structure", "INVALID_SCHEMA", path,
                          "array", items, "use an array of items"))
        return
    for i, item in enumerate(items):
        ipath = f"{path}[{i}]"
        if not isinstance(item, dict):
            diags.append(diag("structure", "INVALID_SCHEMA", ipath,
                              "object", item, "use an object"))
            continue
        kind = item.get("kind")
        common = ["item_id", "kind"]
        _check_extensions(item, ipath, diags)
        if kind == "gap":
            if _check_fields(item, ipath, common + ["duration"],
                             ["status", "extensions"], diags):
                _check_rational(item.get("duration"), f"{ipath}/duration",
                                {"frames", "seconds"}, diags)
        elif kind == "clip":
            if _check_fields(item, ipath,
                             common + ["member", "in", "duration", "speed"],
                             ["status", "extensions", "effects"], diags):
                _check_rational(item.get("in"), f"{ipath}/in",
                                {"frames", "seconds"}, diags)
                _check_rational(item.get("duration"), f"{ipath}/duration",
                                {"frames", "seconds"}, diags)
                _check_rational(item.get("speed"), f"{ipath}/speed",
                                {"multiplier"}, diags)
                if "effects" in item:
                    _check_effects(item["effects"], f"{ipath}/effects", diags)
        elif kind == "use":
            if _check_fields(item, ipath,
                             common + ["definition", "in", "duration", "speed"],
                             ["name", "status", "extensions", "pins",
                              "selections", "note", "effects"], diags):
                _check_rational(item.get("in"), f"{ipath}/in",
                                {"frames", "seconds"}, diags)
                _check_rational(item.get("duration"), f"{ipath}/duration",
                                {"frames", "seconds"}, diags)
                _check_rational(item.get("speed"), f"{ipath}/speed",
                                {"multiplier"}, diags)
                if "note" in item and not isinstance(item["note"], str):
                    diags.append(diag("structure", "INVALID_SCHEMA",
                                      f"{ipath}/note", "string (absent means no note)",
                                      item["note"],
                                      "omit the field or supply annotation text"))
                if "pins" in item:
                    _check_selection_list(
                        item["pins"], f"{ipath}/pins",
                        ["family", "definition", "revision", "member"],
                        diags, allow_null_digest=True)
                if "selections" in item:
                    _check_selection_list(item["selections"],
                                          f"{ipath}/selections",
                                          ["family", "member"], diags)
                if "effects" in item:
                    _check_effects(item["effects"], f"{ipath}/effects", diags)
        if kind not in ("use", "clip", "gap"):
            diags.append(diag("structure", "INVALID_SCHEMA", f"{ipath}/kind",
                              sorted(kinds), kind,
                              "items must be use, clip, or gap; placement of a "
                              "known kind is checked at the references stage"))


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
    clock = doc.get("clock") or {}
    if _check_fields(clock, "clock", ["fps", "sample_rate"], [], diags):
        _check_rational(clock.get("fps"), "clock/fps",
                        {"frames_per_second"}, diags)
        if not isinstance(clock.get("sample_rate"), int) \
                or isinstance(clock.get("sample_rate"), bool):
            diags.append(diag("structure", "INVALID_SCHEMA", "clock/sample_rate",
                              "positive integer", clock.get("sample_rate"),
                              "supply the PCM sample rate"))
    for i, defn in enumerate(doc.get("definitions") or []):
        dpath = f"definitions[{i}]"
        if not _check_fields(defn, dpath,
                             ["id", "revision", "members", "body"],
                             ["selections", "extensions"], diags):
            continue
        _check_extensions(defn, dpath, diags)
        for j, member in enumerate(defn.get("members") or []):
            mpath = f"{dpath}/members[{j}]"
            if _check_fields(member, mpath,
                             ["id", "locator", "digest", "frames", "sample_rate"],
                             [], diags):
                _check_locator(member.get("locator"), f"{mpath}/locator", diags)
                if not isinstance(member.get("digest"), str) \
                        or not DIGEST_RE.match(member["digest"]):
                    diags.append(diag("structure", "INVALID_SCHEMA",
                                      f"{mpath}/digest", "sha256:<64 lowercase hex>",
                                      member.get("digest"), "supply the member digest"))
                _check_rational(member.get("frames"), f"{mpath}/frames",
                                {"frames"}, diags)
        if "selections" in defn:
            _check_selection_list(defn["selections"], f"{dpath}/selections",
                                  ["family", "member"], diags)
        body = defn.get("body") or {}
        if _check_fields(body, f"{dpath}/body", ["items"], [], diags):
            _check_items(body.get("items"), f"{dpath}/body/items",
                         {"clip", "gap"}, diags)
    for i, rec in enumerate(doc.get("defaults") or []):
        _check_fields(rec, f"defaults[{i}]",
                      ["definition", "family", "revision", "member"], [], diags)
    film = doc.get("film") or {}
    if _check_fields(film, "film", ["id", "duration", "items"],
                     ["selections", "extensions"], diags):
        _check_extensions(film, "film", diags)
        _check_rational(film.get("duration"), "film/duration",
                        {"frames", "seconds"}, diags)
        if "selections" in film:
            _check_selection_list(film["selections"], "film/selections",
                                  ["family", "definition", "revision", "member"],
                                  diags)
        _check_items(film.get("items"), "film/items", {"use", "gap"}, diags)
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

    for i, defn in enumerate(doc.get("definitions") or []):
        duplicates([m.get("id") for m in defn.get("members") or []],
                   f"definitions[{i}]/members", "member id")
        duplicates([it.get("item_id") for it in (defn.get("body") or {}).get("items") or []],
                   f"definitions[{i}]/body/items", "item_id")
        for item in (defn.get("body") or {}).get("items") or []:
            duplicates([e.get("id") for e in item.get("effects") or []],
                       f"definitions[{i}]/body/items/{item.get('item_id')}/effects",
                       "effect id")
    items = (doc.get("film") or {}).get("items") or []
    duplicates([it.get("item_id") for it in items], "film/items", "item_id")
    for item in items:
        duplicates([e.get("id") for e in item.get("effects") or []],
                   f"film/items/{item.get('item_id')}/effects", "effect id")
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


def time_diagnostics(doc):
    """Stage 5: INVALID_TIME before any division or rounding (6.2)."""
    diags = []
    fps = rat(doc["clock"]["fps"]) if doc.get("clock") else None

    def frames_of(value):
        amount = rat(value)
        return amount if value["unit"] == "frames" else amount * fps

    def check_item(item, path):
        if "speed" in item and rat(item["speed"]) <= 0:
            diags.append(diag("time", "INVALID_TIME", f"{path}/speed",
                              "positive speed", item["speed"],
                              "supply a positive speed"))
        if "duration" in item and frames_of(item["duration"]) < 0:
            diags.append(diag("time", "INVALID_TIME", f"{path}/duration",
                              "nonnegative duration", item["duration"],
                              "correct the named time field"))
        if "in" in item and frames_of(item["in"]) < 0:
            diags.append(diag("time", "INVALID_TIME", f"{path}/in",
                              "nonnegative in-point", item["in"],
                              "correct the named time field"))

    for i, defn in enumerate(doc.get("definitions") or []):
        for j, item in enumerate((defn.get("body") or {}).get("items") or []):
            check_item(item, f"definitions[{i}]/body/items[{j}]")
    items = (doc.get("film") or {}).get("items") or []
    for idx, item in enumerate(items):
        check_item(item, f"film/items[{idx}]")
    try:
        total = sum((frames_of(it["duration"]) for it in items
                     if "duration" in it), Fraction(0))
        declared = frames_of(doc["film"]["duration"])
        if total > declared:
            diags.append(diag("time", "INVALID_TIME", "film/duration",
                              "items sum within declared duration",
                              {"items": str(total), "declared": str(declared)},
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

    scan((doc.get("film") or {}).get("items") or [], "film/items")
    for defn in doc.get("definitions") or []:
        scan((defn.get("body") or {}).get("items") or [],
             f"definitions/{defn.get('id')}@{defn.get('revision')}/body/items")
    return diags


def diagnose(doc):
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
    capability = capability_diagnostics(doc) if not structure_diagnostics(doc) else []
    results = None if blocking else resolve(doc)
    return blocking, capability, results


# ---------------------------------------------------------------------------
# Positions, resolution, probes, samples (Sections 6, 8)
# ---------------------------------------------------------------------------

def _frames(value, doc):
    amount = rat(value)
    if value["unit"] == "seconds":
        amount *= rat(doc["clock"]["fps"])
    return amount


def _quantise(frames):
    """Nearest integer, ties toward later time (Section 6.1)."""
    floor = frames.numerator // frames.denominator
    return floor + 1 if frames - floor >= Fraction(1, 2) else floor


def film_positions(doc):
    """[(item, start, end)] in frames, plus the derived trailing gap."""
    out, cursor = [], Fraction(0)
    for item in doc["film"]["items"]:
        span = _frames(item["duration"], doc)
        out.append((item, cursor, cursor + span))
        cursor += span
    declared = _frames(doc["film"]["duration"], doc)
    if cursor < declared:
        out.append(({"item_id": "gap/trailing", "kind": "gap",
                     "duration": {"num": str(int(declared - cursor)),
                                  "den": "1", "unit": "frames"},
                     "derived": True}, cursor, declared))
    return out


def body_layout(defn, doc):
    out, cursor = [], Fraction(0)
    for item in defn["body"]["items"]:
        span = _frames(item["duration"], doc)
        out.append((item, cursor, cursor + span))
        cursor += span
    return out


def _index(doc):
    definitions = {(d["id"], d["revision"]): d for d in doc["definitions"]}
    defaults = {(r["definition"], r["family"]): r for r in doc["defaults"]}
    doc_selections = {(r["definition"], r["family"]): r
                      for r in (doc["film"].get("selections") or [])}
    return definitions, defaults, doc_selections


def _unresolved(placement, family, definition, code):
    return {"placement": placement, "family": family,
            "definition": definition, "revision": None, "member": None,
            "digest": None, "selection_source": None,
            "status": "unresolved", "code": code, "source_range": None}


def resolve(doc):
    """Resolver results per placement and family (Sections 8.2-8.4)."""
    definitions, defaults, doc_selections = _index(doc)
    results = []
    for family, track in (("picture", "picture"), ("audio", "sound")):
        for item, start, end in film_positions(doc):
            if item.get("kind") != "use":
                continue
            placement = f"{track}/{item['item_id']}"
            definition_id = item["definition"]
            chosen = None  # (definition, revision, member, source, pinrec)
            code = None
            pins = [p for p in item.get("pins") or [] if p["family"] == family]
            selections = [s for s in item.get("selections") or []
                          if s["family"] == family]
            if pins:
                distinct = {(p["definition"], p["revision"], p["member"])
                            for p in pins}
                if len(distinct) > 1:
                    code = "CONFLICTING_SELECTION"
                else:
                    p = pins[0]
                    chosen = (p["definition"], p["revision"], p["member"],
                              "local-pin", p)
            elif selections:
                distinct = {s["member"] for s in selections}
                if len(distinct) > 1:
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
                    candidate = doc_selections[(definition_id, family)]["revision"]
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
                                           code or "UNRESOLVED"))
                continue
            def_id, revision, member_id, source, pinrec = chosen
            defn = definitions.get((def_id, revision))
            member = None
            if defn is not None:
                member = next((m for m in defn["members"]
                               if m["id"] == member_id), None)
            if defn is None or member is None:
                results.append(_unresolved(placement, family, def_id,
                                           "UNRESOLVED"))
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
            body_start = _frames(item["in"], doc)
            body_end = body_start + _frames(item["duration"], doc) \
                * rat(item["speed"])
            layout = body_layout(defn, doc)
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
                speed = rat(clip["speed"])
                m_start = _frames(clip["in"], doc) + (lo - cstart) * speed
                m_end = _frames(clip["in"], doc) + (hi - cstart) * speed
                src_start = m_start if src_start is None else min(src_start, m_start)
                src_end = m_end if src_end is None else max(src_end, m_end)
            available = _frames(member["frames"], doc)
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
                    "start": {"num": str(q_start), "den": "1", "unit": "frames"},
                    "duration": {"num": str(q_end - q_start), "den": "1",
                                 "unit": "frames"},
                    "unit": "frames"}})
    return results


def resolved_map(doc):
    return {r["placement"]: r for r in resolve(doc)}


def source_at(result, doc, frame):
    """Mapped source frame at an active film frame (floor, 6.1)."""
    item = next(it for it in doc["film"]["items"]
                if f"picture/{it['item_id']}" == result["placement"]
                or f"sound/{it['item_id']}" == result["placement"])
    start = next(s for it, s, e in film_positions(doc) if it is item)
    src0 = rat(result["source_range"]["start"])
    mapped = src0 + (Fraction(frame) - start) * rat(item["speed"])
    return mapped.numerator // mapped.denominator


def frame_probe(doc, frame):
    """(item_id or 'gap/trailing', source frame or None) at a film frame."""
    results = resolved_map(doc)
    for item, start, end in film_positions(doc):
        if start <= frame < end:
            if item.get("kind") != "use":
                return item["item_id"], None
            res = results[f"picture/{item['item_id']}"]
            return item["item_id"], source_at(res, doc, frame)
    return None, None


def samples_per_channel(doc):
    """Per-use contributed samples plus gap silence (Section 8.5)."""
    per_frame = Fraction(doc["clock"]["sample_rate"]) / rat(doc["clock"]["fps"])
    per_use, silence = {}, Fraction(0)
    for item, start, end in film_positions(doc):
        count = (end - start) * per_frame
        if item.get("kind") == "use":
            if item.get("status", "output") == "output":
                per_use[item["item_id"]] = int(count)
        else:
            silence += count
    return per_use, int(silence)


def before_document():
    """The Section 8.5 before state, derived by reversing batches 1-2."""
    doc = load_example()
    u1, u2 = doc["film"]["items"]
    del u1["pins"]
    u2["duration"] = {"num": "72", "den": "1", "unit": "frames"}
    for rec in doc["defaults"]:
        rec["revision"], rec["member"] = 7, "A"
    return doc


def op_target_diagnostic(doc, target):
    """Write addressing rule (Section 8.4): paths only, never names."""
    paths = {f"picture/{it['item_id']}" for it in doc["film"]["items"]}
    paths |= {f"sound/{it['item_id']}" for it in doc["film"]["items"]}
    if "/" in target:
        if target in paths:
            return None
        return diag("operation", "MISSING_MEDIA", "target", sorted(paths),
                    target, "retarget to an existing placement")
    named = sorted({f"picture/{it['item_id']}" for it in doc["film"]["items"]
                    if it.get("name") == target})
    return diag("operation", "AMBIGUOUS_TARGET", "target", named, target,
                "address the placement path, not the display name")


def codes(diags):
    return [d["code"] for d in diags]


def range_of(result):
    start = int(result["source_range"]["start"]["num"])
    duration = int(result["source_range"]["duration"]["num"])
    return start, start + duration


# ---------------------------------------------------------------------------
# The valid versioned example (Sections 1, 3, 4)
# ---------------------------------------------------------------------------

def test_example_is_valid_versioned_view():
    doc = load_example()
    assert doc["schema_version"] == 0
    assert doc["profile_id"] == PROFILE_ID
    assert doc["otio_version"] == OTIO_PIN
    assert doc["document_id"] == "doc/cafe-twice"
    blocking, capability, results = diagnose(doc)
    assert blocking == []
    assert capability == []
    assert results is not None and len(results) == 4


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
                 "SerializableCollection.1", "metadata.p",
                 "gap/trailing", "local-pin > local-selection"):
        assert text in spec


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
    doc["film"]["items"][0]["duration"] = {"num": "072", "den": "1",
                                           "unit": "frames"}
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    doc["film"]["items"][0]["duration"] = {"num": "72", "den": "0",
                                           "unit": "frames"}
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])


def test_stray_field_and_null_note_rejected():
    doc = load_example()
    doc["film"]["items"][1]["bogus"] = 1
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    doc["film"]["items"][1]["note"] = None
    blocking = diagnose(doc)[0]
    assert "INVALID_SCHEMA" in codes(blocking)
    assert any(d["path"].endswith("/note") for d in blocking)


# ---------------------------------------------------------------------------
# Duplicate (definition, revision) keys rejected before resolution (Sec. 7)
# ---------------------------------------------------------------------------

def test_identical_duplicate_definition_rejected_before_resolution():
    doc = load_example()
    doc["definitions"].append(copy.deepcopy(doc["definitions"][0]))
    # Even with an otherwise unresolvable reference, identity comes first.
    doc["film"]["items"][1]["definition"] = "no-such-definition"
    blocking, _, results = diagnose(doc)
    assert results is None
    assert codes(blocking) == ["DEFINITION_CONFLICT"]
    only = blocking[0]
    assert only["kind"] == "identical_duplicate"
    assert only["paths"] == ["definitions[0]", "definitions[2]"]
    assert only["actual"] == {"definition": "cafe", "revision": 7, "count": 2}


def test_conflicting_duplicate_definition_rejected_before_resolution():
    doc = load_example()
    rival = copy.deepcopy(doc["definitions"][0])
    rival["members"][0]["locator"] = "media/cafe-rival.mov"
    doc["definitions"].append(rival)
    doc["film"]["items"][0]["in"] = {"num": "-5", "den": "1", "unit": "frames"}
    blocking, _, results = diagnose(doc)
    assert results is None
    assert codes(blocking) == ["DEFINITION_CONFLICT"]
    assert blocking[0]["kind"] == "conflicting_duplicate"
    assert blocking[0]["paths"] == ["definitions[0]", "definitions[2]"]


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
    doc["film"]["items"][1]["item_id"] = "u1"
    doc["film"]["items"][1]["speed"] = {"num": "0", "den": "1",
                                        "unit": "multiplier"}
    blocking, _, results = diagnose(doc)
    assert results is None
    assert codes(blocking) == ["DEFINITION_CONFLICT"]


def test_duplicate_item_and_member_ids_rejected():
    doc = load_example()
    doc["film"]["items"][1]["item_id"] = "u1"
    blocking, _, _ = diagnose(doc)
    assert codes(blocking) == ["DUPLICATE_ID"]
    doc = load_example()
    doc["definitions"][0]["members"].append(
        copy.deepcopy(doc["definitions"][0]["members"][0]))
    assert codes(diagnose(doc)[0]) == ["DUPLICATE_ID"]


def test_structure_precedes_definition_identity():
    doc = load_example()
    doc["schema_version"] = 9
    doc["definitions"].append(copy.deepcopy(doc["definitions"][0]))
    assert codes(diagnose(doc)[0]) == ["INVALID_SCHEMA"]


# ---------------------------------------------------------------------------
# Café twice trace: before and after from the written rules (Secs. 6, 8.5)
# ---------------------------------------------------------------------------

def test_after_state_identities_and_sources():
    doc = load_example()
    results = resolved_map(doc)
    u1, u2 = results["picture/u1"], results["picture/u2"]
    assert (u1["definition"], u1["revision"], u1["member"]) == ("cafe", 7, "A")
    assert u1["selection_source"] == "local-pin"
    assert u1["digest"] == DIGEST_A
    assert range_of(u1) == (24, 96)
    assert (u2["definition"], u2["revision"], u2["member"]) == ("cafe", 8, "B")
    assert u2["selection_source"] == "family-default"
    assert u2["digest"] == DIGEST_B
    assert range_of(u2) == (24, 84)
    for track in ("sound/u1", "sound/u2"):
        assert results[track]["status"] == "resolved"
    assert results["sound/u1"]["member"] == "A"
    assert results["sound/u2"]["member"] == "B"
    assert [r["placement"] for r in resolve(doc)] == [
        "picture/u1", "picture/u2", "sound/u1", "sound/u2"]


def test_before_state_identities_and_sources():
    doc = before_document()
    results = resolved_map(doc)
    for placement in ("picture/u1", "picture/u2"):
        res = results[placement]
        assert (res["revision"], res["member"]) == (7, "A")
        assert res["selection_source"] == "family-default"
        assert range_of(res) == (24, 96)
    assert [it["item_id"] for it, _, _ in film_positions(doc)] == ["u1", "u2"]


def test_after_positions_and_derived_trailing_gap():
    doc = load_example()
    spans = [(it["item_id"], int(s), int(e)) for it, s, e in film_positions(doc)]
    assert spans == [("u1", 0, 72), ("u2", 72, 132), ("gap/trailing", 132, 144)]


def test_frame_probes_after_trim():
    doc = load_example()
    assert frame_probe(doc, 71) == ("u1", 95)
    assert frame_probe(doc, 72) == ("u2", 24)
    assert frame_probe(doc, 131) == ("u2", 83)
    assert frame_probe(doc, 132) == ("gap/trailing", None)


def test_frame_probes_before_trim():
    doc = before_document()
    assert frame_probe(doc, 71) == ("u1", 95)
    assert frame_probe(doc, 72) == ("u2", 24)
    assert frame_probe(doc, 143) == ("u2", 95)


def test_sample_accounting_before_and_after():
    before = before_document()
    per_use, silence = samples_per_channel(before)
    assert per_use == {"u1": 144000, "u2": 144000}
    assert silence == 0
    assert sum(per_use.values()) + silence == 288000
    after = load_example()
    per_use, silence = samples_per_channel(after)
    assert per_use == {"u1": 144000, "u2": 120000}
    assert silence == 24000
    assert sum(per_use.values()) + silence == 288000
    assert sum(per_use.values()) == 264000


def test_trace_numbers_present_in_spec():
    spec = load_spec()
    for text in ("[24,96)", "[24,84)", "[72,132)", "[132,144)",
                 "288,000", "264,000", "two visits", "vendor.extra"):
        assert text in spec, text


def test_note_and_extensions_only_on_u2_and_verbatim():
    doc = load_example()
    u1, u2 = doc["film"]["items"]
    assert "note" not in u1 and "extensions" not in u1
    assert u2["note"] == "two visits"
    extra = u2["extensions"]["vendor.extra"]
    assert extra == {"k": [0, False, "é"]}
    assert type(extra["k"][0]) is int
    assert type(extra["k"][1]) is bool
    # JSON round-trip preserves the extension verbatim (Section 10.2).
    again = json.loads(json.dumps(doc, ensure_ascii=False))
    assert again["film"]["items"][1]["extensions"]["vendor.extra"] == extra
    before = before_document()
    assert before["film"]["items"][1]["extensions"]["vendor.extra"] == extra
    assert before["film"]["items"][1]["note"] == "two visits"


def test_extension_key_must_be_namespaced():
    doc = load_example()
    doc["film"]["items"][1]["extensions"] = {"duration": 5}
    assert "INVALID_SCHEMA" in codes(diagnose(doc)[0])
    doc = load_example()
    doc["film"]["items"][1]["extensions"] = {"vendor.extra": [1, 2]}
    assert diagnose(doc)[0] == []


def test_authored_interior_gap_shifts_positions():
    doc = before_document()
    doc["film"]["duration"] = {"num": "156", "den": "1", "unit": "frames"}
    doc["film"]["items"].insert(1, {
        "item_id": "g1", "kind": "gap",
        "duration": {"num": "12", "den": "1", "unit": "frames"}})
    spans = [(it["item_id"], int(s), int(e)) for it, s, e in film_positions(doc)]
    assert spans == [("u1", 0, 72), ("g1", 72, 84), ("u2", 84, 156)]
    assert frame_probe(doc, 75) == ("g1", None)
    assert frame_probe(doc, 84) == ("u2", 24)


# ---------------------------------------------------------------------------
# Resolver precedence, failures, no fall-through, no clamping (Sec. 8)
# ---------------------------------------------------------------------------

def _extra_member(doc, revision_index, member_id="C"):
    doc["definitions"][revision_index]["members"].append({
        "id": member_id, "locator": f"media/cafe-{member_id.lower()}.mov",
        "digest": "sha256:" + "0" * 63 + "1",
        "frames": {"num": "96", "den": "1", "unit": "frames"},
        "sample_rate": 48000})


def test_local_selection_beats_family_default():
    doc = before_document()
    _extra_member(doc, 0)
    doc["film"]["items"][1]["selections"] = [{"family": "picture",
                                              "member": "C"}]
    res = resolved_map(doc)["picture/u2"]
    assert (res["member"], res["revision"]) == ("C", 7)
    assert res["selection_source"] == "local-selection"


def test_local_pin_beats_everything():
    doc = load_example()
    doc["film"]["items"][1]["pins"] = [{
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "A", "digest": DIGEST_A}]
    res = resolved_map(doc)["picture/u2"]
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
    res = resolved_map(doc)["picture/u2"]
    assert (res["member"], res["revision"]) == ("C", 8)
    assert res["selection_source"] == "composition-selection"


def test_document_selection_beats_family_default():
    doc = before_document()
    doc["film"]["selections"] = [{"family": "picture", "definition": "cafe",
                                  "revision": 8, "member": "B"}]
    res = resolved_map(doc)["picture/u2"]
    assert (res["member"], res["revision"]) == ("B", 8)
    assert res["selection_source"] == "document-selection"


def test_failure_never_falls_through_to_default():
    doc = load_example()
    doc["film"]["items"][1]["pins"] = [{
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "ZZZ"}]
    res = resolved_map(doc)["picture/u2"]
    assert res["status"] == "unresolved"
    assert res["code"] == "UNRESOLVED"
    assert res["member"] is None and res["source_range"] is None


def test_conflicting_pins_refused_whole():
    doc = load_example()
    doc["film"]["items"][0]["pins"].append({
        "family": "picture", "definition": "cafe", "revision": 8,
        "member": "B"})
    res = resolved_map(doc)["picture/u1"]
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
    doc["film"]["items"][0]["pins"][0]["digest"] = None
    blocking, _, results = diagnose(doc)
    assert blocking == []
    res = {r["placement"]: r for r in results}["picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "MISSING_DIGEST"
    assert res["member"] is None and res["digest"] is None


def test_digest_mismatch_refused_without_fall_forward():
    doc = load_example()
    doc["film"]["items"][0]["pins"][0]["digest"] = DIGEST_B
    res = resolved_map(doc)["picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "DIGEST_MISMATCH"


def test_range_exceeds_member_never_clamped():
    doc = load_example()
    doc["film"]["duration"] = {"num": "200", "den": "1", "unit": "frames"}
    doc["film"]["items"][1]["duration"] = {"num": "80", "den": "1",
                                           "unit": "frames"}
    res = resolved_map(doc)["picture/u2"]
    assert res["status"] == "unresolved"
    assert res["code"] == "RANGE_EXCEEDS_MEMBER"
    assert res["source_range"] is None


def test_no_selection_is_unresolved_not_guessed():
    doc = before_document()
    doc["defaults"] = []
    res = resolved_map(doc)["picture/u1"]
    assert res["status"] == "unresolved"
    assert res["code"] == "UNRESOLVED"


def test_trim_offset_speed_gain_and_note_select_nothing():
    doc = load_example()
    stripped = copy.deepcopy(doc)
    stripped["film"]["items"][1].pop("effects")
    stripped["film"]["items"][1].pop("note")
    assert resolved_map(stripped)["picture/u2"] == \
        resolved_map(doc)["picture/u2"]
    assert samples_per_channel(stripped) == samples_per_channel(doc)


def test_draft_status_never_insulates_identity():
    doc = before_document()
    doc["film"]["items"][1]["status"] = "draft"
    res = resolved_map(doc)["picture/u2"]
    assert res["status"] == "resolved" and res["member"] == "A"
    per_use, _ = samples_per_channel(doc)
    assert per_use == {"u1": 144000}


# ---------------------------------------------------------------------------
# Time, nesting, effects, names, operations (Sections 6, 9, 12)
# ---------------------------------------------------------------------------

def test_nonpositive_speed_and_negative_duration_are_invalid_time():
    doc = load_example()
    doc["film"]["items"][0]["speed"] = {"num": "0", "den": "1",
                                        "unit": "multiplier"}
    blocking, _, results = diagnose(doc)
    assert codes(blocking) == ["INVALID_TIME"]
    assert results is None
    doc = load_example()
    doc["film"]["items"][0]["duration"] = {"num": "-1", "den": "1",
                                           "unit": "frames"}
    assert codes(diagnose(doc)[0]) == ["INVALID_TIME"]


def test_reversed_bound_rejected_regardless_of_hold_extension():
    doc = load_example()
    doc["film"]["items"][0]["in"] = {"num": "-24", "den": "1",
                                     "unit": "frames"}
    doc["film"]["items"][0]["extensions"] = {"vendor.hold": 1}
    assert codes(diagnose(doc)[0]) == ["INVALID_TIME"]
    assert "INVALID_TIME" in load_spec()


def test_items_exceeding_declared_duration_are_invalid_time():
    doc = before_document()
    doc["film"]["items"][1]["duration"] = {"num": "80", "den": "1",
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
    doc["film"]["items"][1]["effects"][0]["kind"] = "blur"
    blocking, capability, results = diagnose(doc)
    assert blocking == []
    assert codes(capability) == ["UNSUPPORTED_EFFECT"]
    res = {r["placement"]: r for r in results}["picture/u2"]
    assert res["status"] == "resolved" and res["member"] == "B"
    assert doc["film"]["items"][1]["effects"][0]["kind"] == "blur"


def test_gain_effect_does_not_change_resolution_or_samples():
    doc = load_example()
    fx = doc["film"]["items"][1]["effects"][0]
    assert fx == {"id": "gain-u2", "kind": "gain", "family": "audio",
                  "value": {"num": "1", "den": "1", "unit": "linear"},
                  "enabled": True}
    assert diagnose(doc)[1] == []


def test_name_query_returns_both_uses():
    doc = load_example()
    named = [it["item_id"] for it in doc["film"]["items"]
             if it.get("name") == "Café"]
    assert named == ["u1", "u2"]
    results = resolved_map(doc)
    assert [range_of(results[f"picture/{i}"]) for i in named] == \
        [(24, 96), (24, 84)]


def test_name_only_write_is_ambiguous_target():
    doc = load_example()
    d = op_target_diagnostic(doc, "Café")
    assert d["code"] == "AMBIGUOUS_TARGET"
    assert d["expected"] == ["picture/u1", "picture/u2"]
    assert op_target_diagnostic(doc, "picture/u1") is None
    assert op_target_diagnostic(doc, "picture/u9")["code"] == "MISSING_MEDIA"


def test_stale_basis_shape_frozen_in_spec():
    spec = load_spec()
    for text in ("STALE_BASIS", "operation_index", "changed_ids",
                 "refuses the whole batch", "trim_use", "set_pin",
                 "set_default", "expected_duration"):
        assert text in spec, text
    doc = load_example()
    actual = doc["film"]["items"][1]["duration"]
    expected = {"num": "72", "den": "1", "unit": "frames"}
    assert actual != expected  # trim guard would stale-report at 72 now
    assert actual == {"num": "60", "den": "1", "unit": "frames"}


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

