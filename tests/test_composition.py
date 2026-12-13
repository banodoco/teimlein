"""OCD-8c composition evaluation over the Winter fixture.

Expected values below are hand-derived from spec/contract.md Sections 6
and 8 and the compose module's documented decisions; nothing here calls
``open_timeline.compose`` to produce its own expectations.

Winter (``corpus/winter/winter.json``), 24 fps, 720 film frames:

- picture tracks stack bottom to top ``background``, ``picture``,
  ``reflection``, ``foreground``, ``titles`` (film order reversed);
- ``picture``: ``arrival`` [0,192) source = frame; ``interior``
  [192,480) enters the ``cafe`` body at local 24; ``departure``
  [480,720) source = frame - 480;
- ``cafe`` body: clip ``inside`` [0,96) at 2x from source 48 (eight
  seconds of source in four seconds), gap [96,120), clip ``warm`` from
  source 0 at speed 1.  Interior local time = 24 + (frame - 192), so
  film 264..287 is a hole and film 288 reads ``warm`` source 0;
- dissolve ``arrive`` over the cut at 192 with 24-frame handles on each
  side: region [168,216), both inputs with linear weights;
- ``grade`` (color-grade, target track ``picture``) runs 0..720 with
  saturation 1 -> 4/5 over the first 48 frames.
"""

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline.compose import ComposeError, compose  # noqa: E402
from open_timeline.inspect import InspectionError, load_raw  # noqa: E402

WINTER = ROOT / "corpus" / "winter" / "winter.json"
NESTED = ROOT / "corpus" / "winter" / "unsupported-nesting.json"
HANDLE = ROOT / "corpus" / "winter" / "missing-handle.json"
NS = "teimlein.compose"

FRAMES = (0, 47, 48, 60, 72, 167, 168, 180, 191, 192, 215, 216, 263, 264, 287,
          288, 336, 479, 480, 719)


@pytest.fixture(scope="module")
def plan():
    return compose(WINTER, FRAMES)


def layers(plan, frame):
    """``(track, placement)`` bottom to top for one requested frame."""
    return [(layer["track_id"], layer["placement"])
            for layer in plan["frames"][str(frame)]["layers"]]


def layer(plan, frame, placement):
    entry = plan["frames"][str(frame)]
    return next(layer for layer in entry["layers"] + entry["audio"]
                if layer["placement"] == placement)


def audio(plan, frame):
    return plan["frames"][str(frame)]["audio"]


# -- layer order and first/last frames ---------------------------------

def test_layer_order_is_film_track_order_reversed(plan):
    assert [entry["track_id"] for entry in plan["layer_order"]] == [
        "background", "picture", "reflection", "foreground", "titles"]
    assert [entry["stack"] for entry in plan["layer_order"]] == [0, 1, 2, 3, 4]
    assert plan["audio_tracks"] == ["music"]
    assert plan["film_id"] == "W" and plan["frame_count"] == 720


def test_frame_0_stacks_picture_over_background_under_snow(plan):
    assert layers(plan, 0) == [("background", "W/background/landscape"),
                               ("picture", "W/picture/arrival"),
                               ("foreground", "W/foreground/snow")]
    assert layers(plan, 72) == [
        ("background", "W/background/landscape"),
        ("picture", "W/picture/arrival"),
        ("foreground", "W/foreground/snow"),
        ("titles", "W/titles/title")]
    # Snow at half opacity and the title sit above picture; reflection
    # joins between picture and snow once it starts.
    assert layers(plan, 192) == [
        ("background", "W/background/landscape"),
        ("picture", "W/picture/arrival"),
        ("picture", "W/picture/interior"),
        ("reflection", "W/reflection/glass"),
        ("foreground", "W/foreground/snow")]


def test_title_spans_two_to_eight_seconds_with_local_opacity_curve(plan):
    assert layers(plan, 47)[-1] == ("foreground", "W/foreground/snow")
    assert layers(plan, 192)[-1] == ("foreground", "W/foreground/snow")
    assert [layer(plan, f, "W/titles/title")["opacity"] for f in (48, 60, 72, 180, 191)] == [
        "0", "1/2", "1", "1/2", "1/24"]
    assert layer(plan, 180, "W/foreground/snow")["opacity"] == "1/2"


