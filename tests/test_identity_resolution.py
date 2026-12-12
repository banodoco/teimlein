"""Identity tests for ``open_timeline.identity`` (contract Sections 4, 7, 8).

Expectations are derived from the written contract and the synthetic
``examples/tiny.json`` document: the indexed ``(definition, revision)``
key, the local uniqueness scopes, frozen diagnostic precedence, and
the pin-versus-follower selection precedence. No clock conversion is
exercised; rational expectations here are identity-level only.
"""
import copy
import json
import sys
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline.identity import (  # noqa: E402
    ABSENT,
    DefinitionRevision,
    Document,
    InvalidSchemaError,
    PlacementPathError,
    build_index,
    dangling_reference_diagnostics,
    definition_conflict_diagnostics,
    definition_graph,
    find_placement,
    identity_diagnostics,
    is_pinned_use,
    local_identity_diagnostics,
    make_placement_path,
    nesting_diagnostics,
    parse_document,
    parse_placement_path,
    reference_cycle_diagnostics,
    resolve_identity,
    resolve_identities,
    transitive_dependencies,
)

EXAMPLE = ROOT / "examples" / "tiny.json"
DIGEST_A = "sha256:7e3a7400e6b4ad374e557d1e808dd69a8d3a25f48bf413f9fee353bd42c46b8f"
DIGEST_B = "sha256:6e3f79c2d7d25e288528ab6e60c4b823ff33f8be77169e774db00cd17c7be329"
DIGEST_S = "sha256:" + "5a" * 32
ZERO_DIGEST = "sha256:" + "0" * 64


def raw_example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def parse_example():
    return parse_document(raw_example())


def variant():
    """A fresh mutable raw document plus its parsed form helpers."""
    return raw_example()


def picture_track(data):
    return data["film"]["tracks"][0]


def music_track(data):
    return data["film"]["tracks"][1]


def body_use(definition_id, unit="frames"):
    return {
        "item_id": "c1",
        "kind": "use",
        "definition": definition_id,
        "in": {"num": "0", "den": "1", "unit": unit},
        "duration": {"num": "1", "den": "1", "unit": unit},
        "speed": {"num": "1", "den": "1", "unit": "multiplier"},
    }


def by_code(diags, code):
    return [d for d in diags if d.code == code]


# ---------------------------------------------------------------------------
# Typed model, normalized representation, boundary (Sections 3-4)
# ---------------------------------------------------------------------------

def test_typed_model_and_normalized_round_trip():
    raw = raw_example()
    doc = parse_document(raw)

    assert isinstance(doc, Document)
    assert doc.schema_version == 0
    assert doc.profile_id == "provisional.open-timeline/otio-profile@0"
    assert doc.otio_version == "0.18.1"
    assert doc.document_id == "doc/cafe-twice"
    assert doc.clock.fps.value == Fraction(24, 1)
    assert doc.clock.fps.unit == "frames_per_second"
    assert doc.clock.sample_rate == 48000
    assert [d.key for d in doc.definitions] == [
        ("cafe", 7), ("cafe", 8), ("score", 1)]
    assert all(isinstance(d, DefinitionRevision) for d in doc.definitions)

    cafe7 = doc.definitions[0]
    assert cafe7.members[0].family == "picture"
    assert cafe7.members[0].extent.value == Fraction(96, 1)
    assert cafe7.members[0].sample_rate is ABSENT
    score1 = doc.definitions[2]
    assert score1.members[0].family == "audio"
    assert score1.members[0].extent.value == Fraction(288000, 1)
    assert score1.members[0].sample_rate == 48000

    # The normalized semantic representation reproduces the example,
    # and reparsing it yields an equal model.
    assert doc.to_dict() == raw
    assert parse_document(doc.to_dict()) == doc


def test_rational_inputs_normalize_through_fraction():
    data = variant()
    picture_track(data)["items"][0]["duration"] = {
        "num": "144", "den": "2", "unit": "frames"}
    doc = parse_document(data)
    duration = picture_track(doc.to_dict())["items"][0]["duration"]
    # The value is held as a Fraction internally and emitted reduced.
    use = doc.film.tracks[0].items[0]
    assert use.duration.value == Fraction(72, 1)
    assert duration == {"num": "72", "den": "1", "unit": "frames"}


