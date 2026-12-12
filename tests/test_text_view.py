"""Text view tests for ``open_timeline.text`` (contract Sections 4, 7, 11, 14).

Expectations are derived by hand from the contract and the synthetic
fixtures: canonical field order follows the Section 4 catalogue tables
(the corpus inputs are already in that form), diagnostic paths follow
the Section 11.1 examples, and the Cafe-twice facts (durations 72 and
60, film 144) come from Section 8.5. No media bytes are consulted.
"""
import copy
import json
import os
import subprocess
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline import identity  # noqa: E402
from open_timeline.text import (  # noqa: E402
    TextParseError,
    TextValidationError,
    format_document,
    format_text,
    main,
    parse_text,
    read_document,
    validate_document,
    validate_text,
)

TINY = ROOT / "examples" / "tiny.json"
BASIS = ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
TRIMMED = ROOT / "corpus" / "cafe" / "inputs" / "trimmed.json"
DUPLICATE = ROOT / "corpus" / "cafe" / "inputs" / "duplicate.json"


def tiny_text():
    return TINY.read_text(encoding="utf-8")


def variant():
    return json.loads(tiny_text())


def picture(data):
    return data["film"]["tracks"][0]


def music(data):
    return data["film"]["tracks"][1]


def formatted_data(data):
    return parse_text(format_document(data))


def diag_of(result):
    assert len(result.diagnostics) == 1
    return result.diagnostics[0]


# ---------------------------------------------------------------------------
# Parser: syntax positions, duplicate keys, exact numbers
# ---------------------------------------------------------------------------

def test_parse_scalars_strings_and_numbers_exactly():
    assert parse_text('[0, -0, 1.5, 1e2, true, false, null]') == \
        [0, 0, 1.5, 100.0, True, False, None]
    big = parse_text('[9007199254740993]')
    assert big == [9007199254740993]
    assert isinstance(big[0], int)
    assert parse_text(r'{"a": "café\n\"x\""}') == {"a": 'café\n"x"'}
    assert parse_text(r'{"a": "𐀀"}') == {"a": "\U00010000"}
    assert parse_text('{"a": "\\ud83d\\ude00"}') == {"a": "\U0001F600"}


@pytest.mark.parametrize("text,path,line,column,expected,actual", [
    ('', "", 1, 1, "a JSON value", "end of input"),
    ('{\n  "a": }', "a", 2, 8, "a JSON value", "}"),
    ('[1,]', "[1]", 1, 4, "a JSON value", "]"),
    ('{} x', "", 1, 4, "end of input", "x"),
    ('{"a": "x}', "a", 1, 10, "a closing quote", "end of input"),
])
def test_syntax_error_positions(text, path, line, column, expected, actual):
    with pytest.raises(TextParseError) as caught:
        parse_text(text)
    diag = caught.value.diagnostic
    assert diag["stage"] == "structure"
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["path"] == path
    assert diag["expected"] == expected
    assert diag["actual"] == actual
    assert diag["line"] == line
    assert diag["column"] == column
    # validate_text surfaces the same single diagnostic.
    result = validate_text(text)
    assert result.diagnostics == (diag,)
    assert not result.valid


def test_duplicate_object_keys_are_ambiguous_and_positioned():
    with pytest.raises(TextParseError) as caught:
        parse_text('{\n  "title": "a",\n  "title": "b"\n}')
    diag = caught.value.diagnostic
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["path"] == "title"
    assert diag["expected"] == "unique object key"
    assert diag["actual"] == "title"
    assert (diag["line"], diag["column"]) == (3, 3)

    with pytest.raises(TextParseError) as caught:
        parse_text('{"a": {"b": 1, "b": 2}}')
    nested = caught.value.diagnostic
    assert nested["path"] == "a/b"
    assert (nested["line"], nested["column"]) == (1, 16)


