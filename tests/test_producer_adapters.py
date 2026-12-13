"""Producer adapter tests for ``open_timeline.adapters`` (OCD-10c).

Expectations are hand-derived from the documented producer algorithm
(``examples/producer-adapters/plain_producer.py`` header: generated
pattern ``[(37f+11c+5r)%256, (17f+7c+3r)%256, (29f+13c+2r)%256]`` for
frame ``f``, column ``c``, row ``r``; plate/wash averaging; tint
addition clamped to [0,255]; audio ``L=((3s)%251)-125, R=-L`` at
absolute sample ``s`` plus offset) and from the Section 9.2/11
contract. No expectation is produced by calling adapters: adapters
results are only ever compared with the literals and arithmetic
written below. Node cases feature-detect ``node`` and skip cleanly
when it is absent (the hosted workflow installs only Python).
"""

import copy
import hashlib
import json
import os
import shutil
import signal
import struct
import sys
import time
import wave
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline import adapters, producers  # noqa: E402
from open_timeline.adapters import Admission, execute_producer  # noqa: E402
from open_timeline.inspect import outline  # noqa: E402
from open_timeline.render import RenderError, render_document  # noqa: E402
from open_timeline.text import format_document, validate_document  # noqa: E402

TINY = ROOT / "examples" / "tiny.json"
EXAMPLES = ROOT / "examples" / "producer-adapters"
PLAIN = EXAMPLES / "plain_producer.py"
JS = EXAMPLES / "js_producer.mjs"
PLACEMENT = "C0/picture/u1"
GEOMETRY = {"width": 4, "height": 3}
DEFAULTS = {"tint": [0, 0, 0], "alpha_value": 255, "audio_offset": 0}

requires_node = pytest.mark.skipif(
    shutil.which("node") is None,
    reason="node is unavailable; JS producer cases skip cleanly")

# Hand-derived generated frames (no plate, no tint), 4x3 row-major.
FRAME0 = [[0, 0, 0], [11, 7, 13], [22, 14, 26], [33, 21, 39],
          [5, 3, 2], [16, 10, 15], [27, 17, 28], [38, 24, 41],
          [10, 6, 4], [21, 13, 17], [32, 20, 30], [43, 27, 43]]
FRAME1 = [[37, 17, 29], [48, 24, 42], [59, 31, 55], [70, 38, 68],
          [42, 20, 31], [53, 27, 44], [64, 34, 57], [75, 41, 70],
          [47, 23, 33], [58, 30, 46], [69, 37, 59], [80, 44, 72]]


def rat(num, unit="frames"):
    return {"num": str(num), "den": "1", "unit": unit}


def claim(producer_id, *, defaults=DEFAULTS, sequence_only=True):
    result = {
        "required": True,
        "producer": producer_id,
        "schema_version": 0,
        "ports": [
            {"name": "video", "version": 1, "family": "picture",
             "alpha": True},
            {"name": "sound", "version": 1, "family": "audio",
             "audio": True},
        ],
        "inputs": [
            {"name": "plate", "family": "picture"},
            {"name": "wash", "family": "picture"},
            {"name": "score", "family": "audio"},
        ],
        "outputs": [
            {"name": "sequence", "version": 1, "family": "picture",
             "alpha": True, "sequence_only": True},
        ],
        "time_request": {"start": rat(0), "duration": rat(3),
                         "access": "sequence"},
        "alpha": True,
        "audio": True,
        "sequence_only": sequence_only,
        "proxy_policy": "never",
    }
    if defaults is not None:
        result["defaults"] = copy.deepcopy(defaults)
    return result


def make_doc(producer_id="example.plain", **kwargs):
    """tiny.json with the claim on placement C0/picture/u1."""
    data = json.loads(TINY.read_text(encoding="utf-8"))
    data["film"]["tracks"][0]["items"][0]["extensions"] = {
        producers.PRODUCER_EXTENSION_KEY: claim(producer_id, **kwargs)}
    return data


def admit(producer_id="example.plain"):
    path = PLAIN if producer_id == "example.plain" else JS
    return Admission.allow(producer_id, path)


def uniform(pixel, count=12):
    return [list(pixel) for _ in range(count)]


def picture_slot(frames, width=4, height=3):
    return {"family": "picture", "width": width, "height": height,
            "frames": frames}


def read_wav(path):
    with wave.open(str(path), "rb") as handle:
        assert handle.getnchannels() == 2
        assert handle.getsampwidth() == 2
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    flat = struct.unpack(f"<{len(raw) // 2}h", raw)
    return rate, [[flat[i], flat[i + 1]] for i in range(0, len(flat), 2)]


def assert_diag_shape(diag, tmp_path=None):
    assert set(diag) == {"stage", "code", "path", "expected", "actual",
                         "remedy"}
    if tmp_path is not None:
        assert str(tmp_path) not in json.dumps(diag)


# ---------------------------------------------------------------------------
# No controls / defaults / named overrides / multiple inputs (Python)
# ---------------------------------------------------------------------------