def test_placements_report_first_and_last_frames_with_local_and_source_time(plan):
    rows = {row["placement"]: row for row in plan["placements"]}
    assert [rows[p]["first_frame"] for p in
            ("W/picture/arrival", "W/picture/interior", "W/picture/departure")] == [0, 192, 480]
    assert [rows[p]["last_frame"] for p in
            ("W/picture/arrival", "W/picture/interior", "W/picture/departure")] == [191, 479, 719]
    # Arrival and departure run at speed 1 from source 0.
    for path, last in (("W/picture/arrival", 191), ("W/picture/departure", 239)):
        assert rows[path]["local_at_first"] == "0" and rows[path]["source_at_first"] == 0
        assert rows[path]["local_at_last"] == str(last) and rows[path]["source_at_last"] == last
    # Interior enters the nested body at local 24 (its incoming handle)
    # and ends at local 311, the last source frame of ``warm``.
    interior = rows["W/picture/interior"]
    assert (interior["local_at_first"], interior["source_at_first"]) == ("24", 96)
    assert (interior["local_at_last"], interior["source_at_last"]) == ("311", 191)
    score = rows["W/music/score"]
    assert (score["first_frame"], score["last_frame"]) == (0, 719)
    assert score["local_at_first"] == "0" and score["source_at_first"] == 0
    # Audio local time is samples: the last film frame starts at sample 1438000.
    assert score["local_at_last"] == "1438000" and score["source_at_last"] == 1438000
    assert {row["status"] for row in plan["placements"]} == {"output"}


# -- nested timing --------------------------------------------------------

def test_nested_shot_maps_film_time_through_speed_and_a_body_gap(plan):
    interior = "W/picture/interior"
    expected = {192: (24, 96), 216: (48, 144), 263: (95, 238),
                264: (96, None), 287: (119, None), 288: (120, 0),
                336: (168, 48), 479: (311, 191)}
    for frame, (local, source) in expected.items():
        entry = layer(plan, frame, interior)
        assert entry["local"] == str(local), frame
        assert entry["source_index"] == source, frame
    # 2x: film 216 reads source 144, film 263 reads source 238.
    assert layer(plan, 216, interior)["clip_id"] == "inside"
    assert layer(plan, 336, interior)["clip_id"] == "warm"
    assert layer(plan, 264, interior)["clip_id"] is None


def test_nested_gap_is_a_hole_in_its_own_layer_only(plan):
    # Film 264..287: picture contributes no source, background, snow and
    # the title-free stack are unchanged, and the reflection above it
    # is untouched.
    for frame in (264, 287):
        assert layers(plan, frame) == [
            ("background", "W/background/landscape"),
            ("picture", "W/picture/interior"),
            ("reflection", "W/reflection/glass"),
            ("foreground", "W/foreground/snow")]
        assert layer(plan, frame, "W/picture/interior")["source_index"] is None
        assert layer(plan, frame, "W/reflection/glass")["source_index"] == frame - 192


def test_transformed_placement_interpolates_position_in_local_time(plan):
    entry = layer(plan, 192, "W/reflection/glass")
    assert entry == dict(entry, opacity="1/4", position=["4", "0"], local="0",
                         source_index=0)
    assert layer(plan, 336, "W/reflection/glass")["position"] == ["2", "0"]
    assert layer(plan, 479, "W/reflection/glass")["position"] == ["1/72", "0"]
    assert layer(plan, 480, "W/reflection/glass")["position"] == ["0", "0"]


def test_audio_reads_samples_independent_of_picture_layers(plan):
    assert len(audio(plan, 0)) == 1
    assert audio(plan, 0)[0]["source_index"] == 0
    assert audio(plan, 47)[0]["source_index"] == 94000
    assert audio(plan, 192)[0] == {
        "placement": "W/music/score", "track_id": "music", "family": "audio",
        "definition": "score", "revision": 1, "member": "music",
        "status": "output", "local": "384000", "clip_id": "c1",
        "source_index": 384000, "gain": "1"}
    assert audio(plan, 719)[0]["source_index"] == 1438000


# -- scoped effects -------------------------------------------------------

