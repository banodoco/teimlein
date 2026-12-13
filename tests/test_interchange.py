"""OCD-11a editorial interchange tests (Section 5 profile).

Expectations are derived from the fixtures and the contract by
hand, never by calling the module under test to compute them:
native ranges, envelopes and classifications below are literal
values worked out from Sections 5.3, 6.1 and 10.3. Stock
``opentimelineio`` is used only inside the guarded stock test, so
hosted CI (pytest only) skips it via ``importorskip``.
"""

import copy
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline import otio_profile as op  # noqa: E402

CAFE_BASIS = ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
CAFE_TRIMMED = ROOT / "corpus" / "cafe" / "inputs" / "trimmed.json"
TINY = ROOT / "examples" / "tiny.json"
WINTER = ROOT / "corpus" / "winter" / "winter.json"
EXAMPLES = ROOT / "examples" / "interchange"
SPEED_VIEW = EXAMPLES / "speed-2x.json"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rat(num, unit="frames"):
    return {"num": str(num), "den": "1", "unit": unit}


def film_tracks(profile):
    return profile["children"][0]["tracks"]["children"]


def track_named(profile, name):
    return next(t for t in film_tracks(profile) if t["name"] == name)


def clip_of(track, index):
    return track["children"][index]


def range_of(node):
    span = node["source_range"]
    return (span["start_time"]["value"], span["duration"]["value"],
            span["start_time"]["rate"])


def no_metadata_p(node):
    if isinstance(node, dict):
        if "OTIO_SCHEMA" in node:
            assert "p" not in (node.get("metadata") or {})
        for value in node.values():
            no_metadata_p(value)
    elif isinstance(node, list):
        for value in node:
            no_metadata_p(value)


# ---------------------------------------------------------------------------
# Round trips: Cafe and Winter, exact through metadata.p

def test_cafe_documents_round_trip_exactly():
    for path in (CAFE_BASIS, CAFE_TRIMMED, TINY):
        doc = load(path)
        profile = op.write_profile(doc)
        assert op.check_profile(profile) == []
        assert op.read_profile(profile) == doc
        # Through strict JSON text as an external tool would store it.
        text = op.dumps_profile(profile)
        assert op.read_profile(text) == doc
        assert json.loads(text)["OTIO_SCHEMA"] == "SerializableCollection.1"
        assert json.loads(text)["children"][0]["OTIO_SCHEMA"] == "Timeline.1"


def test_cafe_native_duplicates_match_hand_values():
    profile = op.write_profile(load(CAFE_BASIS))
    assert profile["name"] == "Café twice"
    picture = track_named(profile, "picture")
    music = track_named(profile, "music")
    assert (picture["kind"], music["kind"]) == ("Video", "Audio")
    # Section 8.5 basis: both picture uses enter at 24, duration 72.
    assert range_of(clip_of(picture, 0)) == (24.0, 72.0, 24.0)
    assert range_of(clip_of(picture, 1)) == (24.0, 72.0, 24.0)
    assert clip_of(picture, 0)["name"] == "Café"
    assert clip_of(picture, 0)["active_media_reference_key"] == "A"
    assert clip_of(picture, 1)["metadata"]["p"]["note"] == "two visits"
    assert clip_of(picture, 1)["metadata"]["p"]["extensions"] == {
        "vendor.extra": {"k": [0, False, "é"]}}
    score = clip_of(music, 0)
    assert range_of(score) == (0.0, 144.0, 24.0)
    assert score["active_media_reference_key"] == "S"
    ref = score["media_references"]["S"]
    assert ref["OTIO_SCHEMA"] == "ExternalReference.1"
    assert ref["target_url"] == "media/score-s.wav"
    assert ref["available_range"]["duration"]["value"] == 144.0
    assert ref["metadata"]["p"]["member_id"] == "S"
    assert ref["metadata"]["p"]["samples"] == rat(288000, "samples")
    assert [s["name"] for s in profile["children"][1:]] == [
        "cafe@7", "cafe@8", "score@1"]


def test_winter_round_trip_exactly_and_layer_order():
    doc = load(WINTER)
    profile = op.write_profile(doc)
    assert op.check_profile(profile) == []
    assert op.read_profile(op.dumps_profile(profile)) == doc
    # Later film tracks draw above earlier ones: order is preserved.
    assert [t["name"] for t in film_tracks(profile)] == [
        "background", "picture", "reflection", "foreground", "titles",
        "music"]
    assert profile["children"][0]["name"] == "W"
    assert [s["name"] for s in profile["children"][1:]] == [
        "title-card@1", "snowfall@1", "window-reflections@3", "street@1",
        "cafe@7", "bus@1", "winter-landscape@2", "score@1"]