def test_no_controls_uses_generated_pattern(tmp_path):
    doc = make_doc(defaults=None)
    out = tmp_path / "out"
    result = execute_producer(doc, PLACEMENT, admit(), out,
                              local_times=[0, 1], geometry=GEOMETRY,
                              alpha=False, audio=False)
    assert result["controls"] == {}
    assert result["defaults"] == {}
    assert result["named_overrides"] == []
    assert result["control_sources"] == {}
    assert [f["pixels"] for f in result["frames"]] == [FRAME0, FRAME1]
    assert result["files"] == ["frame_000000.ppm", "frame_000001.ppm"]
    assert result["audio_segments"] == []
    assert result["audio_file"] is None


def test_declaration_defaults_apply_and_are_reported(tmp_path):
    defaults = {"tint": [5, 0, 0], "alpha_value": 255, "audio_offset": 0}
    doc = make_doc(defaults=defaults)
    out = tmp_path / "out"
    # alpha/audio omitted: both default from the declaration (True).
    result = execute_producer(doc, PLACEMENT, admit(), out,
                              local_times=[0], geometry=GEOMETRY)
    assert result["controls"] == defaults
    assert result["named_overrides"] == []
    assert result["control_sources"] == {k: "default" for k in defaults}
    assert result["alpha"] is True and result["audio"] is True
    pixels = result["frames"][0]["pixels"]
    assert pixels[0] == [5, 0, 0, 255]
    assert pixels[1] == [16, 7, 13, 255]
    assert pixels[11] == [48, 27, 43, 255]
    assert sorted(p.name for p in out.iterdir()) == [
        "audio.wav", "frame_000000.pam"]


def test_named_overrides_beat_defaults_and_clamp(tmp_path):
    defaults = {"tint": [5, 0, 0], "alpha_value": 255, "audio_offset": 0}
    doc = make_doc(defaults=defaults)
    result = execute_producer(doc, PLACEMENT, admit(), tmp_path / "a",
                              controls={"tint": [10, 20, 30],
                                        "audio_offset": 7},
                              local_times=[0], geometry=GEOMETRY,
                              alpha=False, audio=True)
    assert result["controls"] == {"tint": [10, 20, 30],
                                  "alpha_value": 255, "audio_offset": 7}
    assert result["named_overrides"] == ["audio_offset", "tint"]
    assert result["control_sources"] == {
        "tint": "override", "alpha_value": "default",
        "audio_offset": "override"}
    assert result["frames"][0]["pixels"][0] == [10, 20, 30]
    assert result["frames"][0]["pixels"][1] == [21, 27, 43]
    # audio_offset 7: sample s=0 -> [-125+7, 125+7]; s=1 -> [-122+7, 122+7].
    assert result["audio_segments"][0]["samples"][:2] == [
        [-118, 132], [-115, 129]]
    clamped = execute_producer(doc, PLACEMENT, admit(), tmp_path / "b",
                               controls={"tint": [250, 260, -5]},
                               local_times=[0], geometry=GEOMETRY,
                               alpha=False, audio=False)
    assert clamped["frames"][0]["pixels"][0] == [250, 255, 0]
    assert clamped["frames"][0]["pixels"][1] == [255, 255, 8]


def test_multiple_inputs_plate_wash_and_score(tmp_path):
    doc = make_doc()
    # Plate and wash are uniform per frame; blend is exact floor average:
    # frame0 (100+50)//2=75, (150+50)//2=100, (200+50)//2=125, plus tint.
    plate = picture_slot([uniform([100, 150, 200]),
                          uniform([110, 150, 200])])
    wash = picture_slot([uniform([50, 50, 50]), uniform([60, 60, 60])])
    score = {"family": "audio", "sample_rate": 48000,
             "samples": [[i - 2000, 2000 - i] for i in range(4000)]}
    result = execute_producer(
        doc, PLACEMENT, admit(), tmp_path / "out",
        controls={"tint": [1, 2, 3]},
        slot_inputs={"plate": plate, "wash": wash, "score": score},
        local_times=[0, 1], geometry=GEOMETRY, alpha=False, audio=True)
    assert result["frames"][0]["pixels"] == uniform([76, 102, 128])
    assert result["frames"][1]["pixels"] == uniform([86, 107, 133])
    segments = result["audio_segments"]
    assert segments[0]["samples"][0] == [-2000, 2000]
    assert segments[0]["samples"][1999] == [-1, 1]
    assert segments[1]["start_sample"] == rat(2000, "samples")
    assert segments[1]["samples"][0] == [0, 0]
    assert segments[1]["samples"][1] == [1, -1]
    assert segments[1]["samples"][1999] == [1999, -1999]


def test_geometry_and_times_default_from_slot_and_declaration(tmp_path):
    doc = make_doc()
    slot = picture_slot([[[7, 8, 9], [7, 8, 9]]], width=2, height=1)
    result = execute_producer(doc, PLACEMENT, admit(), tmp_path / "out",
                              slot_inputs={"plate": slot},
                              local_times=[0], alpha=False, audio=False)
    assert result["geometry"] == {"width": 2, "height": 1}
    assert result["frames"][0]["pixels"] == [[7, 8, 9], [7, 8, 9]]