def test_optional_fields_preserved_distinctly():
    doc = parse_example()
    u1, u2 = doc.film.tracks[0].items
    assert u1.name == "Café"
    assert u1.note is ABSENT
    assert u1.status is ABSENT
    assert u1.extensions is ABSENT
    assert u1.pins is not ABSENT and len(u1.pins) == 1
    assert u2.note == "two visits"
    assert u2.pins is ABSENT
    assert u2.extensions == {"vendor.extra": {"k": [0, False, "é"]}}
    assert doc.title == "Café twice"

    # Absent title, empty note, empty pins, and explicit status are
    # all distinct states that survive normalization.
    data = variant()
    del data["title"]
    item = picture_track(data)["items"][0]
    item["note"] = ""
    item["pins"] = []
    item["status"] = "output"
    changed = parse_document(data)
    out_item = picture_track(changed.to_dict())["items"][0]
    assert "title" not in changed.to_dict()
    assert out_item["note"] == ""
    assert out_item["pins"] == []
    assert out_item["status"] == "output"
    assert changed != doc


def test_extensions_are_copied_not_aliased():
    data = variant()
    doc = parse_document(data)
    raw_k = data["film"]["tracks"][0]["items"][1]["extensions"][
        "vendor.extra"]["k"]
    raw_k.append(9)
    u2 = doc.film.tracks[0].items[1]
    assert u2.extensions == {"vendor.extra": {"k": [0, False, "é"]}}
    emitted_k = doc.to_dict()["film"]["tracks"][0]["items"][1][
        "extensions"]["vendor.extra"]["k"]
    emitted_k.append(9)
    assert doc.film.tracks[0].items[1].extensions == {
        "vendor.extra": {"k": [0, False, "é"]}}


@pytest.mark.parametrize("mutate,path", [
    (lambda d: d.update(schema_version=1), "schema_version"),
    (lambda d: d.update(profile_id="other"), "profile_id"),
    (lambda d: d.update(otio_version="0.17.0"), "otio_version"),
    (lambda d: d["clock"].update(fps={"num": "024", "den": "1",
                                      "unit": "frames_per_second"}),
     "clock/fps/num"),
    (lambda d: d["clock"].update(fps={"num": "-0", "den": "1",
                                      "unit": "frames_per_second"}),
     "clock/fps/num"),
    (lambda d: d["clock"].update(fps={"num": "24", "den": "0",
                                      "unit": "frames_per_second"}),
     "clock/fps/den"),
    (lambda d: picture_track(d)["items"][0].update(
        speed={"num": "1", "den": "1", "unit": "frames"}),
     "film/tracks[0]/items[0]/speed/unit"),
])
def test_version_and_rational_boundary_rejected(mutate, path):
    data = variant()
    mutate(data)
    with pytest.raises(InvalidSchemaError) as caught:
        parse_document(data)
    assert caught.value.path == path
    assert caught.value.code == "INVALID_SCHEMA"
    assert path in str(caught.value)


# ---------------------------------------------------------------------------
# Definition identity stage (Section 7 stage 2)
# ---------------------------------------------------------------------------

def test_identical_duplicate_definition_key():
    data = variant()
    data["definitions"].append(copy.deepcopy(data["definitions"][0]))
    doc = parse_document(data)

    diags = definition_conflict_diagnostics(doc)
    assert len(diags) == 1
    assert diags[0].to_dict() == {
        "stage": "identity",
        "code": "DEFINITION_CONFLICT",
        "path": "definitions/cafe@7",
        "paths": ["definitions[0]", "definitions[3]"],
        "kind": "identical_duplicate",
        "expected": "unique (definition, revision) key",
        "actual": {"definition": "cafe", "revision": 7, "count": 2},
        "remedy": "keep one body for (cafe, 7) and renumber or remove "
                  "the other",
    }
    # No winner is chosen by position, in either order.
    index = build_index(doc)
    assert index.definition_revision("cafe", 7) is None
    assert index.member("cafe", 7, "A") is None
    assert index.definition_revision("cafe", 8) is not None


def test_conflicting_duplicate_definition_key():
    data = variant()
    duplicate = copy.deepcopy(data["definitions"][0])
    duplicate["members"][0]["digest"] = ZERO_DIGEST
    data["definitions"].append(duplicate)
    doc = parse_document(data)

    diags = definition_conflict_diagnostics(doc)
    assert [d.kind for d in diags] == ["conflicting_duplicate"]
    assert diags[0].paths == ("definitions[0]", "definitions[3]")


def test_duplicate_key_identity_uses_deep_json_equality():
    # Section 7 pins identical duplicates by deep JSON equality of the
    # definition objects, so 192/2 versus 96/1 is a conflicting body
    # even though both rationals denote the same Fraction.
    data = variant()
    duplicate = copy.deepcopy(data["definitions"][0])
    duplicate["members"][0]["frames"] = {
        "num": "192", "den": "2", "unit": "frames"}
    data["definitions"].append(duplicate)
    doc = parse_document(data)
    assert definition_conflict_diagnostics(doc)[0].kind == \
        "conflicting_duplicate"