def test_winter_interior_envelope_and_body_speed():
    profile = op.write_profile(load(WINTER))
    picture = track_named(profile, "picture")
    # Hand composition (Sections 5.3, 6.1): the cafe body holds a
    # speed-2 clip in=48 dur=96, a 24-frame gap, then a clip dur=192.
    # The interior use (in 24, placed 288, speed 1) meets source
    # [96,240) then [0,192), so the native envelope is 0..240 even
    # though 288 frames are placed. The envelope cannot say where
    # the internal cut sits; metadata.p can.
    assert range_of(clip_of(picture, 1)) == (0.0, 240.0, 24.0)
    assert range_of(clip_of(picture, 0)) == (0.0, 192.0, 24.0)
    assert range_of(clip_of(picture, 2)) == (0.0, 240.0, 24.0)
    cafe_stack = next(s for s in profile["children"]
                      if s["name"] == "cafe@7")
    body = cafe_stack["children"][0]["children"]
    # Body clip "inside": in 48, consumed 96*2=192 source frames.
    assert range_of(body[0]) == (48.0, 192.0, 24.0)
    assert body[0]["metadata"]["p"]["speed"] == rat(2, "multiplier")
    assert body[1]["OTIO_SCHEMA"] == "Gap.1"
    assert range_of(body[1]) == (0.0, 24.0, 24.0)
    assert range_of(body[2]) == (0.0, 192.0, 24.0)
    # Derived trailing gaps appear only where the track sums short:
    # reflection (192+384 of 720) and titles (48+144 of 720).
    reflection = track_named(profile, "reflection")
    assert clip_of(reflection, 2)["name"] == "gap/trailing"
    assert range_of(clip_of(reflection, 2)) == (0.0, 144.0, 24.0)
    titles = track_named(profile, "titles")
    assert range_of(clip_of(titles, 2)) == (0.0, 528.0, 24.0)
    background = track_named(profile, "background")
    assert len(background["children"]) == 1


# ---------------------------------------------------------------------------
# Time warps and handles


def test_speed_2x_maps_to_right_placed_duration():
    doc = load(SPEED_VIEW)
    profile = op.write_profile(doc)
    clip = clip_of(track_named(profile, "main"), 0)
    # Placed 96 frames at 2x consumes 192 source frames (Section 5.3).
    assert range_of(clip) == (0.0, 192.0, 24.0)
    assert clip["source_range"]["duration"]["value"] == 192.0
    assert clip["metadata"]["p"]["duration"] == rat(96)
    assert clip["metadata"]["p"]["speed"] == rat(2, "multiplier")
    ref = clip["media_references"]["M"]
    assert ref["available_range"]["duration"]["value"] == 192.0
    back = op.read_profile(profile)
    assert back == doc
    placed = Fraction(int(back["film"]["tracks"][0]["items"][0]
                             ["duration"]["num"]))
    assert placed == 96
    assert back["film"]["duration"] == rat(96)
    # A stock reader sums consumed durations and sees 192, not 96.
    cut = op.readable_cut(profile)
    assert cut["tracks"][0]["duration_frames"] == 192.0
    assert cut["editable"] is True


def test_winter_2x_body_clip_placed_window():
    # Body clip "inside" places 96 parent frames and consumes 192
    # source frames; the use window over it is body [24,96).
    doc = load(WINTER)
    back = op.read_profile(op.write_profile(doc))
    cafe = next(d for d in back["definitions"] if d["id"] == "cafe")
    inside = cafe["body"]["items"][0]
    assert inside["duration"] == rat(96)
    assert inside["speed"] == rat(2, "multiplier")
    assert inside["in"] == rat(48)


# ---------------------------------------------------------------------------
# Example files committed under examples/interchange/


def test_committed_example_files():
    assert op.read_profile(EXAMPLES / "cafe.otio") == load(CAFE_BASIS)
    assert op.read_profile(EXAMPLES / "winter.otio") == load(WINTER)
    assert op.read_profile(EXAMPLES / "speed-2x.otio") == load(SPEED_VIEW)
    assert op.check_profile(EXAMPLES / "cafe.otio") == []
    assert op.check_profile(EXAMPLES / "winter.otio") == []
    flat = load(EXAMPLES / "cafe-flattened.otio")
    no_metadata_p(flat)
    assert op.check_profile(flat) != []
    cut = op.readable_cut(flat)
    assert cut["readable"] is True
    assert cut["editable"] is False
    assert [t["name"] for t in cut["tracks"]] == ["picture", "music"]


# ---------------------------------------------------------------------------
# Duplicated shot definitions, diverging or identical


def test_profile_duplicate_stacks_refused_before_resolution():
    profile = op.write_profile(load(CAFE_BASIS))
    identical = copy.deepcopy(profile)
    identical["children"].append(copy.deepcopy(profile["children"][1]))
    diags = op.check_profile(identical)
    assert [(d["code"], d.get("kind")) for d in diags] == [
        ("DEFINITION_CONFLICT", "identical_duplicate")]
    with pytest.raises(op.ProfileError) as caught:
        op.read_profile(identical)
    assert caught.value.code == "DEFINITION_CONFLICT"

    diverging = copy.deepcopy(profile)
    stack = copy.deepcopy(profile["children"][1])  # cafe@7
    stack["metadata"]["p"]["members"][0]["locator"] = "media/other.mov"
    clip = stack["children"][0]["children"][0]
    clip["media_references"]["A"]["target_url"] = "media/other.mov"
    diverging["children"].append(stack)
    diags = op.check_profile(diverging)
    assert [(d["code"], d.get("kind")) for d in diags] == [
        ("DEFINITION_CONFLICT", "conflicting_duplicate")]
    with pytest.raises(op.ProfileError):
        op.read_profile(diverging)