@pytest.mark.parametrize("text,actual", [
    ('{"a": NaN}', "NaN"),
    ('{"a": Infinity}', "Infinity"),
    ('{"a": -Infinity}', "-Infinity"),
    ('{"a": 1e999}', "1e999"),
])
def test_nonfinite_numbers_rejected(text, actual):
    with pytest.raises(TextParseError) as caught:
        parse_text(text)
    diag = caught.value.diagnostic
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["expected"] == "a finite JSON number"
    assert diag["actual"] == actual
    assert diag["path"] == "a"


def test_bad_string_escapes_and_control_characters():
    for text in (r'{"a": "\ud800"}', r'{"a": "\udc00"}', r'{"a": "\x"}'):
        with pytest.raises(TextParseError):
            parse_text(text)
    with pytest.raises(TextParseError) as caught:
        parse_text('{"a": "x\ty"}')
    assert caught.value.diagnostic["expected"] == "a string character"


def test_excessive_nesting_rejected():
    with pytest.raises(TextParseError) as caught:
        parse_text("[" * 250 + "]" * 250)
    diag = caught.value.diagnostic
    assert diag["code"] == "INVALID_SCHEMA"
    assert "nesting" in diag["expected"]


def test_invalid_utf8_positioned(tmp_path):
    path = tmp_path / "bad.json"
    path.write_bytes(b'{"a": "\xff"}')
    with pytest.raises(TextParseError) as caught:
        read_document(path)
    diag = caught.value.diagnostic
    assert diag["expected"] == "UTF-8 JSON text"
    assert (diag["line"], diag["column"]) == (1, 8)


def test_read_document_round_trips_json(tmp_path):
    path = tmp_path / "doc.json"
    path.write_text(tiny_text(), encoding="utf-8")
    assert read_document(path) == variant()


# ---------------------------------------------------------------------------
# Valid documents, canonical corpus inputs, idempotent formatting
# ---------------------------------------------------------------------------

def test_tiny_is_valid_and_reopens_with_same_meaning():
    result = validate_text(tiny_text())
    assert result.valid
    assert result.diagnostics == ()
    assert result.capability_diagnostics == ()

    once = format_text(tiny_text())
    assert parse_text(once) == parse_text(tiny_text())
    assert identity.parse_document(parse_text(once)) == \
        identity.parse_document(variant())


def test_corpus_inputs_are_already_canonical():
    # Independent oracle: the corpus files on disk are the catalogue-order,
    # two-space form (Section 4 field tables), so formatting changes nothing.
    for path, u2_duration in ((BASIS, "72"), (TRIMMED, "60")):
        text = path.read_text(encoding="utf-8")
        assert validate_text(text).valid
        assert format_text(text) == text
        data = json.loads(text)
        assert picture(data)["items"][1]["duration"] == {
            "num": u2_duration, "den": "1", "unit": "frames"}


def test_second_format_pass_changes_nothing():
    once = format_text(tiny_text())
    assert format_text(once) == once
    assert once.endswith("\n") and not once.endswith("\n\n")
    assert all(line == line.rstrip() for line in once.splitlines())
    # Hand-derived canonical clock block (catalogue order, indent 2).
    assert (
        '    "fps": {\n'
        '      "num": "24",\n'
        '      "den": "1",\n'
        '      "unit": "frames_per_second"\n'
        '    },'
    ) in once


def test_validation_needs_no_media_bytes():
    data = variant()
    data["definitions"][0]["members"][0]["locator"] = "media/absent.mov"
    assert validate_document(data).valid


# ---------------------------------------------------------------------------
# Structure diagnostics (Section 7 stage 1)
# ---------------------------------------------------------------------------

def test_schema_version_and_unknown_fields():
    data = variant()
    data["schema_version"] = 1
    diag = diag_of(validate_document(data))
    assert diag["stage"] == "structure"
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["path"] == "schema_version"
    assert diag["expected"] == "expected 0"
    assert diag["actual"] == 1

    data = variant()
    data["bogus"] = {"x": 1}
    diag = diag_of(validate_document(data))
    assert diag["path"] == "document/bogus"
    assert diag["actual"] == {"x": 1}

    data = variant()
    picture(data)["items"][0]["bogus"] = 7
    diag = diag_of(validate_document(data))
    assert diag["path"] == "film/tracks[0]/items[0]/bogus"
    assert diag["actual"] == 7