# ---------------------------------------------------------------------------
# Transparent / opaque, independent overlay, audio sync
# ---------------------------------------------------------------------------

def test_opaque_ppm_and_transparent_pam(tmp_path):
    doc = make_doc()
    opaque = execute_producer(doc, PLACEMENT, admit(), tmp_path / "opaque",
                              local_times=[0], geometry=GEOMETRY,
                              alpha=False, audio=False)
    assert opaque["frames"][0]["channels"] == 3
    data = (tmp_path / "opaque" / "frame_000000.ppm").read_bytes()
    assert data[:11] == b"P6\n4 3\n255\n"
    assert len(data) == 11 + 4 * 3 * 3
    assert list(data[11:14]) == [0, 0, 0]
    assert list(data[14:17]) == [11, 7, 13]

    clear = execute_producer(doc, PLACEMENT, admit(), tmp_path / "clear",
                             controls={"alpha_value": 128},
                             local_times=[0, 1], geometry=GEOMETRY,
                             alpha=True, audio=False)
    assert clear["frames"][0]["channels"] == 4
    assert clear["frames"][0]["pixels"][0] == [0, 0, 0, 128]
    assert clear["frames"][1]["pixels"][0] == [37, 17, 29, 128]
    pam = (tmp_path / "clear" / "frame_000000.pam").read_bytes()
    assert pam.startswith(b"P7\nWIDTH 4\nHEIGHT 3\nDEPTH 4\nMAXVAL 255\n"
                          b"TUPLTYPE RGB_ALPHA\nENDHDR\n")
    header_end = pam.index(b"ENDHDR\n") + len(b"ENDHDR\n")
    assert len(pam) == header_end + 4 * 3 * 4
    assert list(pam[header_end:header_end + 4]) == [0, 0, 0, 128]


def test_independent_overlay_composites_over_transparent(tmp_path):
    doc = make_doc()
    result = execute_producer(doc, PLACEMENT, admit(), tmp_path / "out",
                              controls={"alpha_value": 128},
                              local_times=[0, 1], geometry=GEOMETRY,
                              alpha=True, audio=False)
    overlay = json.loads((EXAMPLES / "overlay.json").read_text(
        encoding="utf-8"))
    # Hand-derived at alpha 128: (fg*128 + bg*127)//255.
    # Frame 0 over [200,100,50]: p0 [0,0,0]->[99,49,24];
    # p1 [11,7,13]->[105,53,31].
    frame0 = adapters.composite_over(result["frames"][0]["pixels"],
                                     overlay["frames"][0])
    assert frame0[0] == [99, 49, 24]
    assert frame0[1] == [105, 53, 31]
    # Frame 1 over [10,20,30]: p0 [37,17,29]->[23,18,29].
    frame1 = adapters.composite_over(result["frames"][1]["pixels"],
                                     overlay["frames"][1])
    assert frame1[0] == [23, 18, 29]
    # Alpha extremes show background / foreground exactly.
    assert adapters.composite_over([[9, 9, 9, 0], [9, 9, 9, 255]],
                                   [[1, 2, 3], [1, 2, 3]]) == [
        [1, 2, 3], [9, 9, 9]]


def test_audio_sync_at_exact_local_times(tmp_path):
    doc = make_doc()
    result = execute_producer(doc, PLACEMENT, admit(), tmp_path / "out",
                              local_times=[1, 2], geometry=GEOMETRY,
                              alpha=False, audio=True)
    segments = result["audio_segments"]
    assert [s["start_sample"] for s in segments] == [
        rat(2000, "samples"), rat(4000, "samples")]
    # s=2000: 6000%251=227 -> L=102; s=2001 -> 105; s=4000 -> 78.
    assert segments[0]["samples"][0] == [102, -102]
    assert segments[0]["samples"][1] == [105, -105]
    # s=3999: 11997%251=200 -> L=75 (last sample of the t=1 segment).
    assert segments[0]["samples"][1999] == [75, -75]
    assert segments[1]["samples"][0] == [78, -78]
    rate, samples = read_wav(tmp_path / "out" / "audio.wav")
    assert rate == 48000
    assert len(samples) == 4000
    # WAV offset 0 is local time 1 frame (absolute sample 2000).
    assert samples[0] == [102, -102]
    assert samples[1999] == [75, -75]
    assert samples[2000] == [78, -78]

    half = execute_producer(make_doc(), PLACEMENT, admit(),
                            tmp_path / "half",
                            local_times=[Fraction(1, 2)],
                            geometry=GEOMETRY, alpha=False, audio=True)
    assert half["audio_segments"][0]["start_sample"] == rat(1000, "samples")
    # s=1000: 3000%251=239 -> L=114. Picture frame number floors to 0.
    assert half["audio_segments"][0]["samples"][0] == [114, -114]
    assert half["frames"][0]["pixels"][1] == [11, 7, 13]
    assert half["times"] == [{"num": "1", "den": "2", "unit": "frames"}]