def test_duplicate_definition_nested_zero_vs_false_is_conflicting():
    # Sections 3.1 and 10.2: 0 and false are distinct JSON values at
    # any depth, so a duplicate differing only there conflicts.
    for first_value, second_value in [
            (0, False),
            ({"nested": [0]}, {"nested": [False]})]:
        data = variant()
        first = copy.deepcopy(data["definitions"][0])
        first["extensions"] = {"vendor.extra": {"k": first_value}}
        data["definitions"][0] = first
        duplicate = copy.deepcopy(first)
        duplicate["extensions"] = {"vendor.extra": {"k": second_value}}
        data["definitions"].append(duplicate)
        doc = parse_document(data)
        diags = definition_conflict_diagnostics(doc)
        assert [d.kind for d in diags] == ["conflicting_duplicate"]
        assert [(d.code, d.kind) for d in identity_diagnostics(doc)] == [
            ("DEFINITION_CONFLICT", "conflicting_duplicate")]


def test_duplicate_definition_one_vs_true_in_array_is_conflicting():
    data = variant()
    first = copy.deepcopy(data["definitions"][0])
    first["extensions"] = {"vendor.extra": {"k": [1]}}
    data["definitions"][0] = first
    duplicate = copy.deepcopy(first)
    duplicate["extensions"] = {"vendor.extra": {"k": [True]}}
    data["definitions"].append(duplicate)
    doc = parse_document(data)
    assert [d.kind for d in definition_conflict_diagnostics(doc)] == [
        "conflicting_duplicate"]
    assert [(d.code, d.kind) for d in identity_diagnostics(doc)] == [
        ("DEFINITION_CONFLICT", "conflicting_duplicate")]


def test_duplicate_definition_identical_reordered_keys():
    # Object key order is not significant, at any depth, so these
    # bodies are deep-equal repeats and stay identical duplicates.
    data = variant()
    first = copy.deepcopy(data["definitions"][0])
    first["extensions"] = {"vendor.extra": {"a": 0, "b": [1, 2]}}
    data["definitions"][0] = first
    duplicate = copy.deepcopy(first)
    duplicate["extensions"] = {"vendor.extra": {"b": [1, 2], "a": 0}}
    duplicate = dict(reversed(list(duplicate.items())))
    duplicate["members"] = [
        dict(reversed(list(member.items())))
        for member in duplicate["members"]]
    data["definitions"].append(duplicate)
    doc = parse_document(data)
    assert [d.kind for d in definition_conflict_diagnostics(doc)] == [
        "identical_duplicate"]
    assert [(d.code, d.kind) for d in identity_diagnostics(doc)] == [
        ("DEFINITION_CONFLICT", "identical_duplicate")]

    # Array order is significant: reversing an array conflicts.
    data = variant()
    first = copy.deepcopy(data["definitions"][0])
    first["extensions"] = {"vendor.extra": {"k": [1, 2]}}
    data["definitions"][0] = first
    duplicate = copy.deepcopy(first)
    duplicate["extensions"] = {"vendor.extra": {"k": [2, 1]}}
    data["definitions"].append(duplicate)
    doc = parse_document(data)
    assert [d.kind for d in definition_conflict_diagnostics(doc)] == [
        "conflicting_duplicate"]


def test_definition_conflict_blocks_later_stages():
    data = variant()
    data["definitions"].append(copy.deepcopy(data["definitions"][0]))
    # A later-stage fault that must not be reported alongside stage 2.
    picture_track(data)["items"].append(
        copy.deepcopy(picture_track(data)["items"][0]))
    doc = parse_document(data)
    assert [d.code for d in identity_diagnostics(doc)] == [
        "DEFINITION_CONFLICT"]


def test_three_identical_copies_emit_one_diagnostic():
    data = variant()
    data["definitions"].append(copy.deepcopy(data["definitions"][0]))
    data["definitions"].append(copy.deepcopy(data["definitions"][0]))
    doc = parse_document(data)
    diags = definition_conflict_diagnostics(doc)
    assert len(diags) == 1
    assert diags[0].actual["count"] == 3
    assert diags[0].paths == (
        "definitions[0]", "definitions[3]", "definitions[4]")


# ---------------------------------------------------------------------------
# Local identity stage (Section 7 stage 3)
# ---------------------------------------------------------------------------

