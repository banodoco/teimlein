"""OCD-9: one implementation exposed to Python and TypeScript.

Both clients drive the same Section 12 batch protocol and the
inspect CLI as subprocesses and reimplement no editing rule.
Every expectation below is hard-coded from the contract
(Sections 8.5, 12.1-12.3) and the café basis geometry, never
computed by calling either client or ``open_timeline``; parity
between the clients is asserted on top of those values.
JS cases skip cleanly when ``node`` is absent.
"""

import importlib.util
import json
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASIS = ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node absent: JS client cases skip")

_spec = importlib.util.spec_from_file_location(
    "ocd9_python_client", ROOT / "clients" / "python" / "client.py")
py_client = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(py_client)

PROFILE = "provisional.open-timeline/otio-profile@0"


def rat(num, unit="frames"):
    return {"num": str(num), "den": "1", "unit": unit}


def trim_request(*, target="C0/picture/u2", expected=72, duration=60):
    return {
        "schema_version": 0,
        "profile_id": PROFILE,
        "basis": {"document_id": "doc/cafe-twice", "basis_id": "C0"},
        "clock_policy": {"fps": rat(24, "frames_per_second")},
        "operations": [{
            "id": "op1", "op": "trim_use", "target": target,
            "expected_duration": rat(expected), "duration": rat(duration),
        }],
        "expected_reads": [{
            "path": "film/tracks[0]/items[1]/duration",
            "value": rat(72),
        }],
    }


def fresh(tmp_path, name):
    doc = tmp_path / name
    shutil.copyfile(BASIS, doc)
    return doc


def js_driver(tmp_path):
    driver = tmp_path / "ocd9_driver.mjs"
    if not driver.exists():
        client_url = (ROOT / "clients" / "typescript" / "client.mjs").as_uri()
        driver.write_text(
            f'import {{ batch, inspect }} from "{client_url}";\n'
            'import fs from "node:fs";\n'
            "const [mode, doc, argPath] = process.argv.slice(2);\n"
            "const arg = JSON.parse(fs.readFileSync(argPath, 'utf-8'));\n"
            "try {\n"
            "  const result = mode === 'batch' ? batch(doc, arg.request)\n"
            "                                  : inspect(doc, arg);\n"
            "  console.log(JSON.stringify({ok: true, result}));\n"
            "} catch (e) {\n"
            "  console.log(JSON.stringify({ok: false,\n"
            "    diagnostic: e.diagnostic ?? null, message: e.message}));\n"
            "  process.exitCode = 3;\n"
            "}\n",
            encoding="utf-8")
    return driver