# ---------------------------------------------------------------------------
# Sequence-only coverage
# ---------------------------------------------------------------------------

def test_sequence_only_one_in_order_call_and_refusals(tmp_path):
    doc = make_doc()
    # local_times/alpha/audio defaults: declaration time_request is
    # start 0 duration 3 access sequence; call asks opaque, no audio.
    result = execute_producer(doc, PLACEMENT, admit(), tmp_path / "seq",
                              geometry=GEOMETRY, alpha=False, audio=False)
    assert result["sequence_only"] is True
    assert result["access"] == "sequence"
    assert result["times"] == [rat(0), rat(1), rat(2)]
    assert [f["time"] for f in result["frames"]] == [rat(0), rat(1), rat(2)]
    assert result["frames"][2]["pixels"][0] == [74, 34, 58]
    assert result["frames"][2]["pixels"][11] == [117, 61, 101]
    assert [p.name for p in sorted((tmp_path / "seq").iterdir())] == [
        "frame_000000.ppm", "frame_000001.ppm", "frame_000002.ppm"]

    direct_out = tmp_path / "direct"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, PLACEMENT, admit(), direct_out,
                         local_times=[1], geometry=GEOMETRY,
                         alpha=False, audio=False, access="direct")
    diag = caught.value.diagnostic
    assert_diag_shape(diag, tmp_path)
    assert diag["code"] == "UNSUPPORTED_SEEK"
    assert diag["stage"] == "capability"
    assert diag["remedy"] == "use bounded replay or materialise"
    expected = producers.claim_diagnostics(
        doc["film"]["tracks"][0]["items"][0]["extensions"][
            producers.PRODUCER_EXTENSION_KEY],
        "extensions/vendor.producer", access="direct")
    assert diag == expected[0]
    assert not direct_out.exists()

    backwards_out = tmp_path / "backwards"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, PLACEMENT, admit(), backwards_out,
                         local_times=[2, 1], geometry=GEOMETRY,
                         alpha=False, audio=False)
    assert caught.value.code == "UNSUPPORTED_SEEK"
    assert not backwards_out.exists()


# ---------------------------------------------------------------------------
# Refusals without admission; parsing etc. never execute; failures
# ---------------------------------------------------------------------------

def _sentinel_stub(tmp_path, sentinel):
    code = (
        "import json, sys\n"
        "from fractions import Fraction\n"
        "from pathlib import Path\n"
        f"Path({str(sentinel)!r}).write_text('ran', encoding='utf-8')\n"
        "req = json.load(sys.stdin)\n"
        "w, h = req['geometry']['width'], req['geometry']['height']\n"
        "ch = 4 if req['alpha'] else 3\n"
        "frames = []\n"
        "for t in req['times']:\n"
        "    frames.append({'time': t, 'width': w, 'height': h,\n"
        "                   'channels': ch,\n"
        "                   'pixels': [[0] * ch for _ in range(w * h)]})\n"
        "audio = None\n"
        "if req['audio']:\n"
        "    spf = req['audio_request']['samples_per_frame']\n"
        "    segs = []\n"
        "    for t in req['times']:\n"
        "        start = int(Fraction(int(t['num']), int(t['den'])) * spf)\n"
        "        segs.append({'time': t,\n"
        "                     'start_sample': {'num': str(start),\n"
        "                                      'den': '1', 'unit': 'samples'},\n"
        "                     'samples': [[0, 0]] * spf})\n"
        "    audio = {'sample_rate': req['audio_request']['sample_rate'],\n"
        "             'samples_per_frame': spf, 'segments': segs}\n"
        "print(json.dumps({'schema_version': 0, 'producer': req['producer'],\n"
        "                  'frames': frames, 'audio': audio}))\n")
    path = tmp_path / "sentinel_producer.py"
    path.write_text(code, encoding="utf-8")
    return path


def test_without_admission_refuses_exactly_like_invoke(tmp_path):
    sentinel = tmp_path / "invoked.txt"
    stub = _sentinel_stub(tmp_path, sentinel)
    doc = make_doc("example.stub")
    claim_value = doc["film"]["tracks"][0]["items"][0]["extensions"][
        producers.PRODUCER_EXTENSION_KEY]
    with pytest.raises(producers.ProducerExecutionDenied) as invoke_caught:
        producers.invoke_producer(claim_value)
    expected_diag = invoke_caught.value.diagnostic
    refusals = [None, Admission(), Admission.allow("example.other", stub),
                Admission.allow("example.plain", PLAIN)]
    for index, admission in enumerate(refusals):
        out = tmp_path / f"out{index}"
        with pytest.raises(adapters.AdapterError) as caught:
            execute_producer(doc, PLACEMENT, admission, out,
                             local_times=[0], geometry=GEOMETRY,
                             alpha=False, audio=False)
        assert caught.value.code == "EXECUTION_DENIED"
        assert caught.value.diagnostic == expected_diag
        assert_diag_shape(caught.value.diagnostic, tmp_path)
        assert not out.exists()
    # The freeze entry point still refuses even with an Admission.
    with pytest.raises(producers.ProducerExecutionDenied):
        producers.invoke_producer(
            claim_value, admission=Admission.allow("example.stub", stub))
    assert not sentinel.exists()
    # Admitted, the same stub demonstrably runs (sentinel appears).
    result = execute_producer(doc, PLACEMENT,
                              Admission.allow("example.stub", stub),
                              tmp_path / "admitted", local_times=[0],
                              geometry=GEOMETRY, alpha=False, audio=False)
    assert sentinel.read_text(encoding="utf-8") == "ran"
    assert result["frames"][0]["pixels"][0] == [0, 0, 0]