def test_boolean_is_not_schema_version_zero():
    data = variant()
    data["schema_version"] = True
    diag = diag_of(validate_document(data))
    assert diag["path"] == "schema_version"
    assert diag["actual"] is True


def test_rational_integer_string_grammar():
    data = variant()
    data["clock"]["fps"] = {"num": "024", "den": "1",
                            "unit": "frames_per_second"}
    diag = diag_of(validate_document(data))
    assert diag["path"] == "clock/fps/num"
    assert diag["expected"] == "expected an integer-string"
    assert diag["actual"] == "024"


def test_clip_in_track_is_invalid_schema():
    data = variant()
    item = picture(data)["items"][0]
    item["kind"] = "clip"
    item["member"] = "A"
    del item["definition"], item["name"], item["pins"]
    diag = diag_of(validate_document(data))
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["path"] == "film/tracks[0]/items[0]/kind"


def test_extension_keys_must_be_namespaced():
    data = variant()
    picture(data)["items"][1]["extensions"] = {"bogus": 1}
    diag = diag_of(validate_document(data))
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["path"] == "film/tracks[0]/items[1]/extensions/bogus"
    assert diag["expected"] == "namespaced extension key (<prefix>.<name>)"
    assert diag["actual"] == "bogus"


def test_nonfinite_extension_value_via_api():
    data = variant()
    picture(data)["items"][1]["extensions"]["vendor.x"] = float("inf")
    diag = diag_of(validate_document(data))
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["path"] == "film/tracks[0]/items[1]/extensions/vendor.x"
    assert diag["expected"] == "a finite JSON number"
    assert diag["actual"] == "inf"


# ---------------------------------------------------------------------------
# Identity and reference diagnostics (Section 7 stages 2-4)
# ---------------------------------------------------------------------------

def test_identical_duplicate_definition_key_from_corpus():
    result = validate_text(DUPLICATE.read_text(encoding="utf-8"))
    diag = diag_of(result)
    assert diag["stage"] == "identity"
    assert diag["code"] == "DEFINITION_CONFLICT"
    assert diag["path"] == "definitions/cafe@7"
    assert diag["paths"] == ["definitions[0]", "definitions[3]"]
    assert diag["kind"] == "identical_duplicate"
    assert diag["actual"] == {"definition": "cafe", "revision": 7, "count": 2}
    assert result.capability_diagnostics == ()


def test_conflicting_duplicate_definition_key():
    data = variant()
    duplicate = copy.deepcopy(data["definitions"][0])
    duplicate["members"][0]["digest"] = "sha256:" + "0" * 64
    data["definitions"].append(duplicate)
    diag = diag_of(validate_document(data))
    assert diag["code"] == "DEFINITION_CONFLICT"
    assert diag["kind"] == "conflicting_duplicate"
    assert diag["paths"] == ["definitions[0]", "definitions[3]"]


def test_duplicate_item_id_names_both_paths():
    data = variant()
    picture(data)["items"][1]["item_id"] = "u1"
    diag = diag_of(validate_document(data))
    assert diag["code"] == "DUPLICATE_ID"
    assert diag["path"] == "film/tracks[0]/items"
    assert diag["paths"] == ["film/tracks[0]/items[0]",
                             "film/tracks[0]/items[1]"]
    assert diag["actual"] == "u1"


def test_conflicting_defaults():
    data = variant()
    data["defaults"].append({"definition": "cafe", "family": "picture",
                              "revision": 7, "member": "A"})
    diag = diag_of(validate_document(data))
    assert diag["code"] == "CONFLICTING_SELECTION"
    assert diag["path"] == "defaults/cafe/picture"
    assert diag["paths"] == ["defaults[0]", "defaults[2]"]


def _body_use(definition_id):
    return {
        "item_id": "c1", "kind": "use", "definition": definition_id,
        "in": {"num": "0", "den": "1", "unit": "frames"},
        "duration": {"num": "1", "den": "1", "unit": "frames"},
        "speed": {"num": "1", "den": "1", "unit": "multiplier"},
    }