def _only_duplicate(doc, actual):
    matches = [d for d in by_code(local_identity_diagnostics(doc),
                                  "DUPLICATE_ID") if d.actual == actual]
    assert len(matches) == 1, matches
    return matches[0]


def test_duplicate_track_id_names_both_paths():
    data = variant()
    data["film"]["tracks"].append(copy.deepcopy(picture_track(data)))
    diag = _only_duplicate(parse_document(data), "picture")
    assert diag.path == "film/tracks"
    assert diag.paths == ("film/tracks[0]", "film/tracks[2]")
    assert diag.kind is None
    assert set(diag.to_dict()) == {
        "stage", "code", "path", "paths", "expected", "actual", "remedy"}


def test_duplicate_item_id_in_track_names_both_paths():
    data = variant()
    picture_track(data)["items"].append(
        copy.deepcopy(picture_track(data)["items"][0]))
    diag = _only_duplicate(parse_document(data), "u1")
    assert diag.path == "film/tracks[0]/items"
    assert diag.paths == ("film/tracks[0]/items[0]",
                          "film/tracks[0]/items[2]")


def test_duplicate_item_id_in_body_names_both_paths():
    data = variant()
    body = data["definitions"][0]["body"]
    body["items"].append(copy.deepcopy(body["items"][0]))
    diag = _only_duplicate(parse_document(data), "c1")
    assert diag.path == "definitions[0]/body/items"
    assert diag.paths == ("definitions[0]/body/items[0]",
                          "definitions[0]/body/items[1]")


def test_duplicate_member_id_names_both_paths():
    data = variant()
    members = data["definitions"][0]["members"]
    members.append(copy.deepcopy(members[0]))
    diag = _only_duplicate(parse_document(data), "A")
    assert diag.path == "definitions[0]/members"
    assert diag.paths == ("definitions[0]/members[0]",
                          "definitions[0]/members[1]")


def test_duplicate_effect_id_names_both_paths():
    data = variant()
    effects = music_track(data)["items"][0]["effects"]
    effects.append(copy.deepcopy(effects[0]))
    diag = _only_duplicate(parse_document(data), "gain-score")
    assert diag.path == "film/tracks[1]/items[0]/effects"
    assert diag.paths == ("film/tracks[1]/items[0]/effects[0]",
                          "film/tracks[1]/items[0]/effects[1]")


def test_conflicting_and_identical_defaults():
    data = variant()
    data["defaults"].append(copy.deepcopy(data["defaults"][0]))
    doc = parse_document(data)
    assert by_code(local_identity_diagnostics(doc),
                   "CONFLICTING_SELECTION") == []
    assert build_index(doc).default_for("cafe", "picture").revision == 8

    data = variant()
    differing = copy.deepcopy(data["defaults"][0])
    differing.update(revision=7, member="A")
    data["defaults"].append(differing)
    doc = parse_document(data)
    diags = by_code(local_identity_diagnostics(doc),
                    "CONFLICTING_SELECTION")
    assert len(diags) == 1
    assert diags[0].path == "defaults/cafe/picture"
    assert diags[0].paths == ("defaults[0]", "defaults[2]")
    assert diags[0].actual == [
        {"definition": "cafe", "family": "picture",
         "revision": 7, "member": "A"},
        {"definition": "cafe", "family": "picture",
         "revision": 8, "member": "B"},
    ]
    # A conflicting default enters no index map; picture and audio
    # defaults for other definitions are unaffected.
    index = build_index(doc)
    assert index.default_for("cafe", "picture") is None
    assert index.default_for("score", "audio").member == "S"


def test_diagnostics_are_deterministic_and_sorted():
    data = variant()
    data["film"]["tracks"].append(copy.deepcopy(picture_track(data)))
    data["definitions"][0]["members"].append(
        copy.deepcopy(data["definitions"][0]["members"][0]))
    doc = parse_document(data)
    first = local_identity_diagnostics(doc)
    second = local_identity_diagnostics(doc)
    assert first == second
    keys = [(d.path, d.code,
             json.dumps(d.actual, sort_keys=True, ensure_ascii=False))
            for d in first]
    assert keys == sorted(keys)
    assert str(ROOT) not in json.dumps(
        [d.to_dict() for d in first], ensure_ascii=False)


# ---------------------------------------------------------------------------
# Reuse across permitted scopes (Sections 3.3, 7)
# ---------------------------------------------------------------------------

def test_example_reuses_ids_across_scopes_cleanly():
    doc = parse_example()
    assert identity_diagnostics(doc) == ()
    assert dangling_reference_diagnostics(doc) == ()
    # cafe recurs across revisions 7 and 8; c1 recurs in every body.
    assert [d.revision for d in doc.definition_revisions("cafe")] == [7, 8]


