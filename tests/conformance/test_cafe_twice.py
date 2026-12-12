"""Conformance tests for the offline Cafe reference corpus (Section 14.1).

Expected values below are derived from the written rules alone (the
Section 8.5 traces, Section 6.1 probe media, and Section 6.3 gaps), not
from the runner under test. Planted failures run on copies under a
temporary directory; the checked-in corpus is never mutated.
"""
import copy
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "corpus" / "cafe"
DIGEST_A = "sha256:7e3a7400e6b4ad374e557d1e808dd69a8d3a25f48bf413f9fee353bd42c46b8f"
DIGEST_B = "sha256:6e3f79c2d7d25e288528ab6e60c4b823ff33f8be77169e774db00cd17c7be329"
DIGEST_S = "sha256:" + "5a" * 32
CASE_IDS = ["cafe.basis", "cafe.trim", "cafe.pin", "duplicate.identical"]


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_corpus(manifest):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "open_timeline.corpus", str(manifest)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env=env)
    assert result.stderr == "", result.stderr
    assert len(result.stdout.strip().splitlines()) == 1, result.stdout
    return result.returncode, json.loads(result.stdout), result.stdout


def copy_corpus(tmp_path):
    target = tmp_path / "cafe"
    shutil.copytree(CORPUS, target)
    return target


def case_result(payload, case_id):
    return next(c for c in payload["cases"] if c["id"] == case_id)


def range_of(result):
    start = int(result["source_range"]["start"]["num"])
    duration = int(result["source_range"]["duration"]["num"])
    return start, start + duration


def expected_pcm_hashes(samples=288000):
    left_h, right_h, stereo_h = (hashlib.sha256() for _ in range(3))
    for n in range(samples):
        left = (n % 257) - 128
        left_h.update(struct.pack("<h", left))
        right_h.update(struct.pack("<h", -left))
        stereo_h.update(struct.pack("<hh", left, -left))
    return {"samples_per_channel": samples,
            "left_sha256": "sha256:" + left_h.hexdigest(),
            "right_sha256": "sha256:" + right_h.hexdigest(),
            "stereo_sha256": "sha256:" + stereo_h.hexdigest()}


def test_clean_corpus_run_passes_in_manifest_order():
    code, payload, _out = run_corpus("corpus/cafe/manifest.json")
    assert code == 0
    assert payload["schema_version"] == 0
    assert [c["id"] for c in payload["cases"]] == CASE_IDS
    assert all(c["passed"] for c in payload["cases"])
    assert all(c["differences"] == [] for c in payload["cases"])


def test_manifest_shape():
    manifest = load_json(CORPUS / "manifest.json")
    assert manifest["schema_version"] == 0
    assert [c["id"] for c in manifest["cases"]] == CASE_IDS
    for case in manifest["cases"]:
        assert (CORPUS / case["input"]).is_file()
        assert (CORPUS / case["expected"]).is_file()
        assert len(case["media"]) == 3
        for entry in case["media"]:
            assert entry["digest"].startswith("sha256:")
            assert len(entry["digest"]) == len("sha256:") + 64
    assert "operations" not in manifest["cases"][0]
    assert manifest["cases"][1]["operations"] == "ops/trim.json"
    assert manifest["cases"][2]["operations"] == "ops/pin.json"
    assert "operations" not in manifest["cases"][3]


def test_media_synthesized_in_temp_dir_matches_manifest(tmp_path):
    manifest = load_json(CORPUS / "manifest.json")
    media = manifest["cases"][0]["media"]
    assert all(c["media"] == media for c in manifest["cases"])
    for entry in media:
        recipe = load_json(CORPUS / entry["path"])
        if recipe["kind"] == "plate":
            data = b"".join(bytes((n + 1, 0, 0))
                            for n in range(recipe["frames"]))
            assert len(data) == 96 * 3
            for n in (0, 71, 95):
                assert tuple(data[3 * n:3 * n + 3]) == (n + 1, 0, 0)
        else:
            assert recipe["kind"] == "pcm"
            data = b"".join(
                struct.pack("<hh", (n % 257) - 128, -((n % 257) - 128))
                for n in range(recipe["samples"]))
            assert len(data) == 288000 * 4
            assert struct.unpack_from("<hh", data, 0) == (-128, 128)
            assert struct.unpack_from("<hh", data, 256 * 4) == (128, -128)
            last = 287999 * 4
            assert struct.unpack_from("<hh", data, last) == (31, -31)
        written = tmp_path / Path(entry["path"]).name
        written.write_bytes(data)
        digest = "sha256:" + hashlib.sha256(written.read_bytes()).hexdigest()
        assert digest == entry["digest"], entry["path"]