def test_use_inside_body_is_nesting_too_deep():
    data = variant()
    data["definitions"][0]["body"]["items"] = [_body_use("score")]
    diag = diag_of(validate_document(data))
    assert diag["stage"] == "references"
    assert diag["code"] == "NESTING_TOO_DEEP"
    assert diag["path"] == "definitions[0]/body/items[0]"
    assert diag["actual"] == "score"


def test_self_referencing_body_use_is_a_cycle_first():
    data = variant()
    data["definitions"][0]["body"]["items"] = [_body_use("cafe")]
    diag = diag_of(validate_document(data))
    assert diag["code"] == "REFERENCE_CYCLE"
    assert diag["actual"] == ["cafe", "cafe"]


# ---------------------------------------------------------------------------
# Time diagnostics (Section 7 stage 5)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mutate,path,expected", [
    (lambda d: picture(d)["items"][0]["speed"].update(num="0"),
     "film/tracks[0]/items[0]/speed", "positive speed"),
    (lambda d: picture(d)["items"][0]["duration"].update(num="-1"),
     "film/tracks[0]/items[0]/duration", "nonnegative duration"),
    (lambda d: picture(d)["items"][0]["in"].update(num="-24"),
     "film/tracks[0]/items[0]/in", "nonnegative in-point"),
    (lambda d: d["definitions"][0]["members"][0]["frames"].update(num="0"),
     "definitions[0]/members[0]/frames", "positive extent"),
    (lambda d: d["clock"]["fps"].update(num="0"),
     "clock/fps", "positive fps"),
    (lambda d: d["clock"]["fps"].update(num="-24"),
     "clock/fps", "positive fps"),
])
def test_invalid_time_fields(mutate, path, expected):
    data = variant()
    mutate(data)
    diag = diag_of(validate_document(data))
    assert diag["stage"] == "time"
    assert diag["code"] == "INVALID_TIME"
    assert diag["path"] == path
    assert diag["expected"] == expected


def test_track_sum_exceeds_declared_duration_per_track():
    # Section 8.5: picture items sum to the declared 144 frames in tiny.
    data = variant()
    picture(data)["items"][1]["duration"] = {
        "num": "73", "den": "1", "unit": "frames"}
    diag = diag_of(validate_document(data))
    assert diag["code"] == "INVALID_TIME"
    assert diag["path"] == "film/tracks[0]/duration"
    assert diag["actual"] == {"track": "picture", "items": "145",
                              "declared": "144"}

    # Music is independent: 144 frames at 24 fps / 48000 Hz is 288000 samples.
    data = variant()
    music(data)["items"][0]["duration"] = {
        "num": "288001", "den": "1", "unit": "samples"}
    diag = diag_of(validate_document(data))
    assert diag["path"] == "film/tracks[1]/duration"
    assert diag["actual"] == {"track": "music", "items": "288001",
                              "declared": "288000"}


# ---------------------------------------------------------------------------
# Capability diagnostics (Section 7 stage 6): distinct from syntax faults
# ---------------------------------------------------------------------------

def _unknown_effect_document():
    data = variant()
    music(data)["items"][0]["effects"][0]["kind"] = "warp"
    return data


def test_unsupported_effect_is_capability_not_structure():
    result = validate_document(_unknown_effect_document())
    assert result.diagnostics == ()
    assert not result.valid
    assert len(result.capability_diagnostics) == 1
    diag = result.capability_diagnostics[0]
    assert diag["stage"] == "capability"
    assert diag["code"] == "UNSUPPORTED_EFFECT"
    assert diag["path"] == "film/tracks[1]/items[0]/effects[0]"
    assert diag["expected"] == ["gain"]
    assert diag["actual"] == "warp"
    # Distinct from a syntax fault, which is INVALID_SCHEMA at structure.
    syntax = validate_text("{")
    assert syntax.diagnostics[0]["code"] == "INVALID_SCHEMA"
    assert syntax.diagnostics[0]["code"] != diag["code"]


def test_unsupported_effect_still_formats_and_is_preserved():
    data = _unknown_effect_document()
    out = formatted_data(data)
    assert music(out)["items"][0]["effects"][0]["kind"] == "warp"
    assert format_document(out) == format_document(data)