def test_same_item_id_on_different_tracks_is_legal():
    data = variant()
    music_track(data)["items"][0]["item_id"] = "u1"
    doc = parse_document(data)
    assert by_code(local_identity_diagnostics(doc), "DUPLICATE_ID") == []
    index = build_index(doc)
    assert index.placement("C0/picture/u1").definition_id == "cafe"
    assert index.placement("C0/music/u1").definition_id == "score"


def test_member_id_reuse_across_revisions_is_legal():
    data = variant()
    cafe8 = data["definitions"][1]
    cafe8["members"][0]["id"] = "A"
    cafe8["body"]["items"][0]["member"] = "A"
    data["defaults"][0]["member"] = "A"
    doc = parse_document(data)
    assert identity_diagnostics(doc) == ()
    index = build_index(doc)
    member7 = index.member("cafe", 7, "A")
    member8 = index.member("cafe", 8, "A")
    assert member7.digest == DIGEST_A
    assert member8.digest == DIGEST_B
    assert member7 is not member8


def test_effect_id_reuse_on_different_items_is_legal():
    data = variant()
    picture_track(data)["items"][0]["effects"] = [{
        "id": "gain-score", "kind": "gain", "family": "picture",
        "value": {"num": "1", "den": "1", "unit": "linear"},
        "enabled": True,
    }]
    doc = parse_document(data)
    assert by_code(local_identity_diagnostics(doc), "DUPLICATE_ID") == []


def test_gap_items_are_not_placements():
    data = variant()
    picture_track(data)["items"].append({
        "item_id": "g1", "kind": "gap",
        "duration": {"num": "12", "den": "1", "unit": "frames"}})
    doc = parse_document(data)
    index = build_index(doc)
    assert [p.path for p in index.placements] == [
        "C0/picture/u1", "C0/picture/u2", "C0/music/score"]
    assert find_placement(index, "C0/picture/g1") is None


# ---------------------------------------------------------------------------
# Placement paths (Sections 3.3, 8.4)
# ---------------------------------------------------------------------------

def test_placement_path_parse_and_make():
    parsed = parse_placement_path("C0/picture/u1")
    assert (parsed.film_id, parsed.track_id, parsed.item_id) == (
        "C0", "picture", "u1")
    assert str(parsed) == "C0/picture/u1"
    assert make_placement_path("C0", "music", "score") == "C0/music/score"
    with pytest.raises(PlacementPathError):
        make_placement_path("C0", "picture", "U1")


@pytest.mark.parametrize("path", [
    "", "C0", "C0/picture", "C0/picture/u1/extra", "9C0/picture/u1",
    "C0/Picture/u1", "C0/picture/U1", "C0//u1", "C0/picture/",
    "/picture/u1", "C0/picture/u 1", "C0.picture.u1",
])
def test_malformed_placement_paths_raise_missing_media(path):
    with pytest.raises(PlacementPathError) as caught:
        parse_placement_path(path)
    assert caught.value.code == "MISSING_MEDIA"
    assert caught.value.path == path


def test_find_placement_valid_absent_and_malformed():
    index = build_index(parse_example())
    found = find_placement(index, "C0/music/score")
    assert found.item_id == "score"
    assert found.track_family == "audio"
    assert find_placement(index, "C0/picture/u9") is None
    with pytest.raises(PlacementPathError):
        find_placement(index, "C0/picture")
    with pytest.raises(PlacementPathError):
        resolve_identity(index, "C0/picture/u9")


def test_name_query_returns_every_match_and_never_falls_back():
    index = build_index(parse_example())
    assert [p.path for p in index.placements_named("Café")] == [
        "C0/picture/u1", "C0/picture/u2"]
    assert index.placements_named("missing") == ()
    # The score use has no display name; its item_id is not a name.
    assert index.placements_named("score") == ()


# ---------------------------------------------------------------------------
# Pin versus follower (Section 8)
# ---------------------------------------------------------------------------

def _resolutions(data):
    index = build_index(parse_document(data))
    return {r.placement: r for r in resolve_identities(index)}