def test_writer_refuses_duplicated_definitions():
    doc = load(CAFE_BASIS)
    doc["definitions"].append(copy.deepcopy(doc["definitions"][0]))
    with pytest.raises(op.ProfileError) as caught:
        op.write_profile(doc)
    assert caught.value.code == "DEFINITION_CONFLICT"
    assert caught.value.diagnostic["kind"] == "identical_duplicate"
    changed = load(CAFE_BASIS)
    changed["definitions"].append(copy.deepcopy(changed["definitions"][0]))
    changed["definitions"][-1]["members"][0]["locator"] = "media/x.mov"
    with pytest.raises(op.ProfileError) as caught2:
        op.write_profile(changed)
    assert caught2.value.diagnostic["kind"] == "conflicting_duplicate"


# ---------------------------------------------------------------------------
# Flattened exports and the readable-cut / editable distinction


def test_flattened_export_is_never_labelled_editable():
    doc = load(TINY)
    flat = op.export_flattened(doc)
    assert flat["editable"] is False
    assert flat["editable_round_trip"] is False
    assert flat["lossless"] is False
    no_metadata_p(flat["profile"])
    report = flat["loss_report"]
    assert report["editable"] is False
    assert report["lossless"] is False
    classes = {(e["path"], e["feature"]): e["class"]
               for e in report["entries"]}
    # The pin that metadata.p carried is lost, not round-trippable.
    assert classes[("film/tracks[0]/items[0]/pins[0]", "pin")] == "export-only"
    with pytest.raises(op.ProfileError) as caught:
        op.read_profile(flat["profile"])
    assert caught.value.code == "INVALID_SCHEMA"
    assert op.check_profile(flat["profile"]) != []
    cut = op.readable_cut(flat["profile"])
    assert cut["readable"] is True
    assert cut["editable"] is False


def test_readable_cut_is_not_an_editable_round_trip():
    profile = op.write_profile(load(CAFE_BASIS))
    good = op.readable_cut(profile)
    assert good["editable"] is True
    assert [i["source_duration"] for i in good["tracks"][0]["items"]] == [
        72.0, 72.0]

    native_only = copy.deepcopy(profile)
    clip_of(track_named(native_only, "picture"), 1)[
        "source_range"]["duration"]["value"] = 48.0
    cut = op.readable_cut(native_only)
    # Stock sees the 48-frame lie; the checker refuses it.
    assert cut["tracks"][0]["items"][1]["source_duration"] == 48.0
    assert cut["editable"] is False
    assert any(d["code"] == "INVALID_SCHEMA" for d in cut["diagnostics"])

    stripped = copy.deepcopy(profile)
    clip_of(track_named(stripped, "picture"), 1)["metadata"] = {}
    cut2 = op.readable_cut(stripped)
    assert cut2["tracks"][0]["items"][1]["active_media_reference_key"] == "A"
    assert cut2["editable"] is False


# ---------------------------------------------------------------------------
# OCD-9c conflict cases repeated on the complex Winter fixture


def test_winter_native_only_trim_refused_original_retained(tmp_path):
    profile = op.write_profile(load(WINTER))
    conflict = copy.deepcopy(profile)
    interior = clip_of(track_named(conflict, "picture"), 1)
    assert interior["source_range"]["duration"]["value"] == 240.0
    interior["source_range"]["duration"]["value"] = 200.0
    before = copy.deepcopy(conflict)
    diags = op.check_profile(conflict)
    assert [d["code"] for d in diags] == ["INVALID_SCHEMA"]
    assert diags[0]["expected"] == 240.0
    assert diags[0]["actual"] == 200.0
    assert diags[0]["path"].endswith("/source_range/duration/value")
    with pytest.raises(op.ProfileError):
        op.read_profile(conflict)
    assert conflict == before  # rejected import retains the input
    assert op.read_profile(profile) == load(WINTER)
    path = tmp_path / "winter-native-only.otio"
    path.write_text(op.dumps_profile(conflict), encoding="utf-8")
    raw_before = path.read_bytes()
    with pytest.raises(op.ProfileError):
        op.read_profile(path)
    assert path.read_bytes() == raw_before