def test_disabled_gain_effect_is_admitted_and_preserved():
    data = variant()
    music(data)["items"][0]["effects"][0]["enabled"] = False
    assert validate_document(data).valid
    out = formatted_data(data)
    assert music(out)["items"][0]["effects"][0]["enabled"] is False


def test_unknown_body_clip_effect_reports_body_path():
    data = variant()
    data["definitions"][0]["body"]["items"][0]["effects"] = [{
        "id": "fx1", "kind": "warp", "family": "picture",
        "value": {"num": "1", "den": "1", "unit": "linear"},
        "enabled": False,
    }]
    result = validate_document(data)
    assert [d["path"] for d in result.capability_diagnostics] == \
        ["definitions[0]/body/items[0]/effects[0]"]


# ---------------------------------------------------------------------------
# Preservation: notes, opaque extensions, optional-field presence
# ---------------------------------------------------------------------------

def test_notes_and_extensions_preserved_with_exact_types():
    out = formatted_data(variant())
    u2 = picture(out)["items"][1]
    assert u2["note"] == "two visits"
    assert u2["extensions"] == {"vendor.extra": {"k": [0, False, "é"]}}
    values = u2["extensions"]["vendor.extra"]["k"]
    assert type(values[0]) is int and values[0] == 0
    assert values[1] is False
    assert "note" not in picture(out)["items"][0]


def test_optional_presence_is_distinct_and_preserved():
    data = variant()
    del data["title"]
    item = picture(data)["items"][0]
    item["note"] = ""
    item["pins"] = []
    item["status"] = "output"
    item["extensions"] = {}
    out = formatted_data(data)
    assert "title" not in out
    out_item = picture(out)["items"][0]
    assert out_item["note"] == ""
    assert out_item["pins"] == []
    assert out_item["status"] == "output"
    assert out_item["extensions"] == {}

    data = variant()
    data["title"] = ""
    assert formatted_data(data)["title"] == ""


def test_pin_digest_absent_vs_null_preserved():
    data = variant()
    del picture(data)["items"][0]["pins"][0]["digest"]
    pin = picture(formatted_data(data))["items"][0]["pins"][0]
    assert "digest" not in pin

    data = variant()
    picture(data)["items"][0]["pins"][0]["digest"] = None
    pin = picture(formatted_data(data))["items"][0]["pins"][0]
    assert "digest" in pin and pin["digest"] is None


def test_extensions_on_definitions_film_and_tracks_preserved():
    data = variant()
    data["definitions"][1]["extensions"] = {"vendor.def": True}
    data["film"]["extensions"] = {"vendor.film": {"z": [None, "", 0, False]}}
    music(data)["extensions"] = {"vendor.track": 1}
    out = formatted_data(data)
    assert out["definitions"][1]["extensions"] == {"vendor.def": True}
    assert out["film"]["extensions"] == {"vendor.film": {"z": [None, "", 0, False]}}
    assert music(out)["extensions"] == {"vendor.track": 1}


def test_extension_object_keys_are_canonicalised_sorted():
    data = variant()
    picture(data)["items"][1]["extensions"] = {"vendor.x": {"b": 1, "a": 2}}
    text = format_document(data)
    tail = text[text.index('"vendor.x"'):]
    assert tail.index('"a": 2') < tail.index('"b": 1')


def test_unknown_field_outside_extensions_refuses_format():
    data = variant()
    picture(data)["items"][0]["bogus"] = 7
    with pytest.raises(TextValidationError) as caught:
        format_document(data)
    assert caught.value.diagnostics[0]["code"] == "INVALID_SCHEMA"
    assert caught.value.diagnostics[0]["path"] == \
        "film/tracks[0]/items[0]/bogus"


# ---------------------------------------------------------------------------
# Exact rational strings and opaque integer precision
# ---------------------------------------------------------------------------

