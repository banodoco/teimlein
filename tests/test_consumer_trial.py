"""OCD-11 route N: independent consumer trial.

The consumer in ``trials/consumer/consumer.py`` is written only from
``spec/contract.md`` and the published docs. This test module never
imports the reference implementation either: expectations come from
the consumer or from hand-derived contract values, and every
reference result is obtained by driving the documented CLIs and
clients in subprocesses, exactly as a user would. OCD-11b fixed
UF-1 (OTIO profile CLI), UF-3 (renderer loss notices), UF-7
(compose transition-contributor labelling) and UF-2 (renderable
example); UF-6 is disclosed in docs/COMPATIBILITY.md. The step
functions assert the fixed behaviour exactly.
"""

import ast
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TRIAL_DIR = ROOT / "trials" / "consumer"
sys.path.insert(0, str(TRIAL_DIR))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


consumer = _load("ocd11_consumer", TRIAL_DIR / "consumer.py")
trial = _load("ocd11_run_trial", TRIAL_DIR / "run_trial.py")

WINTER = ROOT / "corpus" / "winter" / "winter.json"
NODE = shutil.which("node")


def test_consumer_module_has_no_reference_import():
    tree = ast.parse((TRIAL_DIR / "consumer.py").read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert not any(name.split(".")[0] == "open_timeline" for name in imported)
    assert "open_timeline" not in (TRIAL_DIR / "consumer.py").read_text(
        encoding="utf-8")


def test_step1_open_validate_outline_and_local_time(tmp_path):
    failures, details = trial.step_open_validate(tmp_path)
    assert failures == []
    assert details["layer_order"] == [
        "background", "picture", "reflection", "foreground", "titles", "music"]
    assert sorted(details["derived_gaps"]) == [
        "W/reflection/gap/trailing", "W/titles/gap/trailing"]
    # Hand-derived nested 2x probes (Section 6.1): 2x inside clip,
    # body gap at 264, warm clip afterwards.
    assert details["interior_probes"] == {
        "192": 96, "240": 192, "264": None, "288": 0, "479": 191}
    assert details["consumer_windows"]["W/picture/interior"] == [192, 480]
    assert details["consumer_windows"]["W/music/score"] == [0, 1440000]
    # UF-7 fixed: no unlabelled extras; both dissolve inputs at 191
    # and 192 are labelled transition contributors.
    assert details["compose_unlabelled_extras_uf7"] == []
    transition = {(e["frame"], e["placement"]): e
                  for e in details["compose_transition_contributors_uf7"]}
    assert sorted(transition) == [
        (191, "W/picture/arrival"), (191, "W/picture/interior"),
        (192, "W/picture/arrival"), (192, "W/picture/interior")]
    assert all(e["role"] == "transition_contributor"
               and e["transition_id"] == "arrive"
               for e in transition.values())
    assert transition[(191, "W/picture/interior")]["handle_local"] == "23"
    assert transition[(191, "W/picture/interior")]["in_placement_window"] is False
    assert transition[(192, "W/picture/arrival")]["handle_local"] == "192"
    assert transition[(192, "W/picture/arrival")]["in_placement_window"] is False
    assert transition[(192, "W/picture/interior")]["handle_local"] == "24"
    assert transition[(192, "W/picture/interior")]["source_index"] == 96


def test_step2_scoped_edit_windows_and_identity(tmp_path):
    failures, details = trial.step_scoped_edit(tmp_path)
    assert failures == []
    assert sorted(details["changed_ids_reference_order"]) == [
        "W/picture/departure", "W/picture/gap/trailing", "W/picture/interior"]
    assert details["patch"] == [{
        "path": "film/tracks[1]/items[1]/duration",
        "before": {"num": "288", "den": "1", "unit": "frames"},
        "after": {"num": "264", "den": "1", "unit": "frames"}}]
    windows = {w["id"]: w for w in details["windows"]}
    assert windows["W/picture/interior"]["after"]["end"] == {
        "num": "456", "den": "1", "unit": "frames"}
    assert windows["W/picture/departure"]["before"]["start"] == {
        "num": "480", "den": "1", "unit": "frames"}
    assert windows["W/picture/departure"]["after"]["start"] == {
        "num": "456", "den": "1", "unit": "frames"}
    assert details["edited_interior_source_at_455"] == 167


def test_step3_render_refusals_and_frame_labels(tmp_path):
    failures, details = trial.step_render(tmp_path)
    assert failures == []
    assert details["winter_as_is"]["exit_code"] != 0
    assert details["winter_as_is"]["stderr"] == (
        "INVALID_MEDIA: picture member is not binary PPM (P6)")
    assert "MISSING_MEDIA" in details["cafe_as_is"]["stderr"]
    assert details["cafe"]["mismatches"] == []
    assert details["cafe_trimmed"]["frame_131"]["got"] == (84, 0, 0)
    assert details["cafe_trimmed"]["frame_132"]["got"] == (0, 0, 0)
    # UF-2 fixed: the checked-in renderable example renders as-is.
    assert details["cafe_renderable_example"]["mismatches"] == []
    assert details["cafe_renderable_example"]["frames_checked"] == 144
    assert details["cafe_renderable_example"]["frame_0"] == (25, 0, 0)
    assert details["cafe_renderable_example"]["frame_131"] == (84, 0, 0)
    # UF-3 fixed: Winter's compose facts are reported, not dropped.
    notices = details["winter_renderable"]["renderer_loss_notices"]
    assert any("film/extensions/teimlein.compose" in line for line in notices)
    assert any("teimlein.compose" in line and "ignored" in line
               for line in notices)
    assert details["winter_renderable"]["mismatches"] == []
    assert details["winter_renderable"]["frames_checked"] == 720
    # UF-6: snow occludes, titles win only inside [48, 192).
    assert details["winter_renderable"]["frame_65_winner"] == "W/titles/title"
    assert details["winter_renderable"]["frame_192_winner"] == "W/foreground/snow"


def test_step4_interchange_stock_reader(tmp_path):
    failures, details = trial.step_interchange(tmp_path)
    assert failures == []
    assert details["byte_identical_to_checked_in_winter_otio"] is True
    assert details["otio_cli_write_exit"] == 0
    assert details["otio_cli_check_exit"] == 0
    assert details["otio_profile_module_no_args_exit"] == 2
    assert details["otio_profile_module_no_args_stdout"] == ""
    assert details["stock_timeline_name"] == "W"
    assert details["stock_track_order"] == [
        "background", "picture", "reflection", "foreground", "titles", "music"]
    assert details["stock_music_native_duration"] == 720.0
    assert details["stock_interior_native_range"] == {
        "start": 0.0, "duration": 240.0}
    assert details["stock_titles_clip_name"] == "Winter"


def test_step4_stock_otio_library_when_installed():
    otio = pytest.importorskip("opentimelineio")
    path = ROOT / "examples" / "interchange" / "winter.otio"
    obj = otio.adapters.read_from_file(str(path), adapter_name="otio_json")
    timeline = obj[0]
    assert timeline.name == "W"
    assert float(timeline.duration().value) == 720.0
    assert [t.name for t in timeline.tracks] == [
        "background", "picture", "reflection", "foreground", "titles", "music"]
    assert [float(c.source_range.duration.value)
            for c in timeline.tracks[1]] == [192.0, 240.0, 240.0]
    music = next(t for t in timeline.tracks if t.name == "music")
    assert float(music[0].source_range.duration.value) == 720.0
    titles = next(t for t in timeline.tracks if t.name == "titles")
    assert "Winter" in [c.name for c in titles]
    if hasattr(otio, "__version__"):
        print(f"OCD-11 stock OTIO version: {otio.__version__}")


def test_step5_required_producer_rejected(tmp_path):
    failures, details = trial.step_required_producer(tmp_path)
    assert failures == []
    assert details["consumer_code"] == "UNSUPPORTED_PRODUCER"
    assert details["consumer_path"] == (
        "film/tracks[0]/items[0]/extensions/vendor.producer")
    assert details["validate_exit"] != 0
    assert details["render_stderr"].startswith("UNSUPPORTED_PRODUCER")


def test_step6_benchmark_clients_print_medians(tmp_path, capsys):
    result = trial.benchmark(tmp_path / "bench", runs=7)
    medians = result["medians_ms"]
    assert medians["python_inspect_ms"] > 0
    assert medians["python_batch_ms"] > 0
    assert result["parity"]["python_batch_windows_match_consumer"] is True
    # Printed numbers are the hosted-CI different-environment record.
    # capsys.disabled() bypasses pytest capture (focused_proof runs
    # without -s), so the OCD11-BENCH line reaches the hosted log.
    with capsys.disabled():
        print(f"OCD11-BENCH medians_ms={json.dumps(medians)} "
              f"runs=7 python={result['python']} node={result['node']}",
              flush=True)
    if NODE is None:
        pytest.skip("node absent: TypeScript client cases skipped")
    assert medians["typescript_inspect_ms"] > 0
    assert medians["typescript_batch_ms"] > 0
    assert result["parity"]["typescript_inspect_identical_to_python"] is True
    assert result["parity"]["typescript_batch_identical_to_python"] is True


def test_hosted_bench_parsing_from_line_and_file(tmp_path):
    line = ('OCD11-BENCH medians_ms={"python_inspect_ms": 75.4, '
            '"python_batch_ms": 112.3, "typescript_inspect_ms": 103.7, '
            '"typescript_batch_ms": 142.5} runs=7 python=3.12.16 '
            'node=v22.23.5')
    hosted = trial.parse_hosted_bench(line)
    assert hosted["medians_ms"] == {
        "python_inspect_ms": 75.4, "python_batch_ms": 112.3,
        "typescript_inspect_ms": 103.7, "typescript_batch_ms": 142.5}
    assert (hosted["runs"], hosted["python"], hosted["node"]) == (
        7, "3.12.16", "v22.23.5")
    path = tmp_path / "hosted.txt"
    path.write_text(
        line + "\nGitHub-hosted ubuntu-24.04, [run 49061950064]"
        "(https://github.com/banodoco/teimlein/actions/runs/49061950064"
        "/job/150915368245) on `15a63aff`\n", encoding="utf-8")
    hosted = trial.parse_hosted_bench(str(path))
    assert hosted["run"] == "49061950064"
    assert hosted["environment"] == "ubuntu-24.04"
    assert hosted["commit"] == "15a63aff"
    assert trial._hosted_bullet(hosted) == (
        "- Hosted (different environment): GitHub-hosted ubuntu-24.04, "
        "Python 3.12.16, Node v22.23.5, [run 49061950064]"
        "(https://github.com/banodoco/teimlein/actions/runs/49061950064"
        "/job/150915368245) on `15a63aff`, medians of 7 runs: "
        "Python inspect 75.4 ms, Python batch 112.3 ms, "
        "TypeScript inspect 103.7 ms, TypeScript batch 142.5 ms "
        "(recorded by the orchestrator from the `OCD11-BENCH` log line).")
    with pytest.raises(ValueError):
        trial.parse_hosted_bench("no medians here")


def test_scorecard_lists_steps_losses_and_findings():
    text = (TRIAL_DIR / "SCORECARD.md").read_text(encoding="utf-8")
    for step in ("1-open-validate-outline", "2-scoped-edit", "3-render",
                 "4-interchange-otio", "5-required-producer", "6-benchmark"):
        assert step in text
    for code in ("UF-1", "UF-2", "UF-3", "UF-4",
                 "UF-5", "UF-6", "UF-7", "UF-8"):
        assert code in text
    assert "**UF-6** (disclosed)" in text
    assert text.count("(fixed)") >= 7
    assert "to be recorded by orchestrator" not in text
    # Hosted medians are a bullet alongside the local medians, keeping
    # the run, link, Python version and all four medians exactly.
    assert "- Hosted (different environment): GitHub-hosted ubuntu-24.04, " \
        "Python 3.12.16, Node v22.23.5, [run 49061950064]" \
        "(https://github.com/banodoco/teimlein/actions/runs/49061950064" \
        "/job/150915368245) on `15a63aff`, medians of 7 runs: " \
        "Python inspect 75.4 ms, Python batch 112.3 ms, " \
        "TypeScript inspect 103.7 ms, TypeScript batch 142.5 ms" in text
    assert "stock" in text.lower()
    assert "profile reader" in text.lower()
    # Consumer numbers in the scorecard must still be the consumer's.
    doc = consumer.load_view(WINTER)
    assert consumer.resolve_all(doc)[2]["source_range"]["duration"] == {
        "num": "240", "den": "1", "unit": "frames"}


def test_consumer_rejects_unknown_version_from_spec():
    doc = consumer.load_view(ROOT / "corpus" / "cafe" / "inputs" / "basis.json")
    broken = json.loads(json.dumps(doc))
    broken["schema_version"] = 9
    with pytest.raises(consumer.ConsumerError) as caught:
        consumer.load_view(broken)
    assert caught.value.code == "INVALID_SCHEMA"
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "open_timeline.text", "validate",
         str(ROOT / "corpus" / "cafe" / "inputs" / "basis.json"), "--json"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0