def test_grade_crosses_two_shots_and_never_targets_titles(plan):
    declared = plan["effects"][0]
    assert declared == {"id": "grade", "kind": "color-grade", "family": "picture",
                        "target": {"scope": "track", "id": "picture"},
                        "range": {"start": "0", "end": "720"}, "enabled": True}
    # Effect time is film time and continues across the cut.
    assert [(e["local"], e["value"]) for e in
            (plan["frames"][str(f)]["effects"][0] for f in (0, 47, 48, 264, 719))] == [
        ("0", "1"), ("47", "193/240"), ("48", "4/5"),
        ("264", "4/5"), ("719", "239/240")]
    assert [e["layers"] for e in (plan["frames"][str(f)]["effects"][0]
                                  for f in (180, 192, 264, 480))] == [
        ["W/picture/arrival", "W/picture/interior"],
        ["W/picture/arrival", "W/picture/interior"],
        ["W/picture/interior"], ["W/picture/departure"]]
    for frame in FRAMES:
        for effect in plan["frames"][str(frame)]["effects"]:
            assert not any("titles" in p for p in effect["layers"])
    # The disabled grade on the titles is preserved and never applied.
    assert plan["effects"][1]["enabled"] is False
    assert plan["effects"][1]["target"] == {"scope": "track", "id": "titles"}
    assert [e["id"] for e in plan["frames"]["72"]["effects"]] == ["grade"]


# -- transitions ------------------------------------------------------------

def test_dissolve_region_handles_and_weights(plan):
    assert plan["transitions"] == [
        {"id": "arrive", "kind": "dissolve", "from": "W/picture/arrival",
         "to": "W/picture/interior", "cut": 192, "region": {"start": 168, "end": 216}}]
    for frame in (0, 167, 216, 480):
        assert plan["frames"][str(frame)]["transitions"] == []
    for frame in (168, 191, 192, 215):
        assert plan["frames"][str(frame)]["transitions"] == [{"id": "arrive", "kind": "dissolve"}]
    expected = {168: ("1", "0"), 192: ("1/2", "1/2"), 215: ("1/48", "47/48")}
    for frame, (out, into) in expected.items():
        from_entry = layer(plan, frame, "W/picture/arrival")
        to_entry = layer(plan, frame, "W/picture/interior")
        assert (from_entry["weight"], to_entry["weight"]) == (out, into)
        assert from_entry["source_index"] == frame  # handle: source past the cut
        assert to_entry["local"] == str(frame - 168)  # handle: body before the entry
    assert layer(plan, 191, "W/picture/arrival")["source_index"] == 191
    assert layer(plan, 191, "W/picture/interior")["source_index"] == 94
    assert layer(plan, 215, "W/picture/interior")["source_index"] == 142


# -- diagnostics ---------------------------------------------------------

def _fault(diagnostic):
    assert set(diagnostic) >= {"stage", "code", "path", "expected", "actual", "remedy"}
    return diagnostic


def test_unsupported_nesting_is_diagnosed_before_evaluation():
    with pytest.raises(ComposeError) as info:
        compose(NESTED, (0,))
    diag = _fault(info.value.diagnostic)
    assert (diag["stage"], diag["code"], diag["path"]) == (
        "references", "NESTING_TOO_DEEP", "definitions[4]/body/items[2]")


def test_missing_transition_handle_is_diagnosed():
    with pytest.raises(ComposeError) as info:
        compose(HANDLE, (192,))
    diag = _fault(info.value.diagnostic)
    assert (diag["stage"], diag["code"], diag["path"]) == (
        "structure", "INVALID_SCHEMA",
        f"film/extensions/{NS}/transitions[0]/handles")


def _edited(change):
    raw = load_raw(WINTER)
    change(raw)
    return raw


def test_handle_beyond_the_source_is_range_exceeds_member():
    def change(raw):
        raw["film"]["extensions"][NS]["transitions"][0]["handles"]["to"] = {
            "num": "48", "den": "1", "unit": "frames"}
    with pytest.raises(ComposeError) as info:
        compose(_edited(change))
    diag = _fault(info.value.diagnostic)
    assert (diag["stage"], diag["code"]) == ("resolution", "RANGE_EXCEEDS_MEMBER")
    assert diag["path"] == f"film/extensions/{NS}/transitions[0]/handles"
    assert diag["actual"]["frame"] == 144 and diag["actual"]["side"] == "to"
    assert diag["actual"]["local"] == "-24"


@pytest.mark.parametrize("field, kind", [
    ("effects", "pixel-swarm"), ("transitions", "pixel-swarm")])