def test_authored_rational_strings_preserved_unreduced():
    data = variant()
    picture(data)["items"][0]["duration"] = {
        "num": "144", "den": "2", "unit": "frames"}
    out = formatted_data(data)
    duration = picture(out)["items"][0]["duration"]
    assert duration == {"num": "144", "den": "2", "unit": "frames"}
    assert Fraction(int(duration["num"]), int(duration["den"])) == 72


def test_fractional_fps_string_preserved():
    data = variant()
    data["clock"]["fps"] = {"num": "24000", "den": "1001",
                            "unit": "frames_per_second"}
    out = formatted_data(data)
    assert out["clock"]["fps"] == {"num": "24000", "den": "1001",
                                   "unit": "frames_per_second"}


def test_opaque_big_integer_preserved_exactly():
    data = variant()
    picture(data)["items"][1]["extensions"]["vendor.extra"]["k"].append(
        9007199254740993)
    out = formatted_data(data)
    values = picture(out)["items"][1]["extensions"]["vendor.extra"]["k"]
    assert values[-1] == 9007199254740993
    assert isinstance(values[-1], int)


# ---------------------------------------------------------------------------
# Format refusal for blocking faults; resolution faults still format
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mutate,code", [
    (lambda d: d.update(schema_version=1), "INVALID_SCHEMA"),
    (lambda d: picture(d)["items"][1].update(item_id="u1"), "DUPLICATE_ID"),
    (lambda d: d["definitions"][0]["body"]["items"].__setitem__(
        0, _body_use("score")), "NESTING_TOO_DEEP"),
    (lambda d: picture(d)["items"][0]["speed"].update(num="0"), "INVALID_TIME"),
])
def test_format_refuses_blocking_faults(mutate, code):
    data = variant()
    mutate(data)
    with pytest.raises(TextValidationError) as caught:
        format_document(data)
    assert caught.value.diagnostics[0]["code"] == code


def test_unresolved_placements_still_format():
    # Section 8.3: a pin digest mismatch leaves the placement unresolved;
    # parse, inspect, and format still work.
    data = variant()
    picture(data)["items"][0]["pins"][0]["digest"] = "sha256:" + "0" * 64
    out = formatted_data(data)
    assert picture(out)["items"][0]["pins"][0]["digest"] == \
        "sha256:" + "0" * 64


def test_missing_definition_reference_still_formats():
    # Section 5.2: inspection and formatting remain possible for an
    # unresolved use; resolution is a separate identity question.
    data = variant()
    picture(data)["items"][0]["definition"] = "missing"
    assert validate_document(data).valid
    out = formatted_data(data)
    assert picture(out)["items"][0]["definition"] == "missing"


# ---------------------------------------------------------------------------
# Command line (Section 14 flags): validate --json, format [--check]
# ---------------------------------------------------------------------------