def test_winter_stripped_metadata_refused_original_retained(tmp_path):
    profile = op.write_profile(load(WINTER))
    stripped = copy.deepcopy(profile)
    score = clip_of(track_named(stripped, "music"), 0)
    assert score["metadata"]["p"]["extensions"] == {"acme.notes": {"rough": True}}
    score["metadata"] = {}
    before = copy.deepcopy(stripped)
    diags = op.check_profile(stripped)
    assert [d["code"] for d in diags] == ["INVALID_SCHEMA"]
    assert diags[0]["path"] == "children[0]/tracks/children[5]/children[0]"
    assert diags[0]["actual"] == "metadata.p absent"
    with pytest.raises(op.ProfileError):
        op.read_profile(stripped)
    assert stripped == before
    cut = op.readable_cut(stripped)
    assert cut["readable"] is True and cut["editable"] is False
    assert cut["tracks"][5]["items"][0]["active_media_reference_key"] == "music"
    path = tmp_path / "winter-stripped.otio"
    path.write_text(op.dumps_profile(stripped), encoding="utf-8")
    raw_before = path.read_bytes()
    with pytest.raises(op.ProfileError):
        op.read_profile(path)
    assert path.read_bytes() == raw_before


def test_cafe_stripped_pin_refused():
    profile = op.write_profile(load(TINY))
    pinned = clip_of(track_named(profile, "picture"), 0)
    assert pinned["metadata"]["p"]["pins"][0]["digest"].startswith("sha256:")
    stripped = copy.deepcopy(profile)
    clip_of(track_named(stripped, "picture"), 0)["metadata"] = {}
    diags = op.check_profile(stripped)
    assert [d["path"] for d in diags] == [
        "children[0]/tracks/children[0]/children[0]"]
    with pytest.raises(op.ProfileError):
        op.read_profile(stripped)
    cut = op.readable_cut(stripped)
    assert cut["tracks"][0]["items"][0]["active_media_reference_key"] == "A"
    assert cut["editable"] is False


# ---------------------------------------------------------------------------
# Independent external edit of the OTIO JSON


def _time(value):
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": value}


def _trailing_gap(duration):
    return {
        "OTIO_SCHEMA": "Gap.1", "name": "gap/trailing",
        "source_range": {"OTIO_SCHEMA": "TimeRange.1",
                         "start_time": _time(0.0),
                         "duration": _time(duration)},
        "effects": [], "markers": [], "enabled": True, "color": None,
        "metadata": {"p": {"item_id": "gap/trailing", "kind": "gap",
                           "derived": True}},
    }


def test_independent_external_edit():
    doc = load(CAFE_BASIS)
    edited_profile = op.write_profile(doc)
    picture = track_named(edited_profile, "picture")
    u2 = clip_of(picture, 1)
    # An external tool trims u2 72 -> 60 in metadata.p, mirrors the
    # native range, and appends the derived trailing gap itself.
    u2["metadata"]["p"]["duration"] = rat(60)
    u2["source_range"]["duration"]["value"] = 60.0
    assert u2["metadata"]["p"]["name"] == "Café"
    picture["children"].insert(2, _trailing_gap(12.0))
    expected = copy.deepcopy(doc)
    expected["film"]["tracks"][0]["items"][1]["duration"] = rat(60)
    assert op.check_profile(edited_profile) == []
    assert op.read_profile(edited_profile) == expected
    cut = op.readable_cut(edited_profile)
    assert cut["editable"] is True
    assert [i["source_duration"] for i in cut["tracks"][0]["items"]] == [
        72.0, 60.0, 12.0]

    # The same edit forgetting the derived gap is a native mismatch.
    incomplete = copy.deepcopy(edited_profile)
    del track_named(incomplete, "picture")["children"][2]
    assert op.check_profile(incomplete) != []
    with pytest.raises(op.ProfileError):
        op.read_profile(incomplete)


# ---------------------------------------------------------------------------
# Loss report and the committed matrix


def _classes(report):
    return {(e["path"], e["feature"]): e["class"] for e in report["entries"]}


def test_loss_report_classifications():
    cafe = _classes(op.loss_report(load(CAFE_BASIS)))
    assert cafe[("title", "title")] == "requires-convention"
    assert cafe[("clock/fps", "clock")] == "requires-convention"
    assert cafe[("film/tracks", "track-order")] == "exact"
    assert cafe[("film/tracks[0]/items", "item-order")] == "exact"
    assert cafe[("film/tracks[0]/items[0]/speed", "speed")] \
        == "requires-convention"
    assert cafe[("film/tracks[1]/items[0]/effects", "effect")] \
        == "requires-convention"
    assert cafe[("film/tracks[0]/items[1]/note", "note")] \
        == "requires-convention"
    assert cafe[("film/tracks[0]/items[1]/extensions", "extensions")] \
        == "requires-convention"
    assert cafe[("defaults[0]", "default")] == "requires-convention"

    tiny = _classes(op.loss_report(load(TINY)))
    assert tiny[("film/tracks[0]/items[0]/pins[0]", "pin")] \
        == "requires-convention"
    assert tiny[("film/tracks[0]", "derived-gap")] == "requires-convention"

    winter = _classes(op.loss_report(load(WINTER)))
    assert winter[("film/tracks[1]/items[1]", "internal-cuts")] \
        == "requires-convention"
    assert winter[("definitions[4]/body/items[0]/duration",
                    "placed-duration")] == "requires-convention"
    assert winter[("definitions[4]/body/items[1]/duration",
                    "gap-duration")] == "exact"
    assert winter[("film/tracks[2]/items[0]/duration", "gap-duration")] \
        == "exact"
    assert winter[("film/tracks[4]", "derived-gap")] == "requires-convention"

    speed = op.loss_report(load(SPEED_VIEW))
    assert _classes(speed)[("film/tracks[0]/items[0]/duration",
                             "placed-duration")] == "requires-convention"
    assert speed["editable"] is True and speed["lossless"] is False

    flat = _classes(op.loss_report(load(CAFE_BASIS), flattened=True))
    assert flat[("film/tracks[0]/items[1]/note", "note")] == "export-only"
    assert flat[("film/tracks", "track-order")] == "exact"


