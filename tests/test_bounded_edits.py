"""Bounded, atomic timeline edits (contract Sections 12, 6 and 11).

Proofs: the Café corpus (Step T then Step P equals ``examples/tiny.json``),
dry runs, exact Section 12.3 refusals, all-or-nothing batches, gap
arithmetic, and the command line.
"""

import copy
import json
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from open_timeline import edit
from open_timeline import inspect
from open_timeline import text

ROOT = Path(__file__).resolve().parents[1]
BASIS = ROOT / "corpus/cafe/inputs/basis.json"
TINY = ROOT / "examples/tiny.json"
TRIM = ROOT / "corpus/cafe/ops/trim.json"
PIN = ROOT / "corpus/cafe/ops/pin.json"
PROFILE = "provisional.open-timeline/otio-profile@0"
U2 = "C0/picture/u2"
TRAILING = "C0/picture/gap/trailing"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def trim_request(**changes):
    request = read(TRIM)
    request["operations"][0].update(changes)
    return request


def frames(count):
    return {"num": str(count), "den": "1", "unit": "frames"}


def gapped():
    """Basis with room and explicit gaps: ``u1, g1(12), u2, g2(6)``.

    Film duration 300 frames; the derived trailing gap is ``[162, 300)``.
    """
    doc = read(BASIS)
    doc["film"]["duration"] = frames(300)
    picture = doc["film"]["tracks"][0]["items"]
    u1, u2 = picture
    picture[:] = [u1, {"item_id": "g1", "kind": "gap", "duration": frames(12)},
                  u2, {"item_id": "g2", "kind": "gap", "duration": frames(6)}]
    return doc


def durations(doc):
    return [(item["item_id"], int(item["duration"]["num"])
             / int(item["duration"]["den"]))
            for item in doc["film"]["tracks"][0]["items"]]


def film_range(doc, placement):
    return inspect.uses(doc, placement=placement)["matches"][0]["film_range"]


def picture_at(doc, frame):
    return [c for c in inspect.at_frame(doc, frame)["contributors"]
            if c["family"] == "picture"]


def audio_at(doc, frame):
    return [c for c in inspect.at_frame(doc, frame)["contributors"]
            if c["family"] == "audio"]


# ---------------------------------------------------------------------------
# Café evidence
# ---------------------------------------------------------------------------

def test_cafe_twice_trim_then_pin_equals_tiny_json():
    step_t = edit.apply(BASIS, read(TRIM))
    assert step_t.status == "applied"
    assert step_t.response["results"] == [{
        "id": "op1", "status": "applied",
        "changed_ids": [TRAILING, U2],
        "windows": [window(U2, (72, 144), (72, 132))], "diagnostics": []}]
    # The proposal is the corpus's expected view for Step T.
    assert edit.diff(read(ROOT / "corpus/cafe/expected/trim.json")["view"],
                     step_t.document) == []
    assert film_range(step_t.document, U2) == {"start": 72, "end": 132,
                                               "unit": "frames"}

    step_p = edit.apply(step_t.document, read(PIN))
    assert step_p.status == "applied"
    assert [result["changed_ids"] for result in step_p.response["results"]] \
        == [["C0/picture/u1"], ["defaults/cafe/picture"]]
    assert edit.diff(step_p.document, TINY) == []
    assert step_p.text == text.format_document(read(TINY))


def test_trailing_gap_is_black_and_music_is_untouched():
    before = read(BASIS)
    after = edit.apply(before, read(TRIM)).document
    tail = picture_at(after, 138)[0]
    assert (tail["placement"], tail["derived"], tail["fill"]) \
        == (TRAILING, True, "black")
    assert tail["film_range"] == {"start": 132, "end": 144, "unit": "frames"}
    assert picture_at(after, 131)[0]["placement"] == U2
    for frame in (0, 100, 131, 138, 143):
        assert audio_at(after, frame) == audio_at(before, frame)
    assert inspect.at_frame(after, 144)["in_range"] is False


def test_response_shape_is_exact_section_12_3():
    applied = edit.apply(BASIS, read(TRIM))
    response = applied.response
    assert set(response) == {"schema_version", "profile_id", "basis",
                             "status", "results", "patch", "omissions"}
    assert (response["schema_version"], response["profile_id"],
            response["status"], response["omissions"]) \
        == (0, PROFILE, "applied", [])
    assert response["basis"] == {"document_id": "doc/cafe-twice",
                                 "basis_id": "C0"}
    assert set(response["results"][0]) == {"id", "status", "changed_ids",
                                           "windows", "diagnostics"}
    assert response["patch"] == [{
        "path": "film/tracks[0]/items[1]/duration",
        "before": frames(72), "after": frames(60)}]


def test_dry_run_previews_the_same_patch_and_writes_nothing(tmp_path):
    path = tmp_path / "basis.json"
    original = BASIS.read_bytes()
    path.write_bytes(original)
    applied = edit.apply(path, read(TRIM))
    preview = edit.apply(path, read(TRIM), dry_run=True)
    assert preview.status == "previewed"
    assert preview.document == applied.document
    assert preview.text == applied.text
    expected = copy.deepcopy(applied.response)
    expected["status"] = expected["results"][0]["status"] = "previewed"
    assert preview.response == expected
    assert path.read_bytes() == original


def test_section_12_3_refusal_example_is_reproduced_exactly():
    spec = (ROOT / "spec/contract.md").read_text(encoding="utf-8")
    block = re.search(r"```json\n(.*?)```",
                      spec[spec.index("## 12.3"):], re.S).group(1)
    stale = edit.apply(TINY, read(TRIM))
    assert stale.status == "refused"
    assert stale.response == json.loads(block)
    assert stale.document is None and stale.text is None


def test_callable_trim_derives_the_duration_from_the_end():
    result = edit.trim(BASIS, U2, 132)
    assert result.status == "applied"
    assert result.response["results"][0]["changed_ids"] == [TRAILING, U2]
    assert result.response["results"][0]["windows"] \
        == [window(U2, (72, 144), (72, 132))]
    assert film_range(result.document, U2)["end"] == 132
    # The same end as a wire rational and as an exact fraction.
    assert edit.trim(BASIS, U2, {"num": "264", "den": "2",
                                 "unit": "frames"}).document == result.document
    assert edit.trim(BASIS, U2, Fraction(132)).document == result.document
    assert edit.trim(BASIS, U2, 132, expected_end=144).document \
        == result.document


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