def test_expected_traces_basis_trim_pin():
    basis = load_json(CORPUS / "expected" / "basis.json")
    trim = load_json(CORPUS / "expected" / "trim.json")
    pin = load_json(CORPUS / "expected" / "pin.json")

    def by_placement(expected):
        return {r["placement"]: r for r in expected["resolution"]}

    # Basis: picture default A at revision 7, no pins, durations 72 and 72.
    res = by_placement(basis)
    assert [r["placement"] for r in basis["resolution"]] == [
        "C0/picture/u1", "C0/picture/u2", "C0/music/score"]
    for placement in ("C0/picture/u1", "C0/picture/u2"):
        assert (res[placement]["revision"], res[placement]["member"]) == (7, "A")
        assert res[placement]["selection_source"] == "family-default"
        assert res[placement]["digest"] == DIGEST_A
        assert range_of(res[placement]) == (24, 96)
    assert range_of(res["C0/music/score"]) == (0, 288000)
    assert res["C0/music/score"]["digest"] == DIGEST_S

    # Step T: only u2 trims (72 to 60); u1 and score untouched.
    res = by_placement(trim)
    assert range_of(res["C0/picture/u1"]) == (24, 96)
    assert (res["C0/picture/u2"]["revision"], res["C0/picture/u2"]["member"]) == (7, "A")
    assert res["C0/picture/u2"]["selection_source"] == "family-default"
    assert range_of(res["C0/picture/u2"]) == (24, 84)
    assert range_of(res["C0/music/score"]) == (0, 288000)

    # Step P: u1 pinned to A7; u2 follows the picture default to B8.
    res = by_placement(pin)
    assert res["C0/picture/u1"]["selection_source"] == "local-pin"
    assert (res["C0/picture/u1"]["revision"], res["C0/picture/u1"]["member"]) == (7, "A")
    assert res["C0/picture/u1"]["digest"] == DIGEST_A
    assert range_of(res["C0/picture/u1"]) == (24, 96)
    assert (res["C0/picture/u2"]["revision"], res["C0/picture/u2"]["member"]) == (8, "B")
    assert res["C0/picture/u2"]["digest"] == DIGEST_B
    assert res["C0/picture/u2"]["selection_source"] == "family-default"
    assert range_of(res["C0/picture/u2"]) == (24, 84)
    assert (res["C0/music/score"]["revision"], res["C0/music/score"]["member"]) == (1, "S")
    assert res["C0/music/score"]["selection_source"] == "family-default"

    # Views: pin view is the frozen example; music never moves.
    assert pin["view"] == load_json(ROOT / "examples" / "tiny.json")
    music = lambda view: view["film"]["tracks"][1]
    assert music(basis["view"]) == music(trim["view"]) == music(pin["view"])
    pic = lambda view: view["film"]["tracks"][0]["items"]
    assert "pins" not in pic(basis["view"])[0]
    assert pic(basis["view"])[1]["duration"] == {"num": "72", "den": "1", "unit": "frames"}
    assert pic(trim["view"])[1]["duration"] == {"num": "60", "den": "1", "unit": "frames"}
    for view in (basis["view"], trim["view"], pin["view"]):
        assert pic(view)[1]["note"] == "two visits"
        assert pic(view)[1]["extensions"] == {"vendor.extra": {"k": [0, False, "é"]}}

    # Frame probes at 71, 72, 131, 132 over all 144 frames.
    for expected in (basis, trim, pin):
        assert set(expected["frames"]) == {str(i) for i in range(144)}
    probes = lambda e, f: (e["frames"][str(f)]["placement"],
                           e["frames"][str(f)]["label"],
                           e["frames"][str(f)]["rgb"])
    for expected in (basis, trim, pin):
        assert probes(expected, 71) == ("C0/picture/u1", 95, [96, 0, 0])
        assert probes(expected, 72) == ("C0/picture/u2", 24, [25, 0, 0])
        assert probes(expected, 131) == ("C0/picture/u2", 83, [84, 0, 0])
    assert probes(basis, 132) == ("C0/picture/u2", 84, [85, 0, 0])
    for expected in (trim, pin):
        assert probes(expected, 132) == ("C0/picture/gap/trailing", None, [0, 0, 0])
        assert probes(expected, 143) == ("C0/picture/gap/trailing", None, [0, 0, 0])

    # All 288000 samples per channel, identical across basis, trim, pin.
    pcm = expected_pcm_hashes()
    assert pcm["samples_per_channel"] == 288000
    assert basis["pcm"] == trim["pcm"] == pin["pcm"] == pcm