MATRIX_EXPECTED = [
    ("track-order", "exact"), ("item-order", "exact"),
    ("title", "requires-convention"), ("display-name", "requires-convention"),
    ("clock", "requires-convention"), ("member", "requires-convention"),
    ("default", "requires-convention"), ("selection", "requires-convention"),
    ("pin", "requires-convention"), ("speed", "requires-convention"),
    ("placed-duration", "requires-convention"),
    ("source-range", "requires-convention"),
    ("internal-cuts", "requires-convention"),
    ("handles", "requires-convention"), ("derived-gap", "requires-convention"),
    ("note", "requires-convention"), ("extensions", "requires-convention"),
    ("effect", "requires-convention"), ("status", "requires-convention"),
]


def test_matrix_md_matches_classifications():
    lines = (EXAMPLES / "MATRIX.md").read_text(encoding="utf-8").splitlines()
    for feature, klass in MATRIX_EXPECTED:
        assert any(f"`{feature}`" in line and klass in line
                   for line in lines), (feature, klass)
    assert any("`gap-duration`" in line and "exact" in line for line in lines)
    assert any("Flattened OTIO JSON" in line for line in lines)
    assert any("never labelled editable" in line for line in lines)
    for word in ("export-only", "refused"):
        assert word in "\n".join(lines)


# ---------------------------------------------------------------------------
# Strict JSON, unresolved placeholders, optional presence


def test_strict_json_in_and_out(tmp_path):
    good = (EXAMPLES / "cafe.otio").read_text(encoding="utf-8")
    dup = good.replace('"schema_version": 0,',
                       '"schema_version": 0, "schema_version": 0,', 1)
    assert dup != good
    path = tmp_path / "dup.otio"
    path.write_text(dup, encoding="utf-8")
    with pytest.raises(op.ProfileError) as caught:
        op.read_profile(path)
    assert caught.value.code == "INVALID_SCHEMA"
    assert op.check_profile(path)[0]["code"] == "INVALID_SCHEMA"

    nan = good.replace('"value": 72.0', '"value": NaN', 1)
    assert nan != good
    path2 = tmp_path / "nan.otio"
    path2.write_text(nan, encoding="utf-8")
    with pytest.raises(op.ProfileError) as caught2:
        op.read_profile(path2)
    assert caught2.value.code == "INVALID_SCHEMA"

    profile = op.write_profile(load(CAFE_BASIS))
    clip_of(track_named(profile, "picture"), 0)["metadata"]["p"][
        "extensions"] = {"vendor.bad": float("nan")}
    with pytest.raises(op.ProfileError) as caught3:
        op.dumps_profile(profile)
    assert caught3.value.code == "INVALID_SCHEMA"


def test_unresolved_use_uses_missing_reference_placeholder():
    doc = load(SPEED_VIEW)
    doc["defaults"] = []
    profile = op.write_profile(doc)
    clip = clip_of(track_named(profile, "main"), 0)
    assert clip["active_media_reference_key"] == "DEFAULT_MEDIA"
    ref = clip["media_references"]["DEFAULT_MEDIA"]
    assert ref["OTIO_SCHEMA"] == "MissingReference.1"
    assert ref["metadata"] == {}
    assert ref["available_range"] is None
    assert range_of(clip) == (0.0, 96.0, 24.0)
    assert op.check_profile(profile) == []
    assert op.read_profile(profile) == doc