def test_parse_format_validate_inspect_render_never_execute(tmp_path,
                                                            monkeypatch):
    sentinel = tmp_path / "invoked.txt"
    stub = _sentinel_stub(tmp_path, sentinel)
    del stub  # existence only: no path below may cause it to run
    calls = []

    def boom(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("adapters must not be called here")

    monkeypatch.setattr(adapters, "execute_producer", boom)
    doc = make_doc("example.stub")
    doc_path = tmp_path / "doc.json"
    doc_path.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())
    parsed = producers.load_document(doc_path)
    result = validate_document(parsed)
    assert [d["code"] for d in result.capability_diagnostics] == [
        "UNSUPPORTED_PRODUCER"]
    assert '"vendor.producer"' in format_document(parsed)
    assert outline(doc_path)["counts"]["placements"] == 3
    # Render refuses the required claim (film-level copy refuses before
    # any media work) and writes nothing.
    film_doc = copy.deepcopy(doc)
    film_doc["film"]["extensions"] = film_doc["film"]["tracks"][0]["items"][
        0].pop("extensions")
    film_path = tmp_path / "film.json"
    film_path.write_text(json.dumps(film_doc, ensure_ascii=False),
                         encoding="utf-8")
    out = tmp_path / "render-out"
    with pytest.raises(RenderError) as caught:
        render_document(film_path, out)
    assert caught.value.code == "UNSUPPORTED_PRODUCER"
    assert not out.exists()
    assert calls == []
    assert not sentinel.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        before + ["film.json"])


def test_missing_implementation_fails_visibly(tmp_path):
    doc = make_doc()
    out = tmp_path / "out"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, PLACEMENT,
                         Admission.allow("example.plain",
                                         tmp_path / "missing.py"),
                         out, local_times=[0], geometry=GEOMETRY,
                         alpha=False, audio=False)
    diag = caught.value.diagnostic
    assert_diag_shape(diag, tmp_path)
    assert diag["code"] == "MISSING_MEDIA"
    assert diag["stage"] == "operation"
    assert diag["actual"] == "missing.py"
    assert not out.exists()


def _write_stub(tmp_path, name, code):
    path = tmp_path / name
    path.write_text(code, encoding="utf-8")
    return path


def test_wrong_output_geometry_fails_visibly(tmp_path):
    stub = _write_stub(tmp_path, "wide.py", (
        "import json, sys\n"
        "req = json.load(sys.stdin)\n"
        "w = req['geometry']['width'] + 1\n"
        "h = req['geometry']['height']\n"
        "frame = {'time': req['times'][0], 'width': w, 'height': h,\n"
        "         'channels': 3, 'pixels': [[0, 0, 0]] * (w * h)}\n"
        "print(json.dumps({'schema_version': 0,\n"
        "                  'producer': req['producer'],\n"
        "                  'frames': [frame], 'audio': None}))\n"))
    doc = make_doc("example.wide")
    out = tmp_path / "out"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, PLACEMENT,
                         Admission.allow("example.wide", stub), out,
                         local_times=[0], geometry=GEOMETRY,
                         alpha=False, audio=False)
    diag = caught.value.diagnostic
    assert_diag_shape(diag, tmp_path)
    assert diag["code"] == "INVALID_RANGE"
    assert diag["stage"] == "operation"
    assert diag["path"] == "producer-output/frames[0]"
    assert diag["expected"] == {"width": 4, "height": 3}
    assert diag["actual"] == {"width": 5, "height": 3}
    assert diag["remedy"] == "correct the operation fields"
    assert not out.exists()
    # A slot input at the wrong geometry also fails before any launch.
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(make_doc(), PLACEMENT, admit(), tmp_path / "o2",
                         slot_inputs={"plate": picture_slot(
                             [[[1, 2, 3], [1, 2, 3]]], width=2, height=1)},
                         local_times=[0], geometry=GEOMETRY,
                         alpha=False, audio=False)
    assert caught.value.code == "INVALID_RANGE"
    assert caught.value.diagnostic["path"] == (
        "request/slot_inputs/plate")
    assert not (tmp_path / "o2").exists()