def test_duplicate_expected_is_refusal_with_unchanged_input():
    expected = load_json(CORPUS / "expected" / "duplicate.json")
    source = load_json(CORPUS / "inputs" / "duplicate.json")
    assert expected["view"] == source
    assert "resolution" not in expected and "frames" not in expected
    assert expected["diagnostics"] == [{
        "stage": "identity", "code": "DEFINITION_CONFLICT",
        "path": "definitions/cafe@7",
        "paths": ["definitions[0]", "definitions[3]"],
        "kind": "identical_duplicate",
        "expected": "unique (definition, revision) key",
        "actual": {"definition": "cafe", "revision": 7, "count": 2},
        "remedy": "keep one body for (cafe, 7) and renumber or remove the other"}]


def reordered_keys(value):
    if isinstance(value, dict):
        return {key: reordered_keys(value[key])
                for key in reversed(list(value))}
    if isinstance(value, list):
        return [reordered_keys(item) for item in value]
    return value


def run_definition_duplicate_case(tmp_path, first_value, copy_value, kind,
                                  reorder_copy=False):
    doc = load_json(ROOT / "examples" / "tiny.json")
    first = copy.deepcopy(doc["definitions"][0])
    duplicate = copy.deepcopy(doc["definitions"][0])
    first["extensions"] = {"vendor.extra": {"k": first_value}}
    duplicate["extensions"] = {"vendor.extra": {"k": copy_value}}
    if reorder_copy:
        duplicate = reordered_keys(duplicate)
    doc["definitions"] = [first, duplicate, *doc["definitions"][1:]]
    expected = {
        "view": doc,
        "diagnostics": [{
            "stage": "identity", "code": "DEFINITION_CONFLICT",
            "path": "definitions/cafe@7",
            "paths": ["definitions[0]", "definitions[1]"],
            "kind": kind,
            "expected": "unique (definition, revision) key",
            "actual": {"definition": "cafe", "revision": 7, "count": 2},
            "remedy": "keep one body for (cafe, 7) and renumber or remove the other"}]}
    base = tmp_path / "duplicate-definition"
    base.mkdir()
    (base / "input.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    (base / "expected.json").write_text(
        json.dumps(expected, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {"schema_version": 0, "cases": [{
        "id": "duplicate.definition", "input": "input.json",
        "expected": "expected.json", "media": []}]}
    (base / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    code, payload, _out = run_corpus(base / "manifest.json")
    assert code == 0
    assert payload["cases"] == [{"id": "duplicate.definition",
                                 "passed": True, "differences": []}]


def test_duplicate_definition_nested_zero_vs_false_is_conflicting(tmp_path):
    run_definition_duplicate_case(tmp_path, 0, False, "conflicting_duplicate")


def test_duplicate_definition_array_one_vs_true_is_conflicting(tmp_path):
    run_definition_duplicate_case(tmp_path, [1], [True],
                                  "conflicting_duplicate")


def test_duplicate_definition_identical_reordered_keys_is_identical(tmp_path):
    value = [0, False, "é"]
    run_definition_duplicate_case(tmp_path, value, value,
                                  "identical_duplicate", reorder_copy=True)


def test_duplicate_definition_nested_numbers_compare_by_value(tmp_path):
    run_definition_duplicate_case(tmp_path, [{"n": 1}, 0], [{"n": 1.0}, -0.0],
                                  "identical_duplicate", reorder_copy=True)


def test_duplicate_definition_adjacent_large_integers_conflict(tmp_path):
    run_definition_duplicate_case(tmp_path, 2**53, 2**53 + 1,
                                  "conflicting_duplicate")


def test_duplicate_definition_float_and_boolean_conflict(tmp_path):
    run_definition_duplicate_case(tmp_path, [1.0], [True],
                                  "conflicting_duplicate")


def test_duplicate_definition_array_order_matters(tmp_path):
    run_definition_duplicate_case(tmp_path, [1, 2], [2, 1],
                                  "conflicting_duplicate")


def test_planted_frame_132_change_fails(tmp_path):
    corpus = copy_corpus(tmp_path)
    expected_path = corpus / "expected" / "trim.json"
    expected = load_json(expected_path)
    expected["frames"]["132"]["rgb"] = [9, 9, 9]
    expected_path.write_text(json.dumps(expected, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    code, payload, _out = run_corpus(corpus / "manifest.json")
    assert code != 0
    failed = case_result(payload, "cafe.trim")
    assert failed["passed"] is False
    assert "frames/132" in failed["differences"]
    assert case_result(payload, "cafe.basis")["passed"] is True
    assert case_result(payload, "cafe.pin")["passed"] is True


def test_planted_wrong_use_trim_fails(tmp_path):
    corpus = copy_corpus(tmp_path)
    ops_path = corpus / "ops" / "trim.json"
    ops = load_json(ops_path)
    ops["operations"][0]["target"] = "C0/picture/u1"
    ops_path.write_text(json.dumps(ops, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    code, payload, _out = run_corpus(corpus / "manifest.json")
    assert code != 0
    failed = case_result(payload, "cafe.trim")
    assert failed["passed"] is False
    assert any("items/0" in diff for diff in failed["differences"])
    assert "frames/132" not in failed["differences"]


def test_planted_media_hash_change_fails(tmp_path):
    corpus = copy_corpus(tmp_path)
    manifest_path = corpus / "manifest.json"
    manifest = load_json(manifest_path)
    digest = manifest["cases"][0]["media"][0]["digest"]
    replacement = "0" if digest[7] != "0" else "1"
    manifest["cases"][0]["media"][0]["digest"] = digest[:7] + replacement + digest[8:]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    code, payload, _out = run_corpus(corpus / "manifest.json")
    assert code != 0
    failed = case_result(payload, "cafe.basis")
    assert failed["passed"] is False
    assert "media/media/cafe-a.json" in failed["differences"]


def test_planted_pin_digest_change_fails(tmp_path):
    corpus = copy_corpus(tmp_path)
    ops_path = corpus / "ops" / "pin.json"
    ops = load_json(ops_path)
    digest = ops["operations"][0]["digest"]
    replacement = "0" if digest[7] != "0" else "1"
    ops["operations"][0]["digest"] = digest[:7] + replacement + digest[8:]
    ops_path.write_text(json.dumps(ops, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    code, payload, _out = run_corpus(corpus / "manifest.json")
    assert code != 0
    assert case_result(payload, "cafe.pin")["passed"] is False


def test_missing_expected_file_fails(tmp_path):
    corpus = copy_corpus(tmp_path)
    (corpus / "expected" / "basis.json").unlink()
    code, payload, _out = run_corpus(corpus / "manifest.json")
    assert code != 0
    failed = case_result(payload, "cafe.basis")
    assert failed["passed"] is False
    assert failed["differences"] == ["expected"]


def test_empty_manifest_fails(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema_version": 0, "cases": []}),
                        encoding="utf-8")
    code, payload, _out = run_corpus(manifest)
    assert code != 0
    assert payload == {"schema_version": 0, "cases": []}


def test_runner_is_read_only_and_deterministic(tmp_path):
    corpus = copy_corpus(tmp_path)

    def snapshot():
        return {str(p.relative_to(corpus)):
                hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(corpus.rglob("*.json"))}

    before = snapshot()
    code1, _payload1, out1 = run_corpus(corpus / "manifest.json")
    code2, _payload2, out2 = run_corpus(corpus / "manifest.json")
    assert code1 == code2 == 0
    assert out1 == out2
    assert snapshot() == before