def test_optional_presence_round_trips():
    variants = []
    no_title = load(CAFE_BASIS)
    del no_title["title"]
    variants.append(no_title)
    assert op.write_profile(no_title)["name"] == "doc/cafe-twice"

    empty_note = load(CAFE_BASIS)
    u1 = empty_note["film"]["tracks"][0]["items"][0]
    u1.update(note="", status="output", effects=[], selections=[])
    variants.append(empty_note)

    explicit = load(CAFE_BASIS)
    explicit["film"]["extensions"] = {"vendor.flag": [None, False, 0, "", []]}
    explicit["film"]["tracks"][1]["status"] = "output"
    variants.append(explicit)

    null_pin = load(TINY)
    null_pin["film"]["tracks"][0]["items"][0]["pins"][0]["digest"] = None
    variants.append(null_pin)
    pin_profile = op.write_profile(null_pin)
    pinned = clip_of(track_named(pin_profile, "picture"), 0)
    assert pinned["active_media_reference_key"] == "DEFAULT_MEDIA"
    assert pinned["metadata"]["p"]["pins"][0]["digest"] is None

    for doc in variants:
        assert op.read_profile(op.write_profile(doc)) == doc
        assert op.check_profile(op.write_profile(doc)) == []


# ---------------------------------------------------------------------------
# Refused exports, capability preservation, input immutability


def test_nesting_too_deep_export_refused():
    doc = load(SPEED_VIEW)
    doc["definitions"][0]["body"]["items"][0] = {
        "item_id": "c1", "kind": "use", "definition": "other-shot",
        "in": rat(0), "duration": rat(10), "speed": rat(1, "multiplier"),
    }
    with pytest.raises(op.ProfileError) as caught:
        op.write_profile(doc)
    assert caught.value.code == "NESTING_TOO_DEEP"
    with pytest.raises(op.ProfileError):
        op.export_flattened(doc)


def test_unknown_effect_preserved_capability_reported():
    doc = load(SPEED_VIEW)
    doc["film"]["tracks"][0]["items"][0]["effects"] = [{
        "id": "grade-1", "kind": "color-grade", "family": "picture",
        "value": rat(1, "linear"), "enabled": True,
    }]
    profile = op.write_profile(doc)
    assert op.read_profile(profile) == doc
    assert op.check_profile(profile) == []
    report = op.loss_report(doc)
    codes = [d["code"] for d in report["capability_diagnostics"]]
    assert codes == ["UNSUPPORTED_EFFECT"]
    clip = clip_of(track_named(profile, "main"), 0)
    assert clip["effects"] == []  # native stays empty; p carries it
    assert clip["metadata"]["p"]["effects"][0]["kind"] == "color-grade"


def test_inputs_are_never_mutated():
    doc = load(WINTER)
    doc_before = copy.deepcopy(doc)
    profile = op.write_profile(doc)
    op.loss_report(doc)
    op.export_flattened(doc)
    assert doc == doc_before
    profile_before = copy.deepcopy(profile)
    assert op.read_profile(profile) == doc_before
    op.check_profile(profile)
    op.readable_cut(profile)
    op.dumps_profile(profile)
    assert profile == profile_before


# ---------------------------------------------------------------------------
# UF-1 CLI, item A foreign metadata, item B pinned Winter, item C matrix cells


