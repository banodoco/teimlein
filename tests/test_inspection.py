"""Inspection tests for ``open_timeline.inspect`` (OCD-9a).

Expectations are derived independently from contract Sections 6 and 8
(the Phase-8.5 tables and the probe-media formulas), never from the
inspector's own output: picture source is ``24 + (t - start)`` at
speed 1, music source sample is ``t * 2000`` (48000 / 24), and score
PCM sample ``n`` is left ``(n mod 257) - 128``, right ``-left``.
Inputs are the corpus basis/trimmed views, ``examples/tiny.json``,
and synthetic mutations of their decoded JSON.
"""
import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline.inspect import (  # noqa: E402
    InspectionError,
    at_frame,
    impact,
    load_raw,
    main,
    outline,
    select_use,
    uses,
)

BASIS = ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
TRIMMED = ROOT / "corpus" / "cafe" / "inputs" / "trimmed.json"
TINY = ROOT / "examples" / "tiny.json"

U1 = "C0/picture/u1"
U2 = "C0/picture/u2"
SCORE = "C0/music/score"
GAP_TRAILING = "C0/picture/gap/trailing"


def raw_of(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def basis_raw():
    return raw_of(BASIS)


def trimmed_raw():
    return raw_of(TRIMMED)


def tiny_raw():
    return raw_of(TINY)


def pic_source_basis(t):
    # Basis (Section 8.5): u1 [0,72), u2 [72,144), both enter at 24.
    return 24 + t if t < 72 else 24 + (t - 72)


def pic_source_trimmed(t):
    # Trimmed: u2 [72,132); frames at or after 132 are black.
    if t < 72:
        return 24 + t
    if t < 132:
        return 24 + (t - 72)
    return None


def music_sample(t):
    return t * 2000


def pcm_pair(n):
    left = (n % 257) - 128
    return left, -left


def by_placement(contributors, path):
    return next(c for c in contributors if c["placement"] == path)


# ---------------------------------------------------------------------------
# Outline: bounded listings with omission counts
# ---------------------------------------------------------------------------

def test_outline_basis_counts_and_ids():
    result = outline(basis_raw())
    assert result["document_id"] == "doc/cafe-twice"
    assert result["film_id"] == "C0"
    assert result["title"] == "Café twice"
    assert result["counts"] == {
        "tracks": 2, "definitions": 3, "members": 3, "defaults": 2,
        "track_items": 3, "body_items": 3, "placements": 3,
        "gaps": 0, "derived_gaps": 0}
    assert [t["track_id"] for t in result["tracks"]] == ["picture", "music"]
    assert [(d["definition"], d["revision"], d["members"])
            for d in result["definitions"]] == [
                ("cafe", 7, ["A"]), ("cafe", 8, ["B"]), ("score", 1, ["S"])]
    assert [p["placement"] for p in result["placements"]] == [U1, U2, SCORE]
    assert result["omitted"] == 0
    assert result["omitted_by_kind"] == {
        "tracks": 0, "definitions": 0, "members": 0,
        "defaults": 0, "placements": 0}


def test_outline_trimmed_derived_gap_only_on_picture():
    result = outline(trimmed_raw())
    assert result["counts"]["derived_gaps"] == 1
    assert result["counts"]["gaps"] == 0
    picture, music = result["tracks"]
    assert picture["derived_gaps"] == 1
    assert music["derived_gaps"] == 0


def test_outline_limit_counts_omitted_objects():
    result = outline(basis_raw(), limit=1)
    assert [t["track_id"] for t in result["tracks"]] == ["picture"]
    assert [(d["definition"], d["revision"]) for d in
            result["definitions"]] == [("cafe", 7)]
    assert [p["placement"] for p in result["placements"]] == [U1]
    assert result["omitted_by_kind"] == {
        "tracks": 1, "definitions": 2, "members": 2,
        "defaults": 1, "placements": 2}
    assert result["omitted"] == 8
    assert result["returned"] == 5
    # Totals stay exact even when listings are capped.
    assert result["counts"]["placements"] == 3
    assert result["counts"]["members"] == 3


# ---------------------------------------------------------------------------
# At-frame contributors: source indices before and after trimming
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("frame", [71, 72, 131, 132])
def test_at_frame_basis_probes(frame):
    result = at_frame(basis_raw(), frame)
    assert result["frame"] == frame
    assert result["in_range"] is True
    assert result["film_duration_frames"] == 144
    pic = result["contributors"][0]
    assert pic["track_id"] == "picture"
    assert pic["source_index"] == pic_source_basis(frame)
    assert pic["renders"] is True
    music = by_placement(result["contributors"], SCORE)
    assert music["track_id"] == "music"
    assert music["source_index"] == music_sample(frame)
    assert music["film_range"] == {"start": 0, "end": 288000,
                                    "unit": "samples"}
    # Three laid-out items, two contribute at any frame.
    assert result["returned"] == 2
    assert result["omitted"] == 1


@pytest.mark.parametrize("frame", [71, 72, 131, 132])
def test_at_frame_trimmed_probes(frame):
    result = at_frame(trimmed_raw(), frame)
    music = by_placement(result["contributors"], SCORE)
    assert music["source_index"] == music_sample(frame)
    expected = pic_source_trimmed(frame)
    if expected is None:
        pic = by_placement(result["contributors"], GAP_TRAILING)
        assert pic["kind"] == "gap"
        assert pic["derived"] is True
        assert pic["fill"] == "black"
        assert pic["source_index"] is None
        assert pic["film_range"] == {"start": 132, "end": 144,
                                      "unit": "frames"}
    else:
        pic = result["contributors"][0]
        assert pic["track_id"] == "picture"
        assert pic["source_index"] == expected
    # Four laid-out items (including the derived gap), two contribute.
    assert result["returned"] == 2
    assert result["omitted"] == 2


def test_at_frame_132_score_continues_under_black():
    result = at_frame(trimmed_raw(), 132)
    pic = by_placement(result["contributors"], GAP_TRAILING)
    music = by_placement(result["contributors"], SCORE)
    assert pic["fill"] == "black"
    # Sound is continuous under the picture gap: sample 264000 of S,
    # whose PCM pair follows the Section 6.1 probe formula.
    assert music["source_index"] == 264000
    assert pcm_pair(music["source_index"]) == pcm_pair(264000)
    assert music["member"] == "S"
    assert music["definition"] == "score"
    assert music["revision"] == 1


def test_at_frame_beyond_duration_has_no_contributors():
    result = at_frame(basis_raw(), 144)
    assert result["contributors"] == []
    assert result["in_range"] is False
    assert result["returned"] == 0
    assert result["omitted"] == 3


def test_at_frame_authored_gap():
    raw = basis_raw()
    items = raw["film"]["tracks"][0]["items"]
    items[1] = {"item_id": "g1", "kind": "gap",
                "duration": {"num": "72", "den": "1", "unit": "frames"}}
    result = at_frame(raw, 100)
    pic = by_placement(result["contributors"], "C0/picture/g1")
    assert pic["kind"] == "gap"
    assert pic["derived"] is False
    assert pic["fill"] == "black"
    assert pic["film_range"] == {"start": 72, "end": 144, "unit": "frames"}
    music = by_placement(result["contributors"], SCORE)
    assert music["source_index"] == music_sample(100)


def test_at_frame_draft_use_reports_no_source():
    raw = basis_raw()
    raw["film"]["tracks"][0]["items"][0]["status"] = "draft"
    result = at_frame(raw, 0)
    pic = by_placement(result["contributors"], U1)
    assert pic["item_status"] == "draft"
    assert pic["renders"] is False
    assert pic["source_index"] is None
    music = by_placement(result["contributors"], SCORE)
    assert music["source_index"] == 0


# ---------------------------------------------------------------------------
# Uses and single selection: repeated labels, stable IDs, bounds
# ---------------------------------------------------------------------------

def test_uses_by_repeated_name_returns_both_reads():
    result = uses(basis_raw(), name="Café")
    assert [m["placement"] for m in result["matches"]] == [U1, U2]
    assert result["matches"][0]["source_range"] == {
        "start": 24, "duration": 72, "unit": "frames"}
    assert result["matches"][1]["film_range"] == {
        "start": 72, "end": 144, "unit": "frames"}
    assert result["omitted"] == 1
    assert result["total_placements"] == 3


def test_uses_trimmed_second_use_range():
    result = uses(trimmed_raw(), placement=U2)
    assert len(result["matches"]) == 1
    match = result["matches"][0]
    assert match["film_range"] == {"start": 72, "end": 132, "unit": "frames"}
    assert match["source_range"] == {"start": 24, "duration": 60,
                                      "unit": "frames"}
    assert match["track_index"] == 0
    assert match["item_index"] == 1
    assert result["omitted"] == 2
    assert result["omitted_by_filter"] == 2
    assert result["omitted_by_limit"] == 0


def test_uses_limit_counts_omitted_by_limit():
    result = uses(basis_raw(), definition="cafe", limit=1)
    assert [m["placement"] for m in result["matches"]] == [U1]
    assert result["returned"] == 1
    assert result["omitted"] == 2
    assert result["omitted_by_filter"] == 1
    assert result["omitted_by_limit"] == 1


def test_uses_by_definition_and_track():
    assert [m["placement"] for m in
            uses(basis_raw(), definition="score")["matches"]] == [SCORE]
    assert [m["placement"] for m in
            uses(basis_raw(), track="music")["matches"]] == [SCORE]
    assert uses(basis_raw(), name="no such label")["matches"] == []


def test_select_use_by_path_returns_only_that_use():
    result = select_use(tiny_raw(), placement=U1)
    selected = result["selected"]
    assert selected["placement"] == U1
    assert selected["track_id"] == "picture"
    assert selected["track_index"] == 0
    assert selected["item_index"] == 0
    assert selected["definition"] == "cafe"
    assert selected["revision"] == 7
    assert selected["member"] == "A"
    assert selected["selection_source"] == "local-pin"
    assert selected["pinned"] is True
    assert selected["source_range"] == {"start": 24, "duration": 72,
                                         "unit": "frames"}
    assert result["omitted"] == 2
    blob = json.dumps(result, ensure_ascii=False)
    assert U2 not in blob
    assert SCORE not in blob


def test_select_use_by_repeated_name_is_ambiguous():
    with pytest.raises(InspectionError) as caught:
        select_use(basis_raw(), name="Café")
    diagnostic = caught.value.diagnostic
    assert diagnostic["stage"] == "operation"
    assert diagnostic["code"] == "AMBIGUOUS_TARGET"
    assert diagnostic["actual"] == {"name": "Café", "matches": [U1, U2]}


def test_select_use_unique_name_and_missing_selectors():
    raw = copy.deepcopy(basis_raw())
    # Give u2 a unique label; the name then selects exactly one use.
    raw["film"]["tracks"][0]["items"][1]["name"] = "Second visit"
    result = select_use(raw, name="Second visit")
    assert result["selected"]["placement"] == U2
    with pytest.raises(InspectionError) as caught:
        select_use(basis_raw(), name="absent label")
    assert caught.value.code == "MISSING_MEDIA"
    with pytest.raises(InspectionError) as caught:
        select_use(basis_raw(), placement="C0/picture/nope")
    assert caught.value.code == "MISSING_MEDIA"
    with pytest.raises(InspectionError) as caught:
        select_use(basis_raw(), placement="Café")
    assert caught.value.code == "MISSING_MEDIA"


# ---------------------------------------------------------------------------
# Impact: pinned versus following placements
# ---------------------------------------------------------------------------

def test_impact_default_on_pinned_document():
    # tiny.json: u1 is pinned to cafe@7/A, u2 follows the cafe
    # picture default (cafe@8/B). Moving that default moves u2 only.
    result = impact(tiny_raw(), default=("cafe", "picture"))
    assert result["affected"] == [U2]
    rows = {r["placement"]: r for r in result["placements"]}
    assert rows[U1]["affected"] is False
    assert rows[U1]["pinned"] is True
    assert rows[U1]["selection_source"] == "local-pin"
    assert rows[U2]["affected"] is True
    assert rows[U2]["pinned"] is False
    assert rows[U2]["selection_source"] == "family-default"
    # The score placement is outside the default scope: counted, not listed.
    assert result["omitted"] == 1
    assert result["total_placements"] == 3


def test_impact_default_on_basis_moves_both_followers():
    result = impact(basis_raw(), default=("cafe", "picture"))
    assert result["affected"] == [U1, U2]
    assert result["unaffected_count"] == 0
    assert result["omitted"] == 1


def test_impact_default_is_per_definition_and_family():
    result = impact(tiny_raw(), default=("score", "audio"))
    assert result["affected"] == [SCORE]
    assert [r["placement"] for r in result["placements"]] == [SCORE]
    assert result["omitted"] == 2


def test_impact_definition_revision_pinned_and_following():
    by_member = impact(tiny_raw(), definition="cafe", revision=7,
                       member="A")
    assert by_member["affected"] == [U1]
    rows = {r["placement"]: r for r in by_member["placements"]}
    assert rows[U1]["pinned"] is True
    assert rows[U2]["affected"] is False
    by_revision = impact(tiny_raw(), definition="cafe", revision=8)
    assert by_revision["affected"] == [U2]
    whole = impact(basis_raw(), definition="cafe")
    assert whole["affected"] == [U1, U2]


def test_impact_placement_is_scoped_to_itself():
    result = impact(trimmed_raw(), placement=U2)
    assert result["affected"] == [U2]
    assert [r["placement"] for r in result["placements"]] == [U2]
    assert result["omitted"] == 2
    assert result["returned"] == 1


def test_impact_requires_exactly_one_selector():
    with pytest.raises(InspectionError) as caught:
        impact(basis_raw())
    assert caught.value.code == "AMBIGUOUS_TARGET"
    with pytest.raises(InspectionError) as caught:
        impact(basis_raw(), placement=U1, definition="cafe")
    assert caught.value.code == "AMBIGUOUS_TARGET"


# ---------------------------------------------------------------------------
# Unresolved and out-of-range placements are reported, never guessed
# ---------------------------------------------------------------------------

def test_unresolved_default_reports_no_source():
    raw = basis_raw()
    raw["defaults"][0]["revision"] = 99
    result = uses(raw, definition="cafe")
    assert [m["status"] for m in result["matches"]] == [
        "unresolved", "unresolved"]
    assert result["matches"][0]["code"] == "UNRESOLVED"
    assert result["matches"][0]["revision"] is None
    assert result["matches"][0]["source_range"] is None
    framed = at_frame(raw, 0)
    pic = by_placement(framed["contributors"], U1)
    assert pic["status"] == "unresolved"
    assert pic["source_index"] is None
    music = by_placement(framed["contributors"], SCORE)
    assert music["source_index"] == 0


def test_range_exceeds_member_reports_code():
    raw = basis_raw()
    # u1 enters at 48 for 72 frames: 48 + 72 = 120 exceeds the
    # 96-frame member, so resolution fails without clamping.
    raw["film"]["tracks"][0]["items"][0]["in"] = {
        "num": "48", "den": "1", "unit": "frames"}
    result = uses(raw, placement=U1)
    match = result["matches"][0]
    assert match["status"] == "unresolved"
    assert match["code"] == "RANGE_EXCEEDS_MEMBER"
    assert match["source_range"] is None
    assert match["revision"] == 7
    assert match["member"] == "A"


# ---------------------------------------------------------------------------
# CLI: compact and machine-readable output over one model
# ---------------------------------------------------------------------------

def test_cli_at_frame_json(capsys):
    assert main([str(TRIMMED), "--at", "132", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    pic = by_placement(result["contributors"], GAP_TRAILING)
    assert pic["fill"] == "black"
    music = by_placement(result["contributors"], SCORE)
    assert music["source_index"] == 264000


def test_cli_at_frame_human_is_bounded(capsys):
    assert main([str(TRIMMED), "--at", "132"]) == 0
    out = capsys.readouterr().out
    assert GAP_TRAILING in out
    assert "264000" in out
    assert "track=music" in out
    # Only contributors are named; the whole timeline is not returned.
    assert U1 not in out
    assert U2 not in out


def test_cli_outline_json(capsys):
    assert main([str(TINY), "--outline", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["omitted"] == 0
    assert result["counts"]["placements"] == 3


def test_cli_uses_by_name_json(capsys):
    assert main([str(BASIS), "--uses", "--name", "Café", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert [m["placement"] for m in result["matches"]] == [U1, U2]


def test_cli_select_and_impact_json(capsys):
    assert main([str(TINY), "--select-placement", U1, "--json"]) == 0
    out = capsys.readouterr().out
    selected = json.loads(out)["selected"]
    assert selected["member"] == "A"
    assert selected["revision"] == 7
    assert U2 not in out

    assert main([str(TINY), "--impact-default", "cafe/picture",
                 "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["affected"] == [U2]

    assert main([str(TINY), "--impact-definition", "cafe@7:A",
                 "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["affected"] == [U1]


def test_cli_ambiguous_name_diagnostic(capsys):
    assert main([str(BASIS), "--select-name", "Café", "--json"]) == 2
    diagnostic = json.loads(capsys.readouterr().out)
    assert diagnostic["code"] == "AMBIGUOUS_TARGET"
    assert diagnostic["stage"] == "operation"
    assert diagnostic["actual"]["matches"] == [U1, U2]


def test_cli_negative_frame_diagnostic(capsys):
    assert main([str(BASIS), "--at", "-1", "--json"]) == 2
    diagnostic = json.loads(capsys.readouterr().out)
    assert diagnostic["code"] == "INVALID_RANGE"


def test_module_invocation(capsys):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        [sys.executable, "-m", "open_timeline.inspect",
         str(BASIS), "--at", "71", "--json"],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
        check=False)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    pic = by_placement(result["contributors"], U1)
    assert pic["source_index"] == 95


# ---------------------------------------------------------------------------
# Unsupported required data fails clearly
# ---------------------------------------------------------------------------

def test_otio_and_malformed_inputs_fail_clearly(tmp_path, capsys):
    otio = tmp_path / "tiny.otio"
    otio.write_text("{}", encoding="utf-8")
    assert main([str(otio), "--json"]) == 2
    diagnostic = json.loads(capsys.readouterr().out)
    assert diagnostic["code"] == "INVALID_SCHEMA"
    assert "editable view" in diagnostic["remedy"]

    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    assert main([str(broken), "--json"]) == 2
    diagnostic = json.loads(capsys.readouterr().out)
    assert diagnostic["code"] == "INVALID_SCHEMA"

    assert main([str(tmp_path / "missing.json"), "--json"]) == 2
    diagnostic = json.loads(capsys.readouterr().out)
    assert diagnostic["code"] == "INVALID_SCHEMA"


def test_invalid_schema_version_fails_at_boundary():
    raw = basis_raw()
    raw["schema_version"] = 1
    with pytest.raises(InspectionError) as caught:
        outline(raw)
    assert caught.value.code == "INVALID_SCHEMA"
    assert caught.value.diagnostic["path"] == "schema_version"
    assert caught.value.diagnostic["stage"] == "structure"


def test_bad_queries_fail_clearly():
    with pytest.raises(InspectionError) as caught:
        at_frame(basis_raw(), -1)
    assert caught.value.code == "INVALID_RANGE"
    with pytest.raises(InspectionError) as caught:
        at_frame(basis_raw(), 1.5)
    assert caught.value.code == "INVALID_RANGE"
    with pytest.raises(InspectionError) as caught:
        outline(basis_raw(), limit=-1)
    assert caught.value.code == "INVALID_RANGE"
    # Functions also accept a path to the decoded JSON file.
    assert load_raw(BASIS)["document_id"] == "doc/cafe-twice"
    assert at_frame(BASIS, 71)["contributors"][0]["source_index"] == 95