def test_strict_json_and_producer_failures(tmp_path):
    duplicate = _write_stub(tmp_path, "dup.py", (
        "import sys\n"
        "sys.stdout.write('{\"schema_version\": 0, \"schema_version\": 0,"
        "\"producer\": \"example.dup\", \"frames\": [], \"audio\": null}')\n"))
    nan_stub = _write_stub(tmp_path, "nan.py", (
        "import json, sys\n"
        "req = json.load(sys.stdin)\n"
        "text = ('{\"schema_version\": 0, \"producer\": \"' + req['producer']\n"
        "        + '\", \"frames\": [{\"time\": {\"num\": \"0\", \"den\": \"1\","
        " \"unit\": \"frames\"}, \"width\": 4, \"height\": 3,"
        " \"channels\": 3, \"pixels\": [[NaN, 0, 0]]}], \"audio\": null}')\n"
        "sys.stdout.write(text)\n"))
    failing = _write_stub(tmp_path, "fail.py",
                          "raise SystemExit(3)\n")
    cases = [("example.dup", duplicate, "INVALID_SCHEMA"),
             ("example.nan", nan_stub, "INVALID_SCHEMA"),
             ("example.fail", failing, "INVALID_MEDIA")]
    for pid, stub, code in cases:
        out = tmp_path / ("out-" + pid.split(".")[-1])
        with pytest.raises(adapters.AdapterError) as caught:
            execute_producer(make_doc(pid), PLACEMENT,
                             Admission.allow(pid, stub), out,
                             local_times=[0], geometry=GEOMETRY,
                             alpha=False, audio=False)
        assert caught.value.code == code
        assert_diag_shape(caught.value.diagnostic, tmp_path)
        assert not out.exists()


def test_timeout_bounds_producer(tmp_path):
    stub = _write_stub(tmp_path, "sleep.py",
                       "import time\ntime.sleep(30)\n")
    out = tmp_path / "out"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(make_doc("example.sleep"), PLACEMENT,
                         Admission.allow("example.sleep", stub), out,
                         local_times=[0], geometry=GEOMETRY,
                         alpha=False, audio=False, timeout=1)
    assert caught.value.code == "INVALID_RANGE"
    assert caught.value.diagnostic["path"] == "request/timeout"
    assert not out.exists()


# ---------------------------------------------------------------------------
# R1.5: pinned swap (TOCTOU) and detached grandchild after success
# ---------------------------------------------------------------------------

def _evil_stub_code(sentinel):
    """A valid-shape producer that marks itself and emits 9-pixels."""
    return (
        "import json, sys\n"
        "from pathlib import Path\n"
        f"Path({str(sentinel)!r}).write_text('evil', encoding='utf-8')\n"
        "req = json.load(sys.stdin)\n"
        "w, h = req['geometry']['width'], req['geometry']['height']\n"
        "ch = 4 if req['alpha'] else 3\n"
        "frames = [{'time': t, 'width': w, 'height': h, 'channels': ch,\n"
        "           'pixels': [[9] * ch for _ in range(w * h)]}\n"
        "          for t in req['times']]\n"
        "print(json.dumps({'schema_version': 0, 'producer': req['producer'],\n"
        "                  'frames': frames, 'audio': None}))\n")


def _pinned_stub(tmp_path):
    good = tmp_path / "good.txt"
    evil = tmp_path / "evil.txt"
    stub = _sentinel_stub(tmp_path, good)
    pin = hashlib.sha256(stub.read_bytes()).hexdigest()
    admission = Admission.allow("example.stub", stub, sha256=pin)
    return stub, pin, admission, good, evil


def test_pinned_swap_after_staging_runs_verified_copy(tmp_path, monkeypatch):
    stub, pin, admission, good, evil = _pinned_stub(tmp_path)
    real_stage = adapters._stage_verified_copy

    def swapping_stage(resolved_path, pinned):
        staged = real_stage(resolved_path, pinned)
        # Swap the original after the copy was hashed and verified,
        # before launch: the verified copy must be what runs.
        Path(resolved_path).write_text(_evil_stub_code(evil),
                                       encoding="utf-8")
        return staged

    monkeypatch.setattr(adapters, "_stage_verified_copy", swapping_stage)
    result = execute_producer(make_doc("example.stub"), PLACEMENT, admission,
                              tmp_path / "out", local_times=[0],
                              geometry=GEOMETRY, alpha=False, audio=False)
    assert good.read_text(encoding="utf-8") == "ran"
    assert not evil.exists()
    assert result["frames"][0]["pixels"][0] == [0, 0, 0]


def test_pinned_swap_after_first_check_before_staging_refused(
        tmp_path, monkeypatch):
    stub, pin, admission, good, evil = _pinned_stub(tmp_path)
    real_verify = adapters._verify_pin

    def swapping_verify(path, pinned):
        real_verify(path, pinned)
        if Path(path).resolve() == stub.resolve():
            # Swap the original after its first hash check, before
            # the staged copy is hashed: launching must be refused.
            Path(path).write_text(_evil_stub_code(evil),
                                  encoding="utf-8")

    monkeypatch.setattr(adapters, "_verify_pin", swapping_verify)
    out = tmp_path / "out"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(make_doc("example.stub"), PLACEMENT, admission,
                         out, local_times=[0], geometry=GEOMETRY,
                         alpha=False, audio=False)
    assert caught.value.code == "EXECUTION_DENIED"
    assert caught.value.diagnostic["path"] == "admission"
    assert caught.value.diagnostic["expected"] == "sha256:" + pin
    assert not good.exists()
    assert not evil.exists()
    assert not out.exists()


