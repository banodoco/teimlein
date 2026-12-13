"""OCD-9c portable-edit demonstration tests.

The non-OTIO steps run in hosted CI (pytest only): hand edit, client
edit, semantic equality, second reader, render, planted wrong
target / stale basis, and the strict reader.  OTIO tests call
``pytest.importorskip("opentimelineio")`` so they skip cleanly when
the stock reader is not installed; run them in a throwaway venv with
opentimelineio 0.18.1 to exercise step 8.
"""

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_DEMO_PATH = ROOT / "examples" / "portable-edit-demo" / "run_demo.py"
_spec = importlib.util.spec_from_file_location("portable_edit_demo", _DEMO_PATH)
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)

BASIS = ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
TINY = ROOT / "examples" / "tiny.json"


@pytest.fixture(scope="module")
def core_report(tmp_path_factory):
    """One non-OTIO demo run in a fresh directory, shared per module."""
    work = tmp_path_factory.mktemp("portable-edit-demo")
    return demo.run_demo(work, include_otio=False, log=lambda *_a: None)


def test_hand_edit_text_targets_only_u2():
    text = BASIS.read_text(encoding="utf-8")
    edited = demo.hand_edit_text(text)
    assert edited != text
    doc = json.loads(edited)
    picture = doc["film"]["tracks"][0]["items"]
    assert picture[0]["duration"] == {"num": "72", "den": "1", "unit": "frames"}
    assert picture[1]["duration"] == {"num": "60", "den": "1", "unit": "frames"}
    # Exactly one line differs from the basis text.
    before = text.splitlines()
    after = edited.splitlines()
    assert len(before) == len(after)
    assert [i for i, (a, b) in enumerate(zip(before, after)) if a != b] != []
    assert sum(1 for a, b in zip(before, after) if a != b) == 1
    basis_doc = json.loads(text)
    assert demo.semantic_diff(basis_doc, doc) == [{
        "path": "film/tracks[0]/items[1]/duration",
        "before": {"num": "72", "den": "1", "unit": "frames"},
        "after": {"num": "60", "den": "1", "unit": "frames"},
    }]


def test_hand_edit_text_refuses_missing_u2():
    with pytest.raises(ValueError):
        demo.hand_edit_text('{"item_id": "u1"}')


def test_independent_reader_derives_trailing_gap(tmp_path):
    hand = tmp_path / "hand.json"
    hand.write_text(demo.hand_edit_text(BASIS.read_text(encoding="utf-8")),
                    encoding="utf-8")
    read = demo.independent_reader(hand)
    assert read["document_id"] == "doc/cafe-twice"
    assert read["film_duration_frames"] == 144
    assert read["picture_u2"]["duration"] == 60
    assert read["picture_u2"]["film_range"] == [72, 132]
    assert read["picture_trailing_gap"] == {
        "item_id": "gap/trailing", "duration": 12, "film_range": [132, 144]}
    music = [t for t in read["tracks"] if t["track_id"] == "music"][0]
    assert music["trailing_gap"] is None
    assert music["authored_sum"] == 288000


def test_core_demo_report(core_report):
    assert core_report["core_passed"] is True
    assert core_report["astrid_on_path"] is None
    assert core_report["checks"]["hand_valid"] is True
    assert core_report["checks"]["inspect_expected"] is True
    assert core_report["checks"]["client_applied"] is True
    assert core_report["checks"]["semantic_equal"] is True
    assert core_report["checks"]["scoped_only_u2"] is True
    assert core_report["checks"]["second_reader_ok"] is True
    assert core_report["checks"]["render_ok"] is True
    assert core_report["checks"]["score_untouched"] is True
    assert core_report["checks"]["strict_refused"] is True
    assert core_report["basis_to_client_differing_lines"] == 1
    assert core_report["hand_diff"] == core_report["client_patch"]
    assert set(core_report["changed_ids"]) == {
        "C0/picture/u2", "C0/picture/gap/trailing"}