def test_stale_basis_and_expected_reads_are_refused():
    wrong = trim_request()
    wrong["basis"]["document_id"] = "doc/other"
    stale = edit.apply(BASIS, wrong)
    assert stale.status == "refused"
    assert stale.diagnostics == [{
        "stage": "operation", "code": "STALE_BASIS", "operation_index": 0,
        "path": "basis/document_id", "expected": "doc/cafe-twice",
        "actual": "doc/other", "remedy": "re-inspect and reissue the batch"}]
    assert stale.response["patch"] is None

    read_fault = trim_request()
    read_fault["expected_reads"] = [{"path": "film/tracks[0]/items[1]/duration",
                                      "value": frames(60)}]
    stale = edit.apply(BASIS, read_fault)
    assert [d["code"] for d in stale.diagnostics] == ["STALE_BASIS"]
    assert stale.diagnostics[0]["path"] == "film/tracks[0]/items[1]/duration"
    assert stale.diagnostics[0]["expected"] == frames(60)
    assert stale.diagnostics[0]["actual"] == frames(72)


def test_name_targets_are_ambiguous_or_missing():
    ambiguous = edit.apply(BASIS, trim_request(target="Café"))
    assert ambiguous.status == "refused"
    assert ambiguous.diagnostics == [{
        "stage": "operation", "code": "AMBIGUOUS_TARGET", "operation_index": 0,
        "path": "target", "expected": ["C0/picture/u1", U2],
        "actual": "Café", "remedy": "address the placement path, not the "
        "display name"}]
    missing = edit.apply(BASIS, trim_request(target="C0/picture/nowhere"))
    assert [d["code"] for d in missing.diagnostics] == ["MISSING_MEDIA"]
    assert missing.response["results"][0]["changed_ids"] == []


def test_out_of_range_trims_are_refused():
    negative = edit.apply(BASIS, trim_request(duration=frames(-1)))
    assert negative.status == "refused"
    assert [(d["code"], d["path"]) for d in negative.diagnostics] \
        == [("INVALID_RANGE", "operations[0]/duration")]

    roomy = read(BASIS)
    roomy["film"]["duration"] = frames(300)
    beyond_member = edit.trim(roomy, U2, 272)
    assert beyond_member.status == "refused"
    diagnostic = beyond_member.diagnostics[0]
    assert (diagnostic["stage"], diagnostic["code"], diagnostic["path"]) \
        == ("resolution", "RANGE_EXCEEDS_MEMBER", U2)

    beyond_film = edit.trim(BASIS, U2, 160)
    assert beyond_film.status == "refused"
    assert [(d["stage"], d["code"], d["operation_index"])
            for d in beyond_film.diagnostics] == [("time", "INVALID_TIME", 0)]


def test_float_times_and_stale_ends_are_refused():
    for bad in (132.0, True, "132", None):
        refused = edit.trim(BASIS, U2, bad)
        assert refused.status == "refused"
        assert [(d["code"], d["path"]) for d in refused.diagnostics] \
            == [("INVALID_RANGE", "operations[0]/end")]
    stale = edit.trim(BASIS, U2, 132, expected_end=120)
    assert stale.status == "refused"
    assert stale.diagnostics == [{
        "stage": "operation", "code": "STALE_BASIS", "operation_index": 0,
        "path": "film/tracks[0]/items[1]",
        "expected": frames(120), "actual": frames(144),
        "remedy": "re-inspect and reissue the batch"}]
    assert edit.trim(BASIS, "C0/picture/nowhere", 132).diagnostics[0]["code"] \
        == "MISSING_MEDIA"

def seconds(count):
    return {"num": str(count), "den": "1", "unit": "seconds"}


def stale_end(source, target, expected_end, end=132):
    return edit.trim(source, target, end, expected_end=expected_end).diagnostics


def test_trim_stale_basis_reports_the_ends_in_the_caller_units():
    def stale(path, expected, actual):
        return [{"stage": "operation", "code": "STALE_BASIS",
                 "operation_index": 0, "path": path, "expected": expected,
                 "actual": actual, "remedy": "re-inspect and reissue the batch"}]

    item, score_item = "film/tracks[0]/items[1]", "film/tracks[1]/items[0]"
    # u2 spans [72, 144) frames. A use whose duration is authored in
    # seconds still has its end reported in the caller's unit: frames for
    # a bare number (the track's native unit), seconds when written so.
    soft = read(BASIS)
    soft["film"]["tracks"][0]["items"][1]["duration"] = seconds(3)
    assert stale_end(soft, U2, 120) \
        == stale(item, frames(120), frames(144))
    assert stale_end(soft, U2, seconds(5)) \
        == stale(item, seconds(5), seconds(6))
    assert stale_end(soft, U2, {"num": "264", "den": "2", "unit": "frames"}) \
        == stale(item, frames(132), frames(144))
    assert stale_end(BASIS, U2, seconds(5)) \
        == stale(item, seconds(5), seconds(6))
    assert stale_end(BASIS, U2, Fraction(144)) == []  # the actual end
    # An audio track computes in samples: bare numbers are samples.
    score = "C0/music/score"
    assert stale_end(BASIS, score, Fraction(144000), end=200000) \
        == stale(score_item,
                 {"num": "144000", "den": "1", "unit": "samples"},
                 {"num": "288000", "den": "1", "unit": "samples"})
    assert stale_end(BASIS, score, seconds(2), end=seconds(5)) \
        == stale(score_item, seconds(2), seconds(6))
    assert stale_end(BASIS, score, {"num": "72", "den": "1", "unit": "frames"},
                    end=200000) == stale(score_item, frames(72), frames(144))


def test_failing_second_operation_leaves_no_partial_application():
    doc = read(BASIS)
    untouched = copy.deepcopy(doc)
    request = trim_request()
    request["operations"].append({
        "id": "op2", "op": "trim_use", "target": U2,
        "expected_duration": frames(72), "duration": frames(12)})
    result = edit.apply(doc, request)
    assert result.status == "refused" and result.document is None
    assert result.response["patch"] is None
    assert [(r["id"], r["status"], r["changed_ids"], len(r["diagnostics"]))
            for r in result.response["results"]] \
        == [("op1", "refused", [], 0), ("op2", "refused", [], 1)]
    assert result.diagnostics[0]["operation_index"] == 1
    assert result.diagnostics[0]["actual"] == frames(60)
    assert doc == untouched