def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_cli_validate_json_valid_and_human(capsys):
    assert main(["validate", str(TINY), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"valid": True, "diagnostics": [],
                       "capability_diagnostics": []}

    assert main(["validate", str(TINY)]) == 0
    assert capsys.readouterr().out == "valid\n"


def test_cli_validate_json_reports_syntax_position(tmp_path, capsys):
    path = _write(tmp_path, "bad.json", '{\n  "a": }')
    assert main(["validate", str(path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is False
    diag = payload["diagnostics"][0]
    assert diag["code"] == "INVALID_SCHEMA"
    assert diag["path"] == "a"
    assert (diag["line"], diag["column"]) == (2, 8)
    assert payload["capability_diagnostics"] == []


def test_cli_validate_json_reports_capability_separately(tmp_path, capsys):
    path = _write(tmp_path, "warp.json",
                  format_document(_unknown_effect_document()))
    assert main(["validate", str(path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is False
    assert payload["diagnostics"] == []
    assert payload["capability_diagnostics"][0]["code"] == "UNSUPPORTED_EFFECT"


def test_cli_format_to_stdout_without_overwriting(tmp_path, capsys):
    path = _write(tmp_path, "doc.json", tiny_text())
    before = path.read_bytes()
    assert main(["format", str(path)]) == 0
    out = capsys.readouterr().out
    assert out == format_text(tiny_text())
    assert path.read_bytes() == before


def test_cli_format_check_detects_noncanonical(tmp_path, capsys):
    assert main(["format", str(TINY), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "noncanonical" in captured.err

    assert main(["format", str(BASIS), "--check"]) == 0
    assert main(["format", str(TRIMMED), "--check"]) == 0
    assert capsys.readouterr().out == ""


def test_cli_format_check_detects_shuffled_keys(tmp_path, capsys):
    data = variant()
    shuffled = dict(reversed(list(data.items())))
    path = _write(tmp_path, "shuffled.json",
                  json.dumps(shuffled, ensure_ascii=False, indent=2) + "\n")
    assert main(["format", str(path), "--check"]) == 1
    assert capsys.readouterr().out == ""
    # Formatting the same data restores catalogue order and then checks clean.
    assert main(["format", str(path)]) == 0
    restored = _write(tmp_path, "restored.json", capsys.readouterr().out)
    assert main(["format", str(restored), "--check"]) == 0


def test_cli_invalid_utf8_is_a_diagnostic(tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_bytes(b'{"a": "\xff"}')
    assert main(["validate", str(path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["diagnostics"][0]["expected"] == "UTF-8 JSON text"
    assert main(["format", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err)[0]["code"] == "INVALID_SCHEMA"


def test_cli_format_check_passes_canonical_unknown_effect(tmp_path, capsys):
    path = _write(tmp_path, "warp.json",
                  format_document(_unknown_effect_document()))
    assert main(["format", str(path), "--check"]) == 0
    assert main(["format", str(path)]) == 0
    assert '"kind": "warp"' in capsys.readouterr().out


def test_cli_format_invalid_reports_diagnostics_on_stderr(tmp_path, capsys):
    path = _write(tmp_path, "bad.json", "{")
    assert main(["format", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    diags = json.loads(captured.err)
    assert diags[0]["code"] == "INVALID_SCHEMA"


def test_cli_missing_file_and_usage_exit_2(tmp_path, capsys):
    missing = str(tmp_path / "absent.json")
    assert main(["validate", missing, "--json"]) == 2
    assert main(["format", missing]) == 2
    capsys.readouterr()
    assert main([]) == 2
    capsys.readouterr()


def test_cli_accepts_full_argv_with_program_name(capsys):
    assert main(["open-timeline", "validate", str(TINY), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True


def test_module_invocation_as_subprocess():
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run(
        [sys.executable, "-m", "open_timeline.text",
         "validate", "examples/tiny.json", "--json"],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["valid"] is True

    done = subprocess.run(
        [sys.executable, "-m", "open_timeline.text",
         "format", "corpus/cafe/inputs/basis.json", "--check"],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""


# ---------------------------------------------------------------------------
# Exact opaque numbers: no binary64 loss on rewrite (Section 10.2)
# ---------------------------------------------------------------------------

def _text_with_extension_value(value_text):
    return tiny_text().replace(
        '"k": [0, false, "é"]', f'"k": {value_text}')


def test_long_decimal_extension_token_preserved_exactly():
    # Regression: formatting once emitted 0.12345678901234568 here.
    text = _text_with_extension_value('[0.1234567890123456789, false, "é"]')
    assert validate_text(text).valid
    out = format_text(text)
    assert "0.1234567890123456789" in out
    assert out.count("0.12345678901234568") == 0
    assert format_text(out) == out
    value = picture(parse_text(out))["items"][1]["extensions"][
        "vendor.extra"]["k"][0]
    assert value == Decimal("0.1234567890123456789")
    assert str(value) == "0.1234567890123456789"


def test_nested_and_underflowing_decimal_tokens_preserved():
    text = _text_with_extension_value(
        '[{"deep": [1e-999, {"n": 0.1234567890123456789}]}, 5e-324]')
    out = format_text(text)
    assert "1e-999" in out
    assert "5e-324" in out
    assert "0.1234567890123456789" in out
    assert format_text(out) == out
    nested = picture(parse_text(out))["items"][1]["extensions"][
        "vendor.extra"]["k"]
    assert nested[0]["deep"][0] == Decimal("1e-999")
    assert nested[0]["deep"][0] != 0
    assert nested[0]["deep"][1]["n"] == Decimal("0.1234567890123456789")
    assert nested[1] == Decimal("5e-324")


def test_inexact_float_extension_refuses_rewrite():
    data = variant()
    picture(data)["items"][1]["extensions"]["vendor.x"] = \
        0.1234567890123456789
    # Inspection still succeeds; only the rewrite is refused.
    assert validate_document(data).valid
    with pytest.raises(TextValidationError) as caught:
        format_document(data)
    diag = caught.value.diagnostics[0]
    assert diag["code"] == "PRESERVATION_REQUIRED"
    assert diag["stage"] == "operation"
    assert diag["path"] == \
        "film/tracks[0]/items[1]/extensions/vendor.x"


def test_exact_float_and_decimal_extensions_still_format():
    data = variant()
    picture(data)["items"][1]["extensions"]["vendor.x"] = 1.5
    assert '"vendor.x": 1.5' in format_document(data)

    data = variant()
    picture(data)["items"][1]["extensions"]["vendor.x"] = \
        Decimal("0.1234567890123456789")
    out = format_document(data)
    assert "0.1234567890123456789" in out
    assert format_text(out) == out


# ---------------------------------------------------------------------------
# Required producer claims: capability decline, declaration preserved
# (Sections 9-10). Only boolean required=true on vendor.producer counts.
# ---------------------------------------------------------------------------

def _producer_claim():
    return {"vendor.producer": {"required": True}}


@pytest.mark.parametrize("attach,path", [
    (lambda d: d["film"].update(extensions=_producer_claim()),
     "film/extensions/vendor.producer"),
    (lambda d: music(d).update(extensions=_producer_claim()),
     "film/tracks[1]/extensions/vendor.producer"),
    (lambda d: d["definitions"][0].update(extensions=_producer_claim()),
     "definitions[0]/extensions/vendor.producer"),
    (lambda d: picture(d)["items"][0].update(extensions=_producer_claim()),
     "film/tracks[0]/items[0]/extensions/vendor.producer"),
    (lambda d: d["definitions"][0]["body"]["items"][0].update(
        extensions=_producer_claim()),
     "definitions[0]/body/items[0]/extensions/vendor.producer"),
])
def test_required_producer_claim_declined_and_preserved(attach, path):
    data = variant()
    attach(data)
    result = validate_document(data)
    assert result.diagnostics == ()
    assert not result.valid
    assert len(result.capability_diagnostics) == 1
    diag = result.capability_diagnostics[0]
    assert diag["stage"] == "capability"
    assert diag["code"] == "UNSUPPORTED_PRODUCER"
    assert diag["path"] == path
    assert diag["actual"] == {"required": True}
    out_text = format_document(data)
    assert format_text(out_text) == out_text
    assert '"vendor.producer"' in out_text
    assert '"required": true' in out_text


@pytest.mark.parametrize("extensions", [
    {"vendor.producer": {"required": False}},
    {"vendor.producer": {}},
    {"vendor.producer": {"required": "true"}},
    {"vendor.producer": {"required": 1}},
    {"vendor.producer": True},
    {"vendor.producer2": {"required": True}},
    {"vendor.extra": {"required": True}},
    {"vendor.extra": {"nested": {"required": True}}},
])
def test_optional_opaque_data_stays_inert(extensions):
    data = variant()
    data["film"]["extensions"] = extensions
    result = validate_document(data)
    assert result.valid
    assert result.capability_diagnostics == ()
    out = formatted_data(data)
    assert out["film"]["extensions"] == extensions


def test_required_producer_claim_via_cli_json(tmp_path, capsys):
    data = variant()
    data["film"]["extensions"] = _producer_claim()
    path = _write(tmp_path, "producer.json", format_document(data))
    assert main(["validate", str(path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is False
    assert payload["diagnostics"] == []
    diag = payload["capability_diagnostics"][0]
    assert diag["code"] == "UNSUPPORTED_PRODUCER"
    assert diag["path"] == "film/extensions/vendor.producer"
    assert main(["format", str(path), "--check"]) == 0