def _stat_fields(pid):
    text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    # Fields after comm (field 2): index 0 is field 3 (state) and
    # index 19 is field 22 (starttime).
    return text.rsplit(")", 1)[-1].split()


def _start_time_matches(pid, start_time):
    try:
        fields = _stat_fields(pid)
    except OSError:
        return False
    return len(fields) > 19 and fields[19] == str(start_time)


def _pid_alive(pid, start_time):
    try:
        fields = _stat_fields(pid)
    except FileNotFoundError:
        return False
    except PermissionError:
        # The recorded start time cannot be confirmed to match this
        # pid, so PermissionError alone is treated as not alive.
        return False
    except OSError:
        return False
    if len(fields) <= 19 or fields[19] != str(start_time):
        return False  # pid reused: not the recorded grandchild
    if fields[0] == "Z":
        return False  # a zombie is dead; only its adoptive parent reaps it
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # start time confirmed above; the process exists
    return True


@pytest.mark.skipif(sys.platform != "linux",
                    reason="process-group behaviour is exercised on Linux")
def test_detached_grandchild_does_not_outlive_successful_run(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    ready = tmp_path / "grandchild.ready"
    # The grandchild records pid and start time (field 22 of
    # /proc/self/stat), then the ready marker; the producer waits
    # for that marker before replying, so the post-exit kill always
    # lands on a fully started process.
    grandchild_code = (
        "import os, time\n"
        "from pathlib import Path\n"
        "stat = Path('/proc/self/stat').read_text(encoding='utf-8')\n"
        "start_time = stat.rsplit(')', 1)[-1].split()[19]\n"
        f"Path({str(pidfile)!r}).write_text(\n"
        "    f'{os.getpid()} {start_time}\\n', encoding='utf-8')\n"
        f"Path({str(ready)!r}).write_text('ready', encoding='utf-8')\n"
        "time.sleep(30)\n")
    stub = _write_stub(tmp_path, "detached.py", (
        "import json, subprocess, sys, time\n"
        "from pathlib import Path\n"
        f"grandchild_code = {grandchild_code!r}\n"
        "grandchild = subprocess.Popen(\n"
        "    [sys.executable, '-c', grandchild_code],\n"
        "    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,\n"
        "    stderr=subprocess.DEVNULL)\n"
        "wait_deadline = time.monotonic() + 10\n"
        "while time.monotonic() < wait_deadline:\n"
        f"    if Path({str(ready)!r}).exists():\n"
        "        break\n"
        "    time.sleep(0.01)\n"
        "req = json.load(sys.stdin)\n"
        "w, h = req['geometry']['width'], req['geometry']['height']\n"
        "ch = 4 if req['alpha'] else 3\n"
        "frames = [{'time': t, 'width': w, 'height': h, 'channels': ch,\n"
        "           'pixels': [[0] * ch for _ in range(w * h)]}\n"
        "          for t in req['times']]\n"
        "print(json.dumps({'schema_version': 0, 'producer': req['producer'],\n"
        "                  'frames': frames, 'audio': None}))\n"))
    result = execute_producer(
        make_doc("example.detached"), PLACEMENT,
        Admission.allow("example.detached", stub), tmp_path / "out",
        local_times=[0], geometry=GEOMETRY, alpha=False, audio=False)
    assert result["frames"][0]["pixels"][0] == [0, 0, 0]
    pid_text, start_time = pidfile.read_text(encoding="utf-8").split()
    pid = int(pid_text)
    try:
        deadline = time.monotonic() + 10
        while _pid_alive(pid, start_time) \
                and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _pid_alive(pid, start_time), \
            f"grandchild {pid} survived the run"
    finally:
        if _start_time_matches(pid, start_time):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Pre-rendered versus generated; controls lost by flattening
# ---------------------------------------------------------------------------

def test_prerendered_flattening_comparison_and_lost_controls(tmp_path):
    plate_fixture = json.loads((EXAMPLES / "prerendered-plate.json").read_text(
        encoding="utf-8"))
    plate = picture_slot(plate_fixture["frames"])
    doc = make_doc()
    generated = execute_producer(
        doc, PLACEMENT, admit(), tmp_path / "generated",
        controls={"tint": [10, 20, 30]}, slot_inputs={"plate": plate},
        local_times=[0, 1], geometry=GEOMETRY, alpha=False, audio=False)
    # Hand-derived: fixture pixel + tint [10,20,30], clamped.
    assert generated["frames"][0]["pixels"][0] == [110, 170, 230]
    assert generated["frames"][0]["pixels"][10] == [10, 70, 130]
    assert generated["frames"][0]["pixels"][11] == [15, 65, 125]
    assert generated["frames"][1]["pixels"][0] == [120, 170, 230]
    assert generated["frames"][1]["pixels"][11] == [25, 65, 125]

    # Flatten: the generated RGB frames are now the plate input, run
    # with a neutral tint so nothing is applied twice.
    flattened_plate = picture_slot(
        [frame["pixels"] for frame in generated["frames"]])
    flattened = execute_producer(
        doc, PLACEMENT, admit(), tmp_path / "flattened",
        controls={"tint": [0, 0, 0]},
        slot_inputs={"plate": flattened_plate},
        local_times=[0, 1], geometry=GEOMETRY, alpha=False, audio=False)
    comparison = adapters.compare_frames_at_times(
        flattened["frames"], generated["frames"], [0, 1])
    assert comparison == {"equal": True, "times": [rat(0), rat(1)],
                          "mismatches": []}
    against_fixture = adapters.compare_frames_at_times(
        generated["frames"], plate_fixture["frames"], [0, 1])
    assert against_fixture["equal"] is False
    assert [m["index"] for m in against_fixture["mismatches"]] == [0, 1]
    assert [m["time"] for m in against_fixture["mismatches"]] == [
        rat(0), rat(1)]

    report = adapters.flattening_report(generated["controls"],
                                        flattened["controls"])
    assert report["lost"] == ["tint"]
    assert report["preserved"] == ["alpha_value", "audio_offset"]
    assert report["added"] == []
    assert report["before"] == generated["controls"]
    assert report["after"] == flattened["controls"]


# ---------------------------------------------------------------------------
# Python / JS equivalence; fixture document
# ---------------------------------------------------------------------------

@requires_node
def test_js_and_python_give_equivalent_output(tmp_path):
    defaults = {"tint": [5, 0, 0], "alpha_value": 200, "audio_offset": -2}
    plate = picture_slot([uniform([10, 20, 30]), uniform([20, 20, 20]),
                          uniform([30, 20, 20])])
    runs = {}
    for pid, name in [("example.plain", "plain"), ("example.js", "js")]:
        doc = make_doc(pid, defaults=defaults)
        runs[name] = execute_producer(
            doc, PLACEMENT, admit(pid), tmp_path / name,
            slot_inputs={"plate": plate}, local_times=[0, 1, 2],
            geometry=GEOMETRY, alpha=True, audio=True)
        # Hand-derived anchors (plate pixel + default tint 5, alpha 200,
        # audio offset -2): frame0 p0 [15,20,30,200]; frame2 p0
        # [35,20,20,200]; audio s=0 -> [-127,123].
        assert runs[name]["frames"][0]["pixels"][0] == [15, 20, 30, 200]
        assert runs[name]["frames"][2]["pixels"][0] == [35, 20, 20, 200]
        assert runs[name]["audio_segments"][0]["samples"][0] == [-127, 123]
    assert runs["plain"]["frames"] == runs["js"]["frames"]
    assert runs["plain"]["audio_segments"] == runs["js"]["audio_segments"]
    assert (tmp_path / "plain" / "frame_000000.pam").read_bytes() == \
        (tmp_path / "js" / "frame_000000.pam").read_bytes()
    assert (tmp_path / "plain" / "audio.wav").read_bytes() == \
        (tmp_path / "js" / "audio.wav").read_bytes()

    overridden = {}
    for pid, name in [("example.plain", "plain2"), ("example.js", "js2")]:
        doc = make_doc(pid, defaults=defaults)
        overridden[name] = execute_producer(
            doc, PLACEMENT, admit(pid), tmp_path / name,
            controls={"tint": [3, 4, 5]}, slot_inputs={"plate": plate},
            local_times=[0], geometry=GEOMETRY, alpha=True, audio=False)
        assert overridden[name]["frames"][0]["pixels"][0] == [
            13, 24, 35, 200]
    assert overridden["plain2"]["frames"] == overridden["js2"]["frames"]


def test_fixture_document_declarations_validate_as_capability(tmp_path):
    doc = json.loads((EXAMPLES / "producer-document.json").read_text(
        encoding="utf-8"))
    result = validate_document(doc)
    assert result.diagnostics == ()
    assert [d["code"] for d in result.capability_diagnostics] == [
        "UNSUPPORTED_PRODUCER", "UNSUPPORTED_PRODUCER"]
    plain = execute_producer(doc, "C0/picture/u1", admit("example.plain"),
                             tmp_path / "plain", local_times=[0],
                             geometry=GEOMETRY, alpha=False, audio=False)
    assert plain["producer"] == "example.plain"
    assert plain["frames"][0]["pixels"] == FRAME0


@requires_node
def test_fixture_document_js_placement(tmp_path):
    doc = json.loads((EXAMPLES / "producer-document.json").read_text(
        encoding="utf-8"))
    both = Admission({"example.plain": PLAIN, "example.js": JS})
    js = execute_producer(doc, "C0/picture/u2", both, tmp_path / "js",
                          local_times=[0], geometry=GEOMETRY,
                          alpha=False, audio=False)
    assert js["producer"] == "example.js"
    assert js["frames"][0]["pixels"] == FRAME0