def test_pin_versus_follower_in_example():
    results = _resolutions(variant())
    assert results["C0/picture/u1"].to_dict() == {
        "placement": "C0/picture/u1", "family": "picture",
        "definition": "cafe", "revision": 7, "member": "A",
        "digest": DIGEST_A, "selection_source": "local-pin",
        "status": "resolved",
    }
    assert results["C0/picture/u2"].to_dict() == {
        "placement": "C0/picture/u2", "family": "picture",
        "definition": "cafe", "revision": 8, "member": "B",
        "digest": DIGEST_B, "selection_source": "family-default",
        "status": "resolved",
    }
    assert results["C0/music/score"].to_dict() == {
        "placement": "C0/music/score", "family": "audio",
        "definition": "score", "revision": 1, "member": "S",
        "digest": DIGEST_S, "selection_source": "family-default",
        "status": "resolved",
    }
    assert results["C0/picture/u1"].is_pinned
    assert not results["C0/picture/u1"].is_follower
    assert results["C0/picture/u2"].is_follower
    assert is_pinned_use(parse_example().film.tracks[0].items[0])
    assert not is_pinned_use(parse_example().film.tracks[0].items[1])


def test_moving_default_moves_followers_only():
    # Basis: default at revision 7, so the unpinned u2 follows A.
    data = variant()
    data["defaults"][0].update(revision=7, member="A")
    before = _resolutions(data)
    assert (before["C0/picture/u2"].revision,
            before["C0/picture/u2"].member) == (7, "A")

    # The example state: default advanced to 8. The pinned u1 stays
    # at revision 7 A; only the follower u2 moves. The independent
    # score default and placement are untouched either way.
    after = _resolutions(variant())
    assert (after["C0/picture/u1"].revision,
            after["C0/picture/u1"].member) == (7, "A")
    assert (after["C0/picture/u2"].revision,
            after["C0/picture/u2"].member) == (8, "B")
    assert (after["C0/music/score"].revision,
            after["C0/music/score"].member) == (1, "S")


def _u1_pin(data):
    return picture_track(data)["items"][0]["pins"][0]


def test_identical_pins_agree():
    data = variant()
    pins = picture_track(data)["items"][0]["pins"]
    pins.append(copy.deepcopy(pins[0]))
    result = _resolutions(data)["C0/picture/u1"]
    assert result.status == "resolved"
    assert result.selection_source == "local-pin"


def test_pin_digest_claim_states_conflict():
    # Absent, null, and a string digest are three distinct claims on
    # the same member, so pairing any two conflicts (Section 8.2).
    absent_pin = {"family": "picture", "definition": "cafe",
                  "revision": 7, "member": "A"}
    data = variant()
    picture_track(data)["items"][0]["pins"].append(absent_pin)
    result = _resolutions(data)["C0/picture/u1"]
    assert result.status == "unresolved"
    assert result.code == "CONFLICTING_SELECTION"
    assert result.selection_source is None
    assert (result.revision, result.member, result.digest) == (
        None, None, None)


def test_pin_without_digest_claim_reports_member_digest():
    data = variant()
    del _u1_pin(data)["digest"]
    result = _resolutions(data)["C0/picture/u1"]
    assert result.status == "resolved"
    assert result.digest == DIGEST_A


def test_pin_null_digest_is_missing_digest():
    data = variant()
    _u1_pin(data)["digest"] = None
    result = _resolutions(data)["C0/picture/u1"]
    assert result.status == "unresolved"
    assert result.code == "MISSING_DIGEST"
    assert result.selection_source == "local-pin"
    assert result.is_pinned
    assert (result.revision, result.member, result.digest) == (
        None, None, None)


def test_pin_wrong_digest_is_digest_mismatch_without_fallthrough():
    data = variant()
    _u1_pin(data)["digest"] = ZERO_DIGEST
    result = _resolutions(data)["C0/picture/u1"]
    assert result.status == "unresolved"
    assert result.code == "DIGEST_MISMATCH"
    assert result.selection_source == "local-pin"


def test_missing_pin_target_never_falls_through_to_default():
    # The default would resolve u1 to B at revision 8, but a pin that
    # names a missing member, revision, or definition wins and fails.
    for mutate, cause in [
            (lambda p: p.update(member="Z"), "missing-member"),
            (lambda p: p.update(revision=99), "missing-revision"),
            (lambda p: p.update(definition="nope"), "missing-definition")]:
        data = variant()
        mutate(_u1_pin(data))
        result = _resolutions(data)["C0/picture/u1"]
        assert result.status == "unresolved"
        assert result.code == "UNRESOLVED"
        assert result.cause == cause
        assert result.selection_source == "local-pin"
        assert result.member is None


def test_wrong_family_member_is_unresolved():
    data = variant()
    _u1_pin(data).update(definition="score", revision=1, member="S")
    del _u1_pin(data)["digest"]
    result = _resolutions(data)["C0/picture/u1"]
    assert result.code == "UNRESOLVED"
    assert result.cause == "wrong-family-member"
    assert result.selection_source == "local-pin"