def test_wire_catalogue_is_unchanged():
    assert edit.WIRE_OPERATIONS == ("annotate", "clear_pin", "set_default",
                                    "set_pin", "trim_use")
    refused = edit.apply(BASIS, trim_request(op="move_use"))
    assert refused.status == "refused"
    assert refused.diagnostics == [{
        "stage": "operation", "code": "INVALID_SCHEMA", "operation_index": 0,
        "path": "operations[0]/op", "expected": list(edit.WIRE_OPERATIONS),
        "actual": "move_use", "remedy": "use a catalogued operation"}]


def test_invalid_documents_are_refused_not_edited():
    negative = read(BASIS)
    negative["film"]["tracks"][0]["items"][1]["duration"] = frames(-1)
    refused = edit.apply(negative, read(TRIM))
    assert refused.status == "refused"
    assert [(d["stage"], d["code"]) for d in refused.diagnostics] \
        == [("time", "INVALID_TIME")]
    refused = edit.apply([], {"operations": []})
    assert refused.status == "refused"
    assert refused.diagnostics[0]["code"] == "INVALID_SCHEMA"
    assert refused.response["results"] == [{
        "id": None, "status": "refused", "changed_ids": [],
        "diagnostics": refused.diagnostics}]


def test_unpreservable_numbers_refuse_the_rewrite():
    doc = read(BASIS)
    doc["film"]["tracks"][0]["items"][1]["extensions"] = {"vendor.extra": {
        "k": [0.1]}}
    refused = edit.apply(doc, read(TRIM))
    assert refused.status == "refused"
    assert [(d["code"], d["path"], d["operation_index"])
            for d in refused.diagnostics] \
        == [("PRESERVATION_REQUIRED",
             "film/tracks[0]/items[1]/extensions/vendor.extra/k[0]", 0)]


def test_invalid_request_envelopes_are_refused():
    request = read(TRIM)
    for broken in ([], dict(request, schema_version=1),
                   dict(request, profile_id="other"),
                   dict(request, basis=None), dict(request, basis={"x": 1}),
                   dict(request, operations={}),
                   dict(request, operations=[{"op": "annotate"}]),
                   dict(request, operations=[request["operations"][0],
                                             request["operations"][0]])):
        refused = edit.apply(BASIS, broken)
        assert refused.status == "refused", broken
        assert [d["code"] for d in refused.diagnostics] == ["INVALID_SCHEMA"]
        assert all(result["changed_ids"] == []
                   for result in refused.response["results"])


def test_empty_batch_applies_nothing():
    result = edit.apply(BASIS, {"schema_version": 0, "profile_id": PROFILE,
                                "basis": {"document_id": "doc/cafe-twice"},
                                "operations": []})
    assert result.status == "applied"
    assert result.response["results"] == [] and result.response["patch"] == []


# ---------------------------------------------------------------------------
# Move
# ---------------------------------------------------------------------------

def test_move_shifts_only_the_use_and_its_neighbouring_gaps():
    doc = gapped()
    untouched = copy.deepcopy(doc)
    later = edit.move(doc, U2, 90)
    assert later.status == "applied"
    assert durations(later.document) == [("u1", 72), ("g1", 18), ("u2", 72),
                                          ("g2", 0)]
    assert film_range(later.document, U2)["start"] == 90
    assert film_range(later.document, "C0/picture/u1") \
        == {"start": 0, "end": 72, "unit": "frames"}
    assert later.response["results"][0]["changed_ids"] \
        == ["C0/picture/g1", "C0/picture/g2", U2]
    assert later.response["patch"] == [
        {"path": "film/tracks[0]/items[1]/duration", "before": frames(12),
         "after": frames(18)},
        {"path": "film/tracks[0]/items[3]/duration", "before": frames(6),
         "after": frames(0)}]
    use = later.document["film"]["tracks"][0]["items"][2]
    assert {k: v for k, v in use.items() if k != "duration"} \
        == {k: v for k, v in doc["film"]["tracks"][0]["items"][2].items()
            if k != "duration"}
    assert doc == untouched

    earlier = edit.move(doc, U2, 78)
    assert durations(earlier.document) == [("u1", 72), ("g1", 6), ("u2", 72),
                                           ("g2", 12)]
    assert film_range(earlier.document, U2)["start"] == 78
    assert earlier.response["results"][0]["changed_ids"] \
        == ["C0/picture/g1", "C0/picture/g2", U2]


def test_move_inserts_a_gap_and_never_deletes_one():
    doc = read(BASIS)
    doc["film"]["duration"] = frames(300)
    moved = edit.move(doc, U2, 90)
    assert moved.status == "applied"
    assert durations(moved.document) == [("u1", 72), ("gap-1", 18), ("u2", 72)]
    # The time comes from the derived trailing gap, which starts 18 later.
    assert moved.response["results"][0]["changed_ids"] \
        == ["C0/picture/gap-1", TRAILING, U2]
    assert moved.response["patch"] == [{
        "path": "film/tracks[0]/items[1]",
        "after": {"item_id": "gap-1", "kind": "gap",
                  "duration": frames(18)}}]
    # Back to its start: the inserted gap is consumed to zero and kept,
    # and the freed time becomes the gap after the use.
    back = edit.move(moved.document, U2, 72)
    assert back.status == "applied"
    assert durations(back.document) == [("u1", 72), ("gap-1", 0), ("u2", 72),
                                        ("gap-2", 18)]
    assert edit.diff(doc, back.document) == [
        {"path": "film/tracks[0]/items[1]", "after": {
            "item_id": "gap-1", "kind": "gap", "duration": frames(0)}},
        {"path": "film/tracks[0]/items[3]", "after": {
            "item_id": "gap-2", "kind": "gap", "duration": frames(18)}}]