def test_core_demo_inspect_and_render_probes(core_report):
    inspected = core_report["inspected"]
    assert inspected["71"]["placement"] == "C0/picture/u1"
    assert inspected["71"]["source_index"] == 95
    assert inspected["72"]["placement"] == "C0/picture/u2"
    assert inspected["72"]["source_index"] == 24
    assert inspected["131"]["source_index"] == 83
    assert inspected["132"]["placement"] == "C0/picture/gap/trailing"
    assert inspected["132"]["fill"] == "black"
    assert inspected["143"]["fill"] == "black"

    result_render = core_report["render"]["result"]
    assert result_render["black_132_143"] is True
    assert tuple(result_render["frames"]["131"]) == (84, 0, 0)
    assert tuple(result_render["frames"]["132"]) == (0, 0, 0)
    assert tuple(result_render["frames"]["143"]) == (0, 0, 0)
    assert tuple(result_render["frames"]["71"]) == (96, 0, 0)
    assert result_render["audio"]["samples_per_channel"] == 288000
    assert result_render["audio"]["pcm_sha256"] == \
        core_report["render"]["basis"]["audio"]["pcm_sha256"]


def test_planted_wrong_target_and_stale_basis(core_report):
    wrong = core_report["wrong_target"]
    # A coherent trim of u1 (also 72 frames) is applied by the client;
    # the demo catches it by scoped patch/changed_ids, not by refusal.
    assert wrong["client_status"] == "applied"
    assert "C0/picture/u1" in wrong["changed_ids"]
    assert wrong["patch"][0]["path"] == "film/tracks[0]/items[0]/duration"
    assert wrong["demo_caught"] is True
    # Stale expected_duration and replay are refused, files untouched.
    assert core_report["checks"]["wrong_target_caught"] is True
    assert core_report["checks"]["stale_refused_untouched"] is True
    assert core_report["checks"]["replay_refused_untouched"] is True


def test_strict_reader_refusals(core_report):
    strict = core_report["strict"]
    for label in ("duplicate-key", "nan"):
        assert strict[label]["exit_code"] == 1
        codes = {d["code"] for d in strict[label]["diagnostics"]}
        assert codes == {"INVALID_SCHEMA"}


def test_otio_profile_roundtrip_and_stock_readback(tmp_path):
    pytest.importorskip("opentimelineio")
    for source in (BASIS, TINY):
        doc = json.loads(source.read_text(encoding="utf-8"))
        profile = demo.build_otio_profile(doc)
        assert demo.reconstruct_view(profile) == doc
        assert demo.diagnose_profile(profile) == []
        path = tmp_path / (source.stem + ".otio")
        path.write_text(json.dumps(profile, ensure_ascii=False),
                        encoding="utf-8")
        summary = demo.stock_readback(path)
        assert summary["timeline_duration"] == 144.0
        assert [t["name"] for t in summary["tracks"]] == ["picture", "music"]
        assert demo.reconstruct_view(
            demo.stock_roundtrip_profile(path)) == doc


def test_otio_native_only_trim_and_stripped_pin(tmp_path):
    pytest.importorskip("opentimelineio")
    doc = json.loads(TINY.read_text(encoding="utf-8"))
    profile = demo.build_otio_profile(doc)

    # (i) Native-only trim: range edited, metadata.p left at 60.
    native = copy.deepcopy(profile)
    clip = native["children"][0]["tracks"]["children"][0]["children"][1]
    assert clip["metadata"]["p"]["duration"]["num"] == "60"
    clip["source_range"]["duration"]["value"] = 48.0
    diags = demo.diagnose_profile(native)
    assert [d["kind"] for d in diags] == ["native-mismatch"]
    assert diags[0]["expected"] == 60.0 and diags[0]["actual"] == 48.0
    # The authored intent survives in metadata.p.
    assert demo.reconstruct_view(native) == doc

    # (ii) Stripped pin: metadata.p removed from the pinned u1 clip.
    stripped = copy.deepcopy(profile)
    stripped["children"][0]["tracks"]["children"][0]["children"][0]["metadata"] = {}
    path = tmp_path / "stripped.otio"
    path.write_text(json.dumps(stripped, ensure_ascii=False), encoding="utf-8")
    summary = demo.stock_readback(path)  # stock still opens it
    assert summary["tracks"][0]["items"][0]["active_media_reference_key"] == "A"
    diags = demo.diagnose_profile(stripped)
    assert [d["kind"] for d in diags] == ["missing-metadata-p"]
    with pytest.raises(demo.ProfileMetadataMissing):
        demo.reconstruct_view(stripped)