def test_local_selection_uses_default_revision_and_fails_closed():
    data = variant()
    picture_track(data)["items"][1]["selections"] = [
        {"family": "picture", "member": "A"}]
    result = _resolutions(data)["C0/picture/u2"]
    # Revision comes from the current default (8), where A is absent;
    # the placement does not fall through to the default member B.
    assert result.code == "UNRESOLVED"
    assert result.cause == "missing-member"
    assert result.selection_source == "local-selection"

    data = variant()
    data["defaults"] = [r for r in data["defaults"]
                        if r["definition"] != "cafe"]
    picture_track(data)["items"][1]["selections"] = [
        {"family": "picture", "member": "A"}]
    result = _resolutions(data)["C0/picture/u2"]
    assert result.code == "UNRESOLVED"
    assert result.cause == "no-selection"
    assert result.selection_source == "local-selection"


def test_local_selection_conflict_and_identical_agreement():
    data = variant()
    picture_track(data)["items"][1]["selections"] = [
        {"family": "picture", "member": "B"},
        {"family": "picture", "member": "A"},
    ]
    result = _resolutions(data)["C0/picture/u2"]
    assert result.code == "CONFLICTING_SELECTION"
    assert result.selection_source is None

    data = variant()
    picture_track(data)["items"][1]["selections"] = [
        {"family": "picture", "member": "B"},
        {"family": "picture", "member": "B"},
    ]
    result = _resolutions(data)["C0/picture/u2"]
    assert result.status == "resolved"
    assert result.selection_source == "local-selection"
    assert (result.revision, result.member) == (8, "B")


def test_composition_selection_changes_member_not_revision():
    data = variant()
    cafe8 = data["definitions"][1]
    cafe8["members"].append({
        "id": "A2", "locator": "media/cafe-a2.mov",
        "digest": "sha256:" + "2" * 64,
        "frames": {"num": "96", "den": "1", "unit": "frames"}})
    cafe8["selections"] = [{"family": "picture", "member": "A2"}]
    result = _resolutions(data)["C0/picture/u2"]
    assert result.selection_source == "composition-selection"
    assert (result.revision, result.member) == (8, "A2")
    assert result.digest == "sha256:" + "2" * 64
    # The pinned placement is untouched by the composition selection.
    assert _resolutions(data)["C0/picture/u1"].member == "A"


def test_document_selection_and_no_selection():
    data = variant()
    data["film"]["selections"] = [{
        "family": "picture", "definition": "cafe",
        "revision": 7, "member": "A"}]
    result = _resolutions(data)["C0/picture/u2"]
    assert result.selection_source == "document-selection"
    assert (result.revision, result.member) == (7, "A")

    data = variant()
    data["defaults"] = [r for r in data["defaults"]
                        if r["definition"] != "cafe"]
    result = _resolutions(data)["C0/picture/u2"]
    assert result.code == "UNRESOLVED"
    assert result.cause == "no-selection"
    assert result.selection_source is None


def test_competing_document_selections_conflict():
    data = variant()
    data["film"]["selections"] = [
        {"family": "picture", "definition": "cafe",
         "revision": 7, "member": "A"},
        {"family": "picture", "definition": "cafe",
         "revision": 8, "member": "B"},
    ]
    result = _resolutions(data)["C0/picture/u2"]
    assert result.code == "CONFLICTING_SELECTION"
    assert result.selection_source is None


# ---------------------------------------------------------------------------
# Dangling references (Sections 7-8)
# ---------------------------------------------------------------------------

def _dangling_at(data, path):
    doc = parse_document(data)
    matches = [d for d in dangling_reference_diagnostics(doc)
               if d.path == path]
    assert len(matches) == 1, matches
    return matches[0]


def test_dangling_use_definition_names_path():
    data = variant()
    picture_track(data)["items"][1]["definition"] = "nope"
    diag = _dangling_at(data, "film/tracks[0]/items[1]/definition")
    assert diag.stage == "resolution"
    assert diag.code == "UNRESOLVED"
    assert diag.actual == {"definition": "nope",
                           "cause": "missing-definition"}


def test_dangling_pin_names_path():
    data = variant()
    _u1_pin(data)["member"] = "Z"
    diag = _dangling_at(data, "film/tracks[0]/items[0]/pins[0]")
    assert diag.actual == {"definition": "cafe", "revision": 7,
                           "member": "Z", "cause": "missing-member"}


def test_dangling_default_names_path():
    data = variant()
    data["defaults"][0]["revision"] = 99
    diag = _dangling_at(data, "defaults[0]")
    assert diag.actual["cause"] == "missing-revision"

    data = variant()
    data["defaults"][0].update(definition="score", revision=1,
                               member="S")
    diag = _dangling_at(data, "defaults[0]")
    assert diag.actual["cause"] == "wrong-family-member"