def test_move_refuses_occupied_or_out_of_bounds_destinations():
    doc = gapped()
    picture = doc["film"]["tracks"][0]["items"]
    third = copy.deepcopy(picture[2])
    third["item_id"], third["extensions"] = "u3", {}
    del third["note"]
    picture.append(third)  # u1, g1(12), u2, g2(6), u3: u2 starts at 84

    def refusal(start, expected, remedy):
        result = edit.move(doc, U2, start)
        assert result.status == "refused" and result.document is None
        assert result.diagnostics == [{
            "stage": "operation", "code": "INVALID_RANGE",
            "operation_index": 0, "path": "operations[0]/start",
            "expected": frames(expected), "actual": frames(start),
            "remedy": remedy}]
        return result

    refusal(60, 72, "a start at or after the end of the preceding media")
    refusal(100, 90, "a start no later than the start of the following media")
    # The use ends the track: the trailing gap offers room up to 228.
    doc = gapped()
    refusal(229, 228, "a start that keeps the use inside the film")
    # Without any gap the basis has no room either way.
    assert [d["expected"] for d in edit.move(read(BASIS), U2, 90).diagnostics] \
        == [frames(72)]
    assert [d["expected"] for d in edit.move(read(BASIS), U2, 60).diagnostics] \
        == [frames(72)]


def test_move_checks_the_base_and_exact_times():
    doc = gapped()
    stale = edit.move(doc, U2, 90, expected_start=72)
    assert stale.status == "refused"
    assert stale.diagnostics == [{
        "stage": "operation", "code": "STALE_BASIS", "operation_index": 0,
        "path": "film/tracks[0]/items[2]", "expected": frames(72),
        "actual": frames(84), "remedy": "re-inspect and reissue the batch"}]
    ok = edit.move(doc, U2, {"num": "180", "den": "2", "unit": "frames"},
                   expected_start=84)
    assert ok.status == "applied"
    # A checked start is reported in the unit the caller wrote it in.
    assert edit.move(doc, U2, 90, expected_start=seconds(3)).diagnostics == [{
        "stage": "operation", "code": "STALE_BASIS", "operation_index": 0,
        "path": "film/tracks[0]/items[2]", "expected": seconds(3),
        "actual": wire(Fraction(7, 2), "seconds"),
        "remedy": "re-inspect and reissue the batch"}]
    assert edit.move(doc, U2, 90,
                     expected_start=wire(Fraction(7, 2), "seconds")).status \
        == "applied"
    for bad in (90.0, True, None, {"num": "90", "den": "1", "unit": "samples"}):
        assert [d["code"] for d in edit.move(doc, U2, bad).diagnostics] \
            == ["INVALID_RANGE"]
    assert [d["code"] for d in edit.move(doc, "C0/picture/nowhere", 90)
            .diagnostics] == ["MISSING_MEDIA"]

def test_move_by_name_is_an_ambiguous_target():
    result = edit.move(gapped(), "Café", 90)
    assert result.status == "refused"
    assert result.document is None and result.text is None
    assert result.response["patch"] is None
    assert result.diagnostics == [{
        "stage": "operation", "code": "AMBIGUOUS_TARGET", "operation_index": 0,
        "path": "target", "expected": ["C0/picture/u1", U2],
        "actual": "Café", "remedy": "address the placement path, not the "
        "display name"}]
    unnamed = edit.move(gapped(), "nowhere", 90)
    assert [d["code"] for d in unnamed.diagnostics] == ["AMBIGUOUS_TARGET"]
    assert unnamed.diagnostics[0]["expected"] == []


def test_hundred_one_frame_moves_equal_one_hundred_frame_move():
    doc = read(BASIS)
    doc["film"]["duration"] = frames(300)
    stepped = doc
    for start in range(73, 173):
        stepped = edit.move(stepped, U2, start).document
    jumped = edit.move(doc, U2, 172).document
    assert stepped == jumped
    assert durations(stepped) == [("u1", 72), ("gap-1", 100), ("u2", 72)]
    assert film_range(stepped, U2) == {"start": 172, "end": 244,
                                       "unit": "frames"}
    assert Fraction(172) / 24 == Fraction(43, 6)  # exact, never a float clock


def wire(amount, unit):
    amount = Fraction(amount)
    return {"num": str(amount.numerator), "den": str(amount.denominator),
            "unit": unit}


def gap_durations(doc, track=0):
    return [item["duration"] for item in doc["film"]["tracks"][track]["items"]
            if item["kind"] == "gap"]


def test_move_adjusts_second_gaps_on_a_picture_track():
    doc = read(BASIS)
    doc["film"]["duration"] = frames(100000)
    picture = doc["film"]["tracks"][0]["items"]
    u1, u2 = picture
    u3 = copy.deepcopy(u1)
    u3["item_id"] = "u3"
    # u1 [0, 72), g1 1 s, u2 [96, 168), g2 2 s, u3 [216, 288).
    picture[:] = [u1, {"item_id": "g1", "kind": "gap", "duration": seconds(1)},
                  u2, {"item_id": "g2", "kind": "gap", "duration": seconds(2)},
                  u3]
    untouched = copy.deepcopy(doc)

    later = edit.move(doc, U2, 100)
    assert later.status == "applied"
    # Four frames move from g1 to g2; each stays authored in seconds.
    assert gap_durations(later.document) == [wire(Fraction(7, 6), "seconds"),
                                              wire(Fraction(11, 6), "seconds")]
    assert later.response["patch"] == [
        {"path": "film/tracks[0]/items[1]/duration", "before": seconds(1),
         "after": wire(Fraction(7, 6), "seconds")},
        {"path": "film/tracks[0]/items[3]/duration", "before": seconds(2),
         "after": wire(Fraction(11, 6), "seconds")}]
    assert film_range(later.document, U2) \
        == {"start": 100, "end": 172, "unit": "frames"}
    assert film_range(later.document, "C0/picture/u3") \
        == {"start": 216, "end": 288, "unit": "frames"}
    assert film_range(later.document, "C0/picture/u1")["end"] == 72

    earlier = edit.move(doc, U2, 92)
    assert gap_durations(earlier.document) == [wire(Fraction(5, 6), "seconds"),
                                                wire(Fraction(13, 6), "seconds")]
    assert film_range(earlier.document, U2)["start"] == 92
    assert film_range(earlier.document, "C0/picture/u3")["start"] == 216
    # One second, written as seconds, moves the use exactly 24 frames.
    jumped = edit.move(doc, U2, {"num": "5", "den": "1", "unit": "seconds"})
    assert gap_durations(jumped.document) == [seconds(2), seconds(1)]
    assert film_range(jumped.document, U2)["start"] == 120
    assert doc == untouched