def test_unknown_required_kind_is_unsupported_effect(field, kind):
    def change(raw):
        raw["film"]["extensions"][NS][field][0]["kind"] = kind
    with pytest.raises(ComposeError) as info:
        compose(_edited(change))
    diag = _fault(info.value.diagnostic)
    assert (diag["stage"], diag["code"]) == ("capability", "UNSUPPORTED_EFFECT")
    assert diag["path"].endswith(f"/{field}[0]/kind")


@pytest.mark.parametrize("mutate, path", [
    (lambda spec: spec.update({"blur": 1}), f"film/tracks[2]/items[1]/extensions/{NS}"),
    (lambda spec: spec.update({"opacity": {"0": 1, "12": [0, 0]}}),
     f"film/tracks[2]/items[1]/extensions/{NS}/opacity"),
    (lambda spec: spec.update({"transform": {"scale": 2}}),
     f"film/tracks[2]/items[1]/extensions/{NS}/transform"),
])
def test_unknown_or_malformed_compose_data_is_invalid_schema(mutate, path):
    def change(raw):
        mutate(raw["film"]["tracks"][2]["items"][1]["extensions"][NS])
    with pytest.raises(ComposeError) as info:
        compose(_edited(change))
    diag = _fault(info.value.diagnostic)
    assert (diag["stage"], diag["code"], diag["path"]) == (
        "structure", "INVALID_SCHEMA", path)


def test_effect_target_must_name_something_real():
    def change(raw):
        raw["film"]["extensions"][NS]["effects"][0]["target"]["id"] = "no-such-track"
    with pytest.raises(ComposeError) as info:
        compose(_edited(change))
    assert info.value.diagnostic["code"] == "INVALID_SCHEMA"

    def retarget(raw):
        raw["film"]["extensions"][NS]["transitions"][0]["from"] = "W/picture/nowhere"
    with pytest.raises(ComposeError) as info:
        compose(_edited(retarget))
    assert (info.value.diagnostic["stage"], info.value.diagnostic["code"]) == (
        "resolution", "MISSING_MEDIA")


def test_other_extension_namespaces_stay_inert_and_preserved():
    raw = load_raw(WINTER)
    out = compose(raw, (0,))
    assert out["placements"][-1]["placement"] == "W/music/score"
    # The unrelated namespace survives the strict profile reader untouched.
    from open_timeline.identity import parse_document
    doc = parse_document(load_raw(WINTER))
    assert doc.film.tracks[-1].items[0].extensions == {"acme.notes": {"rough": True}}


def test_strict_loading_rejects_duplicate_keys_and_nonfinite_numbers(tmp_path):
    text = WINTER.read_text(encoding="utf-8")
    duplicated = tmp_path / "dup.json"
    duplicated.write_text(text.replace(
        '"schema_version": 0,', '"schema_version": 0, "schema_version": 0,', 1),
        encoding="utf-8")
    with pytest.raises(InspectionError) as info:
        compose(duplicated)
    assert info.value.diagnostic["code"] == "INVALID_SCHEMA"
    with pytest.raises(InspectionError) as info:
        compose(_edited(lambda raw: raw["film"].update({"duration": math.nan})))
    assert info.value.diagnostic["code"] == "INVALID_SCHEMA"


def test_cli_reports_frames_and_exits_nonzero_on_a_diagnostic():
    good = subprocess.run(
        [sys.executable, "-m", "open_timeline.compose", str(WINTER),
         "--at", "192", "--at", "264", "--json"],
        cwd=ROOT, capture_output=True, text=True)
    assert good.returncode == 0, good.stderr
    report = json.loads(good.stdout)
    assert report["frames"]["264"]["layers"][1]["source_index"] is None
    assert report["frames"]["192"]["layers"][1]["weight"] == "1/2"
    bad = subprocess.run(
        [sys.executable, "-m", "open_timeline.compose", str(NESTED), "--json"],
        cwd=ROOT, capture_output=True, text=True)
    assert bad.returncode == 2
    assert json.loads(bad.stdout)["code"] == "NESTING_TOO_DEEP"
    plain = subprocess.run(
        [sys.executable, "-m", "open_timeline.compose", str(HANDLE), "--at", "0"],
        cwd=ROOT, capture_output=True, text=True)
    assert plain.returncode == 2 and "INVALID_SCHEMA" in plain.stderr