def test_dangling_body_clip_and_selection_name_paths():
    data = variant()
    data["definitions"][0]["body"]["items"][0]["member"] = "Z"
    diag = _dangling_at(data, "definitions[0]/body/items[0]/member")
    assert diag.actual["cause"] == "missing-member"

    data = variant()
    data["definitions"][0]["selections"] = [
        {"family": "picture", "member": "Z"}]
    diag = _dangling_at(data, "definitions[0]/selections[0]/member")
    assert diag.actual["cause"] == "missing-member"

    data = variant()
    data["film"]["selections"] = [{
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "Z"}]
    diag = _dangling_at(data, "film/selections[0]")
    assert diag.actual["cause"] == "missing-member"


# ---------------------------------------------------------------------------
# Cycles, nesting, dependency traversal (Sections 6.4, 7 stage 4)
# ---------------------------------------------------------------------------

def test_self_cycle_names_offending_path():
    data = variant()
    data["definitions"][0]["body"]["items"] = [body_use("cafe")]
    doc = parse_document(data)
    diags = reference_cycle_diagnostics(doc)
    assert len(diags) == 1
    diag = diags[0]
    assert diag.stage == "references"
    assert diag.code == "REFERENCE_CYCLE"
    assert diag.path == "definitions[0]/body/items[0]"
    assert diag.actual == ["cafe", "cafe"]
    assert diag.to_dict()["paths"] == ["definitions[0]/body/items[0]"]
    assert [d.code for d in identity_diagnostics(doc)] == [
        "REFERENCE_CYCLE"]
    # Traversal over the cycle terminates and excludes the start id.
    assert definition_graph(doc)["cafe"] == ("cafe",)
    assert transitive_dependencies(doc, "cafe") == ()


def test_two_definition_cycle_names_closing_path():
    data = variant()
    data["definitions"][0]["body"]["items"] = [body_use("score")]
    data["definitions"][2]["body"]["items"] = [
        body_use("cafe", unit="samples")]
    doc = parse_document(data)
    diags = reference_cycle_diagnostics(doc)
    assert len(diags) == 1
    diag = diags[0]
    assert diag.path == "definitions[2]/body/items[0]"
    assert diag.actual == ["cafe", "score", "cafe"]
    assert diag.to_dict()["paths"] == [
        "definitions[0]/body/items[0]",
        "definitions[2]/body/items[0]",
    ]
    assert transitive_dependencies(doc, "cafe") == ("score",)
    assert transitive_dependencies(doc, "score") == ("cafe",)


def test_acyclic_body_use_is_nesting_not_cycle():
    data = variant()
    data["definitions"][0]["body"]["items"] = [body_use("score")]
    doc = parse_document(data)
    assert reference_cycle_diagnostics(doc) == ()
    diags = nesting_diagnostics(doc)
    assert len(diags) == 1
    assert diags[0].code == "NESTING_TOO_DEEP"
    assert diags[0].path == "definitions[0]/body/items[0]"
    assert diags[0].actual == "score"
    assert definition_graph(doc) == {
        "cafe": ("score",), "score": ()}
    assert transitive_dependencies(doc, "cafe") == ("score",)
    assert transitive_dependencies(doc, "score") == ()
    assert [d.code for d in identity_diagnostics(doc)] == [
        "NESTING_TOO_DEEP"]


def test_transitive_dependencies_follow_document_order():
    data = variant()
    data["definitions"].append({
        "id": "extra", "revision": 1,
        "members": [{
            "id": "E", "locator": "media/extra-e.mov",
            "digest": "sha256:" + "3" * 64,
            "frames": {"num": "10", "den": "1", "unit": "frames"}}],
        "body": {"items": [
            body_use("cafe"),
            {**body_use("score"), "item_id": "c2"},
        ]},
    })
    doc = parse_document(data)
    assert transitive_dependencies(doc, "extra") == ("cafe", "score")
    assert transitive_dependencies(doc, "missing") == ()


def test_identity_diagnostics_stage_precedence():
    # Local identity (stage 3) is reported instead of references
    # (stage 4) when both are present.
    data = variant()
    data["definitions"][0]["members"].append(
        copy.deepcopy(data["definitions"][0]["members"][0]))
    data["definitions"][0]["body"]["items"] = [body_use("cafe")]
    doc = parse_document(data)
    assert {d.code for d in identity_diagnostics(doc)} == {"DUPLICATE_ID"}