def audio_gapped(first, second):
    """Basis whose score is split by two gaps: ``score 6 s, g1, s2 6 s, g2``.

    Film duration 400 frames; ``s2`` starts at 7 s = 336000 samples.
    """
    doc = read(BASIS)
    doc["film"]["duration"] = frames(400)
    music = doc["film"]["tracks"][1]["items"]
    score = copy.deepcopy(music[0])
    s2 = copy.deepcopy(score)
    s2["item_id"] = "s2"
    music[:] = [score, {"item_id": "g1", "kind": "gap", "duration": first},
                s2, {"item_id": "g2", "kind": "gap", "duration": second}]
    return doc


@pytest.mark.parametrize("unit", ["seconds", "frames"])
def test_move_adjusts_frames_and_second_gaps_on_an_audio_track(unit):
    def gap(amount):
        return wire(amount, unit) if unit == "seconds" else wire(
            amount * 24, "frames")

    doc = audio_gapped(gap(1), gap(2))
    untouched = copy.deepcopy(doc)
    s2 = "C0/music/s2"
    assert film_range(doc, s2) == {"start": 336000, "end": 624000,
                                   "unit": "samples"}
    later = edit.move(doc, s2, frames(169))  # one frame later
    assert later.status == "applied", later.diagnostics
    # One frame (2000 samples) moves from g1 to g2, written in their unit.
    assert gap_durations(later.document, 1) == [gap(Fraction(25, 24)),
                                                gap(Fraction(47, 24))]
    assert later.response["patch"] == [
        {"path": "film/tracks[1]/items[1]/duration", "before": gap(1),
         "after": gap(Fraction(25, 24))},
        {"path": "film/tracks[1]/items[3]/duration", "before": gap(2),
         "after": gap(Fraction(47, 24))}]
    assert film_range(later.document, s2) == {"start": 338000, "end": 626000,
                                              "unit": "samples"}
    assert film_range(later.document, "C0/music/score") \
        == {"start": 0, "end": 288000, "unit": "samples"}
    # The picture track is not an operand.
    assert later.response["results"][0]["changed_ids"] \
        == ["C0/music/g1", "C0/music/g2", s2]

    # Half a frame (1000 samples) earlier: g1 47/48 s, g2 97/48 s.
    earlier = edit.move(doc, s2, 335000)
    assert gap_durations(earlier.document, 1) == [gap(Fraction(47, 48)),
                                                  gap(Fraction(97, 48))]
    assert film_range(earlier.document, s2)["start"] == 335000
    assert doc == untouched


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------

def test_direct_text_change_and_batch_produce_the_same_diff():
    patch = edit.apply(BASIS, read(TRIM)).response["patch"]
    edited = read(BASIS)
    edited["film"]["tracks"][0]["items"][1]["duration"] = {
        "num": "120", "den": "2", "unit": "frames"}
    assert edit.diff(BASIS, edited) == patch
    reordered = json.loads(json.dumps(edited), object_pairs_hook=lambda pairs: dict(reversed(pairs)))
    assert edit.diff(BASIS, reordered) == patch
    # A path file is read like a decoded document.
    assert edit.diff(BASIS, str(TINY)) == edit.diff(BASIS, TINY)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def run_cli(*args, stdin=None):
    return subprocess.run([sys.executable, "-m", "open_timeline.edit", *args],
                          input=stdin, capture_output=True, text=True,
                          cwd=ROOT)


def test_cli_dry_run_applied_refused_and_batch(tmp_path):
    doc = tmp_path / "basis.json"
    doc.write_bytes(BASIS.read_bytes())
    ops = tmp_path / "trim.json"
    ops.write_text(json.dumps(read(TRIM)), encoding="utf-8")

    dry = run_cli(str(doc), "--ops", str(ops), "--dry-run", "--json")
    assert dry.returncode == 0
    assert json.loads(dry.stdout)["status"] == "previewed"
    assert doc.read_bytes() == BASIS.read_bytes()

    applied = run_cli(str(doc), "--ops", str(ops))
    assert applied.returncode == 0, applied.stderr
    assert "applied" in applied.stdout and "op1 applied" in applied.stdout
    rewritten = doc.read_bytes()
    assert rewritten != BASIS.read_bytes()
    assert rewritten.decode("utf-8") == text.format_document(
        edit.apply(BASIS, read(TRIM)).document)

    refused = run_cli(str(doc), "--ops", str(ops), "--json")
    assert refused.returncode == 1
    response = json.loads(refused.stdout)
    assert response["status"] == "refused"
    assert response["results"][0]["diagnostics"][0]["code"] == "STALE_BASIS"
    assert doc.read_bytes() == rewritten

    batch = run_cli("batch", str(doc), stdin=json.dumps(read(TRIM)))
    assert batch.returncode == 1
    assert json.loads(batch.stdout) == response

    final = tmp_path / "final.json"
    final.write_bytes(BASIS.read_bytes())
    fresh = run_cli("batch", str(final), stdin=json.dumps(trim_request()))
    assert fresh.returncode == 0, fresh.stderr
    applied = json.loads(fresh.stdout)
    assert applied["status"] == "applied"
    assert applied["patch"] == [{"path": "film/tracks[0]/items[1]/duration",
                                 "before": frames(72), "after": frames(60)}]
    assert final.read_text(encoding="utf-8") == rewritten.decode("utf-8")


def test_applied_edit_rewrites_noncanonical_input_canonically(tmp_path):
    # Documented in docs/CLARIFICATIONS.md Section 7: an applied
    # edit writes the canonical text over the whole document, so a
    # hand-laid-out input is rewritten canonically (semantics kept).
    doc = tmp_path / "hand-laid.json"
    hand_laid = json.dumps(read(BASIS), indent=4)
    assert hand_laid != text.format_document(read(BASIS))
    doc.write_text(hand_laid, encoding="utf-8")
    ops = tmp_path / "trim.json"
    ops.write_text(json.dumps(read(TRIM)), encoding="utf-8")

    dry = run_cli(str(doc), "--ops", str(ops), "--dry-run", "--json")
    assert dry.returncode == 0, dry.stderr
    assert doc.read_text(encoding="utf-8") == hand_laid

    applied = run_cli("batch", str(doc), stdin=json.dumps(trim_request()))
    assert applied.returncode == 0, applied.stderr
    expected_document = edit.apply(BASIS, read(TRIM)).document
    expected_text = text.format_document(expected_document)
    assert doc.read_text(encoding="utf-8") == expected_text
    assert doc.read_bytes() != hand_laid.encode("utf-8")
    # Semantics are kept: the rewritten file is the applied document.
    assert json.loads(doc.read_text(encoding="utf-8")) == expected_document
    # The rewrite is canonical, so formatting it again is a fixed point.
    assert text.format_text(expected_text) == expected_text