def run_js(tmp_path, mode, doc, arg):
    """Run the JS client in a fresh node process; return (ok, payload)."""
    arg_path = tmp_path / "js_arg.json"
    arg_path.write_text(json.dumps(arg, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(js_driver(tmp_path)), mode, str(doc), str(arg_path)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        timeout=180)
    payload = json.loads(proc.stdout)
    return payload["ok"], payload.get("result", payload.get("diagnostic"))


def js_batch(tmp_path, doc, request):
    ok, payload = run_js(tmp_path, "batch", doc, {"request": request})
    assert ok, payload
    return payload


def js_inspect(tmp_path, doc, options):
    return run_js(tmp_path, "inspect", doc, options)


EXPECTED_WINDOWS = [{
    "id": "C0/picture/u2",
    "before": {"start": rat(72), "end": rat(144)},
    "after": {"start": rat(72), "end": rat(132)},
}]
EXPECTED_PATCH = [{
    "path": "film/tracks[0]/items[1]/duration",
    "before": rat(72), "after": rat(60),
}]


def check_trim_response(response):
    assert response["status"] == "applied"
    assert response["basis"] == {"document_id": "doc/cafe-twice", "basis_id": "C0"}
    assert response["schema_version"] == 0
    assert response["profile_id"] == PROFILE
    assert response["omissions"] == []
    (result,) = response["results"]
    assert result["id"] == "op1"
    assert result["status"] == "applied"
    assert result["diagnostics"] == []
    # Scoped changed_ids and per-result windows, both (OCD-9d).
    assert result["changed_ids"] == ["C0/picture/gap/trailing", "C0/picture/u2"]
    assert result["windows"] == EXPECTED_WINDOWS
    assert response["patch"] == EXPECTED_PATCH


def check_trimmed_file(doc):
    view = json.loads(Path(doc).read_text(encoding="utf-8"))
    assert view["clock"] == {"fps": rat(24, "frames_per_second"), "sample_rate": 48000}
    assert view["film"]["duration"] == rat(144)
    picture = view["film"]["tracks"][0]["items"]
    music = view["film"]["tracks"][1]["items"]
    assert picture[0]["duration"] == rat(72)
    assert picture[1]["duration"] == rat(60)
    assert picture[1]["note"] == "two visits"
    assert picture[1]["extensions"] == {"vendor.extra": {"k": [0, False, "é"]}}
    assert music[0]["duration"] == rat(288000, "samples")
    return view


def test_python_client_cafe_trim(tmp_path):
    doc = fresh(tmp_path, "py_trim.json")
    response = py_client.batch(doc, trim_request())
    check_trim_response(response)
    check_trimmed_file(doc)
    at132 = py_client.inspect_doc(doc, at=132)
    gap = at132["contributors"][0]
    assert gap["placement"] == "C0/picture/gap/trailing"
    assert gap["fill"] == "black"
    assert gap["film_range"] == {"start": 132, "end": 144, "unit": "frames"}


@needs_node
def test_typescript_client_cafe_trim_identical(tmp_path):
    py_doc = fresh(tmp_path, "py_trim.json")
    py_response = py_client.batch(py_doc, trim_request())
    js_doc = fresh(tmp_path, "js_trim.json")
    js_response = js_batch(tmp_path, js_doc, trim_request())
    check_trim_response(js_response)
    assert js_response == py_response
    check_trimmed_file(js_doc)
    assert js_doc.read_bytes() == py_doc.read_bytes()


def check_refused(response, code, path):
    assert response["status"] == "refused"
    assert response["patch"] is None
    assert response["omissions"] == []
    (result,) = response["results"]
    assert result["status"] == "refused"
    assert result["changed_ids"] == []
    assert "windows" not in result
    (diagnostic,) = result["diagnostics"]
    assert diagnostic["code"] == code
    assert diagnostic["path"] == path
    assert diagnostic["operation_index"] == 0
    return diagnostic


def test_python_client_stale_basis(tmp_path):
    doc = fresh(tmp_path, "py_stale.json")
    before = doc.read_bytes()
    response = py_client.batch(doc, trim_request(expected=60))
    diagnostic = check_refused(response, "STALE_BASIS",
                               "film/tracks[0]/items[1]/duration")
    assert diagnostic["expected"] == rat(60)
    assert diagnostic["actual"] == rat(72)
    assert diagnostic["remedy"] == "re-inspect and reissue the batch"
    assert doc.read_bytes() == before


@needs_node
def test_typescript_client_stale_basis_identical(tmp_path):
    py_doc = fresh(tmp_path, "py_stale.json")
    py_response = py_client.batch(py_doc, trim_request(expected=60))
    js_doc = fresh(tmp_path, "js_stale.json")
    js_response = js_batch(tmp_path, js_doc, trim_request(expected=60))
    check_refused(js_response, "STALE_BASIS",
                  "film/tracks[0]/items[1]/duration")
    assert js_response == py_response
    assert js_doc.read_bytes() == BASIS.read_bytes()


def test_python_client_ambiguous_target(tmp_path):
    doc = fresh(tmp_path, "py_amb.json")
    before = doc.read_bytes()
    response = py_client.batch(doc, trim_request(target="Café"))
    diagnostic = check_refused(response, "AMBIGUOUS_TARGET", "target")
    assert diagnostic["expected"] == ["C0/picture/u1", "C0/picture/u2"]
    assert diagnostic["actual"] == "Café"
    assert doc.read_bytes() == before


@needs_node
def test_typescript_client_ambiguous_target_identical(tmp_path):
    py_doc = fresh(tmp_path, "py_amb.json")
    py_response = py_client.batch(py_doc, trim_request(target="Café"))
    js_doc = fresh(tmp_path, "js_amb.json")
    js_response = js_batch(tmp_path, js_doc, trim_request(target="Café"))
    check_refused(js_response, "AMBIGUOUS_TARGET", "target")
    assert js_response == py_response
    assert js_doc.read_bytes() == BASIS.read_bytes()


def check_inspect_queries(results):
    outline, at72, uses = results["outline"], results["at72"], results["uses"]
    # Clock and normalised counts, hard-coded from Sections 4.2/8.5.
    assert outline["clock"] == {"fps": rat(24, "frames_per_second"),
                                "sample_rate": 48000}
    assert outline["duration"] == rat(144)
    assert outline["film_id"] == "C0"
    assert outline["counts"]["tracks"] == 2
    assert outline["counts"]["placements"] == 3
    assert outline["counts"]["definitions"] == 3
    assert [p["placement"] for p in outline["placements"]] == [
        "C0/picture/u1", "C0/picture/u2", "C0/music/score"]
    assert [t["track_id"] for t in outline["tracks"]] == ["picture", "music"]
    # At frame 72 on the basis, u2 starts at source 24 and the
    # independent music placement is at sample 144000.
    assert at72["frame"] == 72
    assert at72["film_duration_frames"] == 144
    assert at72["in_range"] is True
    picture, music = at72["contributors"]
    assert picture["placement"] == "C0/picture/u2"
    assert picture["source_index"] == 24
    assert picture["film_range"] == {"start": 72, "end": 144, "unit": "frames"}
    assert picture["source_range"] == {"start": 24, "duration": 72, "unit": "frames"}
    assert music["placement"] == "C0/music/score"
    assert music["source_index"] == 144000
    assert music["film_range"] == {"start": 0, "end": 288000, "unit": "samples"}
    # A display-name read returns every match (Section 8.4).
    assert uses["query"] == {"name": "Café"}
    assert [m["placement"] for m in uses["matches"]] == [
        "C0/picture/u1", "C0/picture/u2"]
    assert uses["returned"] == 2
    assert uses["total_placements"] == 3


def py_inspect_queries(doc):
    return {
        "outline": py_client.inspect_doc(doc, outline=True),
        "at72": py_client.inspect_doc(doc, at=72),
        "uses": py_client.inspect_doc(doc, uses=True, name="Café"),
    }


def test_python_client_inspect_queries(tmp_path):
    doc = fresh(tmp_path, "py_inspect.json")
    check_inspect_queries(py_inspect_queries(doc))
    with pytest.raises(py_client.ClientError) as caught:
        py_client.inspect_doc(doc, select_name="Café")
    diagnostic = caught.value.diagnostic
    assert diagnostic["code"] == "AMBIGUOUS_TARGET"
    assert diagnostic["path"] == "query/name"
    assert diagnostic["actual"] == {
        "name": "Café", "matches": ["C0/picture/u1", "C0/picture/u2"]}


@needs_node
def test_typescript_client_inspect_queries_identical(tmp_path):
    doc = fresh(tmp_path, "js_inspect.json")
    py_results = py_inspect_queries(doc)
    check_inspect_queries(py_results)
    js_results = {}
    for key, options in (("outline", {"outline": True}), ("at72", {"at": 72}),
                         ("uses", {"uses": True, "name": "Café"})):
        ok, payload = js_inspect(tmp_path, doc, options)
        assert ok, payload
        js_results[key] = payload
    assert js_results == py_results
    ok, diagnostic = js_inspect(tmp_path, doc, {"selectName": "Café"})
    assert not ok
    assert diagnostic["code"] == "AMBIGUOUS_TARGET"
    assert diagnostic["actual"] == {
        "name": "Café", "matches": ["C0/picture/u1", "C0/picture/u2"]}
    # The basis file is untouched by read-only queries.
    assert doc.read_bytes() == BASIS.read_bytes()


def batch_ops():
    trim = {"id": "op1", "op": "trim_use", "target": "C0/picture/u2",
            "expected_duration": rat(72), "duration": rat(60)}
    note_u1 = {"id": "op2", "op": "annotate", "target": "C0/picture/u1",
               "note": "visited"}
    note_score = {"id": "op3", "op": "annotate", "target": "C0/music/score",
                  "note": "score note"}
    return [trim, note_u1, note_score]


def ops_request(ops):
    request = trim_request()
    request["operations"] = ops
    request["expected_reads"] = []
    return request


def test_batched_batch_matches_sequential_and_timings(tmp_path):
    """One 3-operation batch vs three single-operation batches.

    Correctness (identical file, scoped results) is asserted
    exactly; timing asserts only the robust order-of-magnitude
    fact that one process beats three fresh processes (medians
    of 3). Absolute numbers live in clients/DECISION.md.
    """
    ops = batch_ops()

    def py_batched(name):
        doc = fresh(tmp_path, name)
        started = time.perf_counter()
        response = py_client.batch(doc, ops_request(ops))
        return doc, response, time.perf_counter() - started

    def py_sequential(name):
        doc = fresh(tmp_path, name)
        started = time.perf_counter()
        response = None
        for op in ops:
            response = py_client.batch(doc, ops_request([op]))
        return doc, response, time.perf_counter() - started

    doc_b, response_b, _ = py_batched("batched.json")
    doc_s, response_s, _ = py_sequential("sequential.json")
    assert response_b["status"] == "applied"
    assert [r["id"] for r in response_b["results"]] == ["op1", "op2", "op3"]
    assert response_b["results"][0]["changed_ids"] == [
        "C0/picture/gap/trailing", "C0/picture/u2"]
    assert response_b["results"][0]["windows"] == EXPECTED_WINDOWS
    assert response_b["results"][1]["changed_ids"] == ["C0/picture/u1"]
    assert "windows" not in response_b["results"][1]
    assert response_b["results"][2]["changed_ids"] == ["C0/music/score"]
    assert response_s["status"] == "applied"
    assert doc_b.read_bytes() == doc_s.read_bytes()
    view = json.loads(doc_b.read_text(encoding="utf-8"))
    assert view["film"]["tracks"][0]["items"][0]["note"] == "visited"
    assert view["film"]["tracks"][1]["items"][0]["note"] == "score note"

    batched_times, sequential_times = [], []
    for rep in range(3):
        batched_times.append(py_batched(f"tb{rep}.json")[2])
        sequential_times.append(py_sequential(f"ts{rep}.json")[2])
    assert statistics.median(batched_times) > 0
    assert statistics.median(batched_times) < statistics.median(sequential_times)


@needs_node
def test_typescript_batched_batch_and_startup_timings(tmp_path):
    ops = batch_ops()
    js_doc = fresh(tmp_path, "js_batched.json")
    started = time.perf_counter()
    js_response = js_batch(tmp_path, js_doc, ops_request(ops))
    js_elapsed = time.perf_counter() - started
    assert js_response["status"] == "applied"
    assert [r["changed_ids"] for r in js_response["results"]] == [
        ["C0/picture/gap/trailing", "C0/picture/u2"],
        ["C0/picture/u1"],
        ["C0/music/score"],
    ]
    assert js_response["results"][0]["windows"] == EXPECTED_WINDOWS
    py_doc = fresh(tmp_path, "py_batched.json")
    py_response = py_client.batch(py_doc, ops_request(ops))
    assert js_response == py_response
    assert js_doc.read_bytes() == py_doc.read_bytes()
    # Process startup is measurable for both clients and finite;
    # no ordering is asserted between hosts (see DECISION.md).
    assert js_elapsed > 0
    for rep in range(2):
        doc = fresh(tmp_path, f"startup{rep}.json")
        started = time.perf_counter()
        ok, _payload = js_inspect(tmp_path, doc, {"outline": True})
        assert ok
        assert time.perf_counter() - started > 0
        started = time.perf_counter()
        py_client.inspect_doc(doc, outline=True)
        assert time.perf_counter() - started > 0


def test_clients_never_reimplement_editing_rules():
    py_source = (ROOT / "clients" / "python" / "client.py").read_text(encoding="utf-8")
    js_source = (ROOT / "clients" / "typescript" / "client.mjs").read_text(encoding="utf-8")
    # Both go through the existing CLI as subprocesses ...
    assert '"open_timeline.edit"' in py_source
    assert '"open_timeline.inspect"' in py_source
    assert '"open_timeline.edit"' in js_source
    assert '"open_timeline.inspect"' in js_source
    assert "spawnSync" in js_source
    assert "subprocess" in py_source
    # ... and neither imports timeline logic or builds OTIO data.
    assert "from open_timeline" not in py_source
    assert "import open_timeline" not in py_source
    for forbidden in ("OTIO_SCHEMA", "SerializableCollection", '"metadata":'):
        assert forbidden not in js_source
        assert forbidden not in py_source
    declarations = (ROOT / "clients" / "typescript" / "client.d.ts").read_text(encoding="utf-8")
    assert "declare function batch" in declarations
    assert "declare function inspect" in declarations
    assert (ROOT / "clients" / "python" / "example.py").exists()
    assert (ROOT / "clients" / "typescript" / "example.mjs").exists()
    assert (ROOT / "clients" / "DECISION.md").exists()


def test_python_client_rejects_nonfinite_before_cli(tmp_path):
    doc = fresh(tmp_path, "py_nonfinite.json")
    with pytest.raises(ValueError):
        py_client.batch(doc, {"schema_version": 0, "value": float("inf")})
    assert doc.read_bytes() == BASIS.read_bytes()


@needs_node
def test_typescript_client_rejects_nonfinite_before_cli(tmp_path):
    doc = fresh(tmp_path, "js_nonfinite.json")
    snippet = tmp_path / "nonfinite.mjs"
    client_url = (ROOT / "clients" / "typescript" / "client.mjs").as_uri()
    snippet.write_text(
        f'import {{ batch }} from "{client_url}";\n'
        f'batch("{doc.as_posix()}", {{schema_version: 0, value: Infinity}});\n',
        encoding="utf-8")
    proc = subprocess.run([NODE, str(snippet)], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=60)
    assert proc.returncode != 0
    assert "non-finite" in proc.stderr
    assert doc.read_bytes() == BASIS.read_bytes()