def _otio_cli(*argv):
    return subprocess.run(
        [sys.executable, "-m", "open_timeline.otio_profile", *argv],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def test_uf1_otio_profile_cli_write_check_read_export_flattened(tmp_path):
    winter_otio = (EXAMPLES / "winter.otio").read_text(encoding="utf-8")
    proc = _otio_cli("write", str(WINTER))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == winter_otio
    out = tmp_path / "winter.otio"
    proc = _otio_cli("write", str(WINTER), "-o", str(out))
    assert proc.returncode == 0 and proc.stdout == ""
    assert out.read_text(encoding="utf-8") == winter_otio

    proc = _otio_cli("check", str(EXAMPLES / "winter.otio"))
    assert (proc.returncode, proc.stdout.strip()) == (0, "valid")
    proc = _otio_cli("check", str(EXAMPLES / "cafe-flattened.otio"))
    assert proc.returncode == 1
    assert {d["code"] for d in json.loads(proc.stderr)} == {"INVALID_SCHEMA"}

    proc = _otio_cli("read", str(EXAMPLES / "winter.otio"))
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == load(WINTER)
    view_out = tmp_path / "winter.json"
    proc = _otio_cli("read", str(EXAMPLES / "winter.otio"), "-o",
                     str(view_out))
    assert proc.returncode == 0
    assert json.loads(view_out.read_text(encoding="utf-8")) == load(WINTER)

    flat_out = tmp_path / "cafe-flat.otio"
    proc = _otio_cli("export-flattened", str(TINY), "-o", str(flat_out))
    assert proc.returncode == 0
    flat = json.loads(flat_out.read_text(encoding="utf-8"))
    no_metadata_p(flat)
    assert op.check_profile(flat) != []

    proc = _otio_cli("check", str(tmp_path / "missing.otio"))
    assert proc.returncode == 2
    assert json.loads(proc.stderr)[0]["code"] == "INVALID_SCHEMA"
    proc = _otio_cli()
    assert proc.returncode == 2 and proc.stdout == ""

    bad = tmp_path / "bad.json"
    doc = load(TINY)
    doc["schema_version"] = 9
    bad.write_text(json.dumps(doc), encoding="utf-8")
    refused_out = tmp_path / "bad.otio"
    proc = _otio_cli("write", str(bad), "-o", str(refused_out))
    assert proc.returncode == 1
    assert not refused_out.exists()


def test_item_a_foreign_native_metadata_on_clip_is_refused():
    profile = op.write_profile(load(CAFE_BASIS))
    clip = clip_of(track_named(profile, "picture"), 0)
    clip["metadata"]["resolve"] = {"source": "foreign"}
    diags = op.check_profile(profile)
    assert [(d["stage"], d["code"]) for d in diags] == [
        ("operation", "PRESERVATION_REQUIRED")]
    assert diags[0]["path"].endswith("/metadata/resolve")
    with pytest.raises(op.ProfileError) as caught:
        op.read_profile(profile)
    assert caught.value.code == "PRESERVATION_REQUIRED"
    assert op.readable_cut(profile)["editable"] is False


def test_foreign_native_metadata_on_gap_track_timeline_is_refused():
    # Foreign metadata is refused on every profile node kind, not
    # only on clips: Gap.1, Track.1 and Timeline.1 included (OCD-11c).
    for label, mutate in (
        ("gap", lambda p: clip_of(track_named(p, "reflection"), 0)
         ["metadata"].update({"resolve": {"source": "foreign"}})),
        ("track", lambda p: track_named(p, "picture")
         ["metadata"].update({"resolve": {"source": "foreign"}})),
        ("timeline", lambda p: p["children"][0]
         ["metadata"].update({"resolve": {"source": "foreign"}})),
    ):
        profile = op.write_profile(load(WINTER))
        mutate(profile)
        diags = op.check_profile(profile)
        assert [(d["stage"], d["code"]) for d in diags] == [
            ("operation", "PRESERVATION_REQUIRED")], label
        assert diags[0]["path"].endswith("/metadata/resolve"), label
        with pytest.raises(op.ProfileError):
            op.read_profile(profile)


def test_foreign_native_metadata_on_stack_is_refused():
    profile = op.write_profile(load(CAFE_BASIS))
    stack = profile["children"][0]["tracks"]
    assert stack["OTIO_SCHEMA"] == "Stack.1"
    stack["metadata"]["resolve"] = {"source": "foreign"}
    diags = op.check_profile(profile)
    assert [(d["stage"], d["code"]) for d in diags] == [
        ("operation", "PRESERVATION_REQUIRED")]
    assert diags[0]["path"].endswith("/metadata/resolve")
    with pytest.raises(op.ProfileError) as caught:
        op.read_profile(profile)
    assert caught.value.code == "PRESERVATION_REQUIRED"
    assert op.readable_cut(profile)["editable"] is False


def test_foreign_native_metadata_on_serializable_collection_is_refused():
    profile = op.write_profile(load(CAFE_BASIS))
    assert profile["OTIO_SCHEMA"] == "SerializableCollection.1"
    profile["metadata"]["resolve"] = {"source": "foreign"}
    diags = op.check_profile(profile)
    assert [(d["stage"], d["code"]) for d in diags] == [
        ("operation", "PRESERVATION_REQUIRED")]
    assert diags[0]["path"] == "metadata/resolve"
    with pytest.raises(op.ProfileError) as caught:
        op.read_profile(profile)
    assert caught.value.code == "PRESERVATION_REQUIRED"
    assert op.readable_cut(profile)["editable"] is False


def test_foreign_native_metadata_on_external_reference_is_refused():
    profile = op.write_profile(load(CAFE_BASIS))
    clip = clip_of(track_named(profile, "picture"), 0)
    ref = clip["media_references"]["A"]
    assert ref["OTIO_SCHEMA"] == "ExternalReference.1"
    ref["metadata"]["resolve"] = {"source": "foreign"}
    diags = op.check_profile(profile)
    assert [(d["stage"], d["code"]) for d in diags] == [
        ("operation", "PRESERVATION_REQUIRED")]
    assert diags[0]["path"].endswith("/metadata/resolve")
    assert "media_references" in diags[0]["path"]
    with pytest.raises(op.ProfileError) as caught:
        op.read_profile(profile)
    assert caught.value.code == "PRESERVATION_REQUIRED"
    assert op.readable_cut(profile)["editable"] is False


def test_otio_cli_output_exists_refused_unless_overwrite(tmp_path):
    out = tmp_path / "winter.otio"
    out.write_text("keep me", encoding="utf-8")
    proc = _otio_cli("write", str(WINTER), "-o", str(out))
    assert proc.returncode == 1
    assert out.read_text(encoding="utf-8") == "keep me"
    diags = json.loads(proc.stderr)
    assert [d["code"] for d in diags] == ["PRESERVATION_REQUIRED"]
    proc = _otio_cli("write", str(WINTER), "-o", str(out), "--overwrite")
    assert proc.returncode == 0, proc.stderr
    assert out.read_text(encoding="utf-8") == \
        (EXAMPLES / "winter.otio").read_text(encoding="utf-8")


def test_item_b_winter_pinned_fixture_stripped_pin_refused():
    pinned = load(EXAMPLES / "winter-pinned.json")
    interior = pinned["film"]["tracks"][1]["items"][1]
    assert interior["item_id"] == "interior"
    assert interior["pins"] == [{
        "family": "picture", "definition": "cafe", "revision": 7,
        "member": "cafe-v7",
        "digest": "sha256:6a6d6a69faa84ad21c9f750d8ead745ffddbfc868beff7b13d1707726553c18c",
    }]
    profile = load(EXAMPLES / "winter-pinned.otio")
    assert op.check_profile(profile) == []
    assert op.read_profile(profile) == pinned
    clip = clip_of(track_named(profile, "picture"), 1)
    assert clip["metadata"]["p"]["pins"] == interior["pins"]
    stripped = copy.deepcopy(profile)
    clip_of(track_named(stripped, "picture"), 1)["metadata"] = {}
    diags = op.check_profile(stripped)
    assert [d["code"] for d in diags] == ["INVALID_SCHEMA"]
    assert diags[0]["path"] == "children[0]/tracks/children[1]/children[1]"
    assert diags[0]["actual"] == "metadata.p absent"
    with pytest.raises(op.ProfileError):
        op.read_profile(stripped)


def test_item_c_matrix_cells_flattened_handles_and_non_frame_exact_gaps():
    winter_flat = _classes(op.loss_report(load(WINTER), flattened=True))
    # Flattened item-order stays exact on every track.
    assert winter_flat[("film/tracks[0]/items", "item-order")] == "exact"
    assert winter_flat[("film/tracks[1]/items", "item-order")] == "exact"
    assert winter_flat[("film/tracks[5]/items", "item-order")] == "exact"
    # Flattened frame-exact gap durations stay exact.
    assert winter_flat[("film/tracks[2]/items[0]/duration",
                         "gap-duration")] == "exact"
    assert winter_flat[("definitions[4]/body/items[1]/duration",
                         "gap-duration")] == "exact"
    # Handles row: requires-convention in the profile, export-only flattened.
    winter = _classes(op.loss_report(load(WINTER)))
    assert winter[("film/tracks[1]/items[1]", "handles")] == \
        "requires-convention"
    assert winter_flat[("film/tracks[1]/items[1]", "handles")] == "export-only"
    cafe = _classes(op.loss_report(load(CAFE_BASIS)))
    assert cafe[("film/tracks[0]/items[0]", "handles")] == "requires-convention"

    # Non-frame-exact authored gap (1/3 frame): requires-convention in
    # the profile and export-only when flattened, never exact.
    doc = load(SPEED_VIEW)
    items = doc["film"]["tracks"][0]["items"]
    items[0]["duration"] = {"num": "287", "den": "3", "unit": "frames"}
    items.insert(0, {"item_id": "lead", "kind": "gap",
                     "duration": {"num": "1", "den": "3", "unit": "frames"}})
    assert op.read_profile(op.write_profile(doc)) == doc
    gap_path = "film/tracks[0]/items[0]/duration"
    assert _classes(op.loss_report(doc))[(gap_path, "gap-duration")] == \
        "requires-convention"
    assert _classes(op.loss_report(doc, flattened=True))[
        (gap_path, "gap-duration")] == "export-only"


# ---------------------------------------------------------------------------
# Stock OTIO 0.18.1 (guarded; hosted CI skips)


def test_stock_otio_opens_and_round_trips():
    otio = pytest.importorskip("opentimelineio")
    expectations = {
        "cafe.otio": (CAFE_BASIS, 144.0),
        "winter.otio": (WINTER, 720.0),
        "speed-2x.otio": (SPEED_VIEW, 192.0),
    }
    for name, (view_path, duration) in expectations.items():
        path = EXAMPLES / name
        obj = otio.adapters.read_from_file(str(path), adapter_name="otio_json")
        timeline = obj[0]
        assert float(timeline.duration().value) == duration
        text = otio.adapters.write_to_string(obj, adapter_name="otio_json")
        via_stock = json.loads(text)
        assert op.read_profile(via_stock) == load(view_path)
        assert op.check_profile(via_stock) == []
    cafe = otio.adapters.read_from_file(
        str(EXAMPLES / "cafe.otio"), adapter_name="otio_json")
    picture, music = cafe[0].tracks
    assert [float(c.source_range.duration.value) for c in picture] == [
        72.0, 72.0]
    assert float(music.duration().value) == 144.0
    winter = otio.adapters.read_from_file(
        str(EXAMPLES / "winter.otio"), adapter_name="otio_json")
    assert [t.name for t in winter[0].tracks] == [
        "background", "picture", "reflection", "foreground", "titles",
        "music"]
    assert [float(c.source_range.duration.value)
            for c in winter[0].tracks[1]] == [192.0, 240.0, 240.0]