@pytest.mark.parametrize("fault", [
    "duplicate key", "NaN", "Infinity"])
def test_cli_refuses_duplicate_keys_and_nonfinite_numbers(fault, tmp_path):
    doc = tmp_path / "basis.json"
    original = BASIS.read_bytes()
    good = json.dumps(trim_request())
    broken = {
        "duplicate key": good.replace(
            '"schema_version": 0', '"schema_version": 0, "schema_version": 1', 1),
        "NaN": good.replace(
            '{"num": "24", "den": "1", "unit": "frames_per_second"}', "NaN"),
        "Infinity": good.replace('"num": "72"', '"num": Infinity', 1),
    }[fault]
    assert broken != good
    doc.write_bytes(original)

    def run(request_text):
        """Both CLI paths, each against the untouched basis."""
        request = tmp_path / "ops.json"
        request.write_text(request_text, encoding="utf-8")
        outcomes = []
        for batch in (False, True):
            doc.write_bytes(original)
            outcomes.append(
                run_cli("batch", str(doc), stdin=request_text) if batch
                else run_cli(str(doc), "--ops", str(request), "--json"))
        return outcomes

    # Control: without the fault both paths accept the same request.
    for outcome in run(good):
        assert outcome.returncode == 0, outcome.stderr
    for refused in run(broken):
        assert refused.returncode == 2, refused.stderr
        assert json.loads(refused.stdout)["code"] == "INVALID_SCHEMA"
        assert doc.read_bytes() == original


def test_cli_refuses_request_bytes_that_are_not_utf8(tmp_path):
    doc = tmp_path / "basis.json"
    doc.write_bytes(BASIS.read_bytes())
    original = doc.read_bytes()
    good = json.dumps(trim_request()).encode("utf-8")
    for request_bytes, offset in ((b'\xff\xfe{"schema_version": 0}', 0),
                                  (good[:-1] + b'\xff', len(good) - 1)):
        ops = tmp_path / "ops.json"
        ops.write_bytes(request_bytes)
        for outcome in (
                run_cli(str(doc), "--ops", str(ops), "--json"),
                subprocess.run([sys.executable, "-m", "open_timeline.edit",
                                "batch", str(doc)], input=request_bytes,
                               capture_output=True, cwd=ROOT)):
            assert outcome.returncode == 2, outcome.stderr
            assert not outcome.stderr
            assert json.loads(outcome.stdout) == {
                "stage": "structure", "code": "INVALID_SCHEMA",
                "path": "request", "expected": "UTF-8 JSON batch request",
                "actual": f"invalid UTF-8 at byte {offset}",
                "remedy": "supply a UTF-8 JSON batch request"}
            assert doc.read_bytes() == original


def test_cli_unreadable_inputs_exit_2(tmp_path):
    missing = run_cli(str(tmp_path / "missing.json"), "--ops",
                      str(tmp_path / "missing.json"))
    assert missing.returncode == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert run_cli(str(BASIS), "--ops", str(bad)).returncode == 2
    assert run_cli("batch", str(bad), stdin=json.dumps(read(TRIM))) \
        .returncode == 2


def test_trim_runs_without_any_otio_adapter():
    blocker = r"""
import sys
class Blocker:
    def find_spec(self, name, path=None, target=None):
        lowered = name.lower()
        if "otio" in lowered or "adapter" in lowered:
            raise AssertionError("adapter imported: " + name)
        return None
sys.meta_path.insert(0, Blocker())
from open_timeline import edit
result = edit.trim("corpus/cafe/inputs/basis.json", "C0/picture/u2", 132)
assert result.status == "applied", result.response
assert not [name for name in sys.modules
            if "otio" in name.lower() or "adapter" in name.lower()]
print("ok")
"""
    proc = subprocess.run([sys.executable, "-c", blocker], cwd=ROOT,
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"


@pytest.mark.parametrize("bad", [1.5, True])
def test_no_float_or_bool_time_is_ever_accepted(bad):
    assert edit.trim(BASIS, U2, bad).status == "refused"
    assert edit.move(gapped(), U2, bad).status == "refused"


# ---------------------------------------------------------------------------
# Placements an edit moves (Section 6.3 sequential tracks)
# ---------------------------------------------------------------------------

def window(placement, before, after, unit="frames"):
    """One reported window: two half-open native-unit ranges."""
    def bounds(start, end):
        return {"start": wire(start, unit), "end": wire(end, unit)}

    return {"id": placement, "before": bounds(*before), "after": bounds(*after)}


def three_uses():
    """``u1, g1(12), u2, g2(6), u3`` on the picture track, film 300 frames.

    Hand-derived windows: u1 [0,72), u2 [84,156), u3 [162,234) and the
    derived trailing gap [234,300).
    """
    doc = gapped()
    picture = doc["film"]["tracks"][0]["items"]
    u3 = copy.deepcopy(picture[0])
    u3["item_id"] = "u3"
    picture.append(u3)
    return doc


def test_trim_reports_every_use_it_shifts_with_both_windows():
    # u1 [0,72) shrinks to [0,60); u2 is authored after it, so the
    # sequential track places it 12 frames earlier although nothing of
    # u2 was rewritten. The trailing gap is derived at [132,144).
    result = edit.trim(BASIS, "C0/picture/u1", 60, dry_run=True)
    assert result.status == "previewed"
    assert result.response["results"] == [{
        "id": "trim", "status": "previewed",
        "changed_ids": [TRAILING, "C0/picture/u1", U2],
        "windows": [window("C0/picture/u1", (0, 72), (0, 60)),
                    window(U2, (72, 144), (60, 132))],
        "diagnostics": []}]
    assert result.response["patch"] == [{
        "path": "film/tracks[0]/items[0]/duration",
        "before": frames(72), "after": frames(60)}]
    assert [entry["path"] for entry in result.response["patch"]] \
        == ["film/tracks[0]/items[0]/duration"]  # u2 itself is untouched
    applied = edit.trim(BASIS, "C0/picture/u1", 60)
    assert applied.response["results"][0]["status"] == "applied"
    assert [r for r in applied.response["results"][0].items()
            if r[0] != "status"] \
        == [(k, v) for k, v in result.response["results"][0].items()
            if k != "status"]
    assert film_range(applied.document, "C0/picture/u1") \
        == {"start": 0, "end": 60, "unit": "frames"}
    assert film_range(applied.document, U2) \
        == {"start": 60, "end": 132, "unit": "frames"}


def test_trim_of_the_last_use_reports_only_it_and_the_trailing_gap():
    # Nothing follows u2, so no other placement moves: only the trimmed
    # use and the derived gap change, and the use carries its window.
    for result in (edit.trim(BASIS, U2, 132),
                   edit.apply(BASIS, read(TRIM))):
        assert result.status == "applied"
        assert result.response["results"][0] == {
            "id": result.response["results"][0]["id"], "status": "applied",
            "changed_ids": [TRAILING, U2],
            "windows": [window(U2, (72, 144), (72, 132))],
            "diagnostics": []}
    # The three-use track: trimming u3, the last use, shifts nobody.
    doc = three_uses()
    last = edit.trim(doc, "C0/picture/u3", 222)
    assert last.status == "applied"
    assert last.response["results"][0] == {
        "id": "trim", "status": "applied",
        "changed_ids": [TRAILING, "C0/picture/u3"],
        "windows": [window("C0/picture/u3", (162, 234), (162, 222))],
        "diagnostics": []}
    assert film_range(last.document, U2) == {"start": 84, "end": 156,
                                             "unit": "frames"}
    # A trim past the last use of the member is refused as before.
    assert edit.trim(doc, "C0/picture/u3", 260).status == "refused"


def test_move_reports_the_placed_use_and_no_other():
    doc = gapped()
    untouched = copy.deepcopy(doc)
    later = edit.move(doc, U2, 90)
    assert later.status == "applied"
    assert later.response["results"][0] == {
        "id": "move", "status": "applied",
        "changed_ids": ["C0/picture/g1", "C0/picture/g2", U2],
        "windows": [window(U2, (84, 156), (90, 162))],
        "diagnostics": []}
    earlier = edit.move(doc, U2, 78)
    assert earlier.response["results"][0]["windows"] \
        == [window(U2, (84, 156), (78, 150))]
    # Placing a use at its own start moves nothing and reports nothing.
    same = edit.move(doc, U2, 84)
    assert same.status == "applied" and same.response["patch"] == []
    assert same.response["results"][0] == {
        "id": "move", "status": "applied", "changed_ids": [],
        "diagnostics": []}

    # With a third use behind it, still only the moved use is reported:
    # u1 [0,72) and u3 [162,234) keep their windows, the gaps absorb it.
    doc = three_uses()
    untouched = copy.deepcopy(doc)
    moved = edit.move(doc, U2, 90)
    assert moved.status == "applied"
    assert moved.response["results"][0] == {
        "id": "move", "status": "applied",
        "changed_ids": ["C0/picture/g1", "C0/picture/g2", U2],
        "windows": [window(U2, (84, 156), (90, 162))],
        "diagnostics": []}
    assert film_range(moved.document, "C0/picture/u3") \
        == {"start": 162, "end": 234, "unit": "frames"}
    assert doc == untouched


def test_move_of_the_last_use_reports_it_and_the_trailing_gap():
    doc = read(BASIS)
    doc["film"]["duration"] = frames(300)
    # u2 takes 18 frames from the derived trailing gap: [72,144) ->
    # [90,162); the trailing gap moves from [144,300) to [162,300).
    moved = edit.move(doc, U2, 90, dry_run=True)
    assert moved.status == "previewed"
    assert moved.response["results"][0] == {
        "id": "move", "status": "previewed",
        "changed_ids": ["C0/picture/gap-1", TRAILING, U2],
        "windows": [window(U2, (72, 144), (90, 162))],
        "diagnostics": []}
    assert moved.response["patch"] == [{
        "path": "film/tracks[0]/items[1]",
        "after": {"item_id": "gap-1", "kind": "gap",
                  "duration": frames(18)}}]


def test_audio_edits_report_sample_windows():
    # music: score [0,288000), g1 1 s, s2 [336000,624000), g2 2 s in
    # samples; the items sum to 720000 samples and the 400-frame film is
    # 800000, so the trailing gap is [720000,800000).
    doc = audio_gapped(seconds(1), seconds(2))
    untouched = copy.deepcopy(doc)
    score, s2 = "C0/music/score", "C0/music/s2"
    # The score ends 2000 samples (one frame) earlier: s2 and the
    # trailing gap follow by exactly 2000 samples.
    trimmed = edit.trim(doc, score, 286000)
    assert trimmed.status == "applied", trimmed.diagnostics
    assert trimmed.response["results"][0] == {
        "id": "trim", "status": "applied",
        "changed_ids": ["C0/music/gap/trailing", s2, score],
        "windows": [window(score, (0, 288000), (0, 286000), "samples"),
                    window(s2, (336000, 624000), (334000, 622000), "samples")],
        "diagnostics": []}
    assert film_range(trimmed.document, s2) \
        == {"start": 334000, "end": 622000, "unit": "samples"}
    assert picture_at(trimmed.document, 100) == picture_at(doc, 100)
    assert trimmed.response["patch"] == [{
        "path": "film/tracks[1]/items[0]/duration",
        "before": {"num": "288000", "den": "1", "unit": "samples"},
        "after": {"num": "286000", "den": "1", "unit": "samples"}}]

    # A one-frame move of s2: [336000,624000) -> [338000,626000).
    moved = edit.move(doc, s2, frames(169))
    assert moved.status == "applied", moved.diagnostics
    assert moved.response["results"][0]["changed_ids"] \
        == ["C0/music/g1", "C0/music/g2", s2]
    assert moved.response["results"][0]["windows"] \
        == [window(s2, (336000, 624000), (338000, 626000), "samples")]
    assert [r for r in moved.response["results"][0]["changed_ids"]
            if r.startswith("C0/picture")] == []
    assert doc == untouched


def test_each_operation_of_a_batch_reports_its_own_shifted_uses():
    # op1 trims u1 to 60 frames: u2 [72,144) -> [60,132), gap [132,144).
    # op2 then trims u2 to 48 frames from where op1 left it: u2
    # [60,132) -> [60,108), the trailing gap [132,144) -> [108,144), and
    # nothing is placed after u2. Each trimmed target carries its window.
    request = {"schema_version": 0, "profile_id": PROFILE,
               "basis": {"document_id": "doc/cafe-twice", "basis_id": "C0"},
               "operations": [
                   {"id": "op1", "op": "trim_use", "target": "C0/picture/u1",
                    "expected_duration": frames(72), "duration": frames(60)},
                   {"id": "op2", "op": "trim_use", "target": U2,
                    "expected_duration": frames(72), "duration": frames(48)}]}
    result = edit.apply(BASIS, request, dry_run=True)
    assert result.status == "previewed"
    assert result.response["results"] == [
        {"id": "op1", "status": "previewed",
         "changed_ids": [TRAILING, "C0/picture/u1", U2],
         "windows": [window("C0/picture/u1", (0, 72), (0, 60)),
                     window(U2, (72, 144), (60, 132))],
         "diagnostics": []},
        {"id": "op2", "status": "previewed",
         "changed_ids": [TRAILING, U2],
         "windows": [window(U2, (60, 132), (60, 108))],
         "diagnostics": []}]
    assert film_range(result.document, U2) \
        == {"start": 60, "end": 108, "unit": "frames"}
    # A refused batch still reports nothing as changed.
    request["operations"][1]["expected_duration"] = frames(60)
    refused = edit.apply(BASIS, request)
    assert refused.status == "refused" and refused.response["patch"] is None
    assert refused.response["results"] == [
        {"id": "op1", "status": "refused", "changed_ids": [],
         "diagnostics": []},
        {"id": "op2", "status": "refused", "changed_ids": [],
         "diagnostics": [{
             "stage": "operation", "code": "STALE_BASIS",
             "operation_index": 1,
             "path": "film/tracks[0]/items[1]/duration",
             "expected": frames(60), "actual": frames(72),
             "remedy": "re-inspect and reissue the batch"}]}]


def test_wrong_target_probe_shows_the_shifted_neighbour(tmp_path):
    # The OCD-9c planted wrong target: the Step T request retargeted to
    # u1 (also 72 frames) is a coherent edit and is applied. Before this
    # change its result named only u1 and the derived gap; the u2 it
    # dragged 12 frames earlier, the evidence that the wrong placement
    # was trimmed, was invisible.
    request = trim_request(target="C0/picture/u1")
    request["expected_reads"] = [{
        "path": "film/tracks[0]/items[0]/duration", "value": frames(72)}]
    result = edit.apply(BASIS, request)
    assert result.status == "applied"
    assert result.response["results"][0] == {
        "id": "op1", "status": "applied",
        "changed_ids": [TRAILING, "C0/picture/u1", U2],
        "windows": [window("C0/picture/u1", (0, 72), (0, 60)),
                    window(U2, (72, 144), (60, 132))],
        "diagnostics": []}
    assert film_range(result.document, U2)["start"] == 60
    # The same response on the wire, dry-run, file untouched.
    doc, ops = tmp_path / "basis.json", tmp_path / "ops.json"
    before = BASIS.read_bytes()
    doc.write_bytes(before)
    ops.write_text(json.dumps(request), encoding="utf-8")
    outcome = run_cli(str(doc), "--ops", str(ops), "--dry-run", "--json")
    assert outcome.returncode == 0, outcome.stderr
    wire = json.loads(outcome.stdout)
    assert wire["status"] == "previewed"
    assert wire["results"][0]["changed_ids"] \
        == [TRAILING, "C0/picture/u1", U2]
    assert wire["results"][0]["windows"] == [{
        "id": "C0/picture/u1", "before": {"start": frames(0), "end": frames(72)},
        "after": {"start": frames(0), "end": frames(60)}}, {
        "id": U2, "before": {"start": frames(72), "end": frames(144)},
        "after": {"start": frames(60), "end": frames(132)}}]
    assert doc.read_bytes() == before


def test_trim_target_is_named_in_changed_ids_and_windows():
    # The Café u2 trim: nothing is placed after u2, and the trimmed use
    # itself is reported with the end that changed, [72,144) -> [72,132).
    for status, result in (("applied", edit.trim(BASIS, U2, 132)),
                           ("previewed", edit.trim(BASIS, U2, 132, dry_run=True)),
                           ("applied", edit.apply(BASIS, read(TRIM)))):
        entry = result.response["results"][0]
        assert (result.status, entry["status"]) == (status, status)
        assert entry["changed_ids"] == [TRAILING, U2]
        assert entry["windows"] == [window(U2, (72, 144), (72, 132))]


def test_move_target_is_named_in_changed_ids_and_windows():
    # The moved use has no record change, so it is named by its ID and
    # both windows; the gaps that fund the move stay in changed_ids only.
    doc = gapped()
    for status, result in (("applied", edit.move(doc, U2, 90)),
                           ("previewed", edit.move(doc, U2, 90, dry_run=True)),
                           ("applied", edit.move(doc, U2, 78))):
        entry = result.response["results"][0]
        assert (result.status, entry["status"]) == (status, status)
        assert entry["changed_ids"] == ["C0/picture/g1", "C0/picture/g2", U2]
        assert [w["id"] for w in entry["windows"]] == [U2]
        assert entry["windows"][0]["before"] \
            == {"start": frames(84), "end": frames(156)}
    assert doc == gapped()


def test_audio_trim_target_is_named_in_changed_ids_and_windows():
    # The score is the first item, so trimming it ripples s2; both are
    # uses whose window changed and each is named twice, in samples. The
    # authored and derived gaps are not uses and carry no window.
    doc = audio_gapped(seconds(1), seconds(2))
    score, s2 = "C0/music/score", "C0/music/s2"
    result = edit.trim(doc, score, 286000)
    assert result.status == "applied", result.diagnostics
    entry = result.response["results"][0]
    assert entry["changed_ids"] == ["C0/music/gap/trailing", s2, score]
    assert entry["windows"] == [
        window(score, (0, 288000), (0, 286000), "samples"),
        window(s2, (336000, 624000), (334000, 622000), "samples")]
    moved = edit.move(doc, s2, frames(169))
    assert moved.status == "applied", moved.diagnostics
    entry = moved.response["results"][0]
    assert entry["changed_ids"] == ["C0/music/g1", "C0/music/g2", s2]
    assert entry["windows"] == [
        window(s2, (336000, 624000), (338000, 626000), "samples")]
