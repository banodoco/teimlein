"""Reference-render tests for ``open_timeline.render`` (OCD-10a).

Media and expectations are derived independently from the contract:
Section 6.1 probe content (plate frame ``n`` is solid RGB
``(n + 1, 0, 0)``; score sample ``n`` is left ``(n mod 257) - 128``,
right ``-left``), Section 8.5 traces (both picture uses enter at
source 24; the trimmed use ends at film frame 132 leaving black), and
the 24 fps / 48000 Hz clock (2000 samples per frame, 288000 samples in
six seconds).  Synthetic media are generated in a temporary directory,
the document copies get the real SHA-256 digests of those files, and
the renderer output files are reopened and checked byte for byte.
The production module is never used to compute an expected value.
"""

import hashlib
import json
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline.render import RenderError, main, parse_range, read_pcm_wav, read_ppm_frames, render_document  # noqa: E402

WIDTH, HEIGHT = 4, 3
FPS_NUM, FPS_DEN = 24, 1
SAMPLE_RATE = 48000
SAMPLES_PER_FRAME = 2000  # 48000 / 24
FILM_FRAMES = 144
TOTAL_SAMPLES = 288000

_wav_cache = {}


# ---------------------------------------------------------------------------
# Synthetic media generation (Section 6.1), written to temporary files
# ---------------------------------------------------------------------------

def plate_data(frame_count=96, rgb=None):
    """Concatenated P6 PPM frames; frame n solid ``rgb(n)`` (default (n+1,0,0))."""
    rgb = rgb or (lambda n: (n + 1, 0, 0))
    header = f"P6\n{WIDTH} {HEIGHT}\n255\n".encode("ascii")
    out = bytearray()
    for n in range(frame_count):
        out += header
        out += bytes(rgb(n)) * (WIDTH * HEIGHT)
    return bytes(out)


def wav_data(sample_count=288000, stereo=None, rate=SAMPLE_RATE):
    stereo = stereo or (lambda n: ((n % 257) - 128, -((n % 257) - 128)))
    key = (sample_count, rate, stereo is None)
    if stereo is None and key in _wav_cache:
        return _wav_cache[key]
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"".join(
            struct.pack("<hh", *stereo(n)) for n in range(sample_count)))
    data = buf.getvalue()
    if stereo is None:
        _wav_cache[key] = data
    return data


def write_document(tmp_path, source_name, mutate=None, rgb=None, stereo=None):
    """Copy a corpus input into ``tmp_path`` with real local media + digests."""
    raw = json.loads((ROOT / "corpus" / "cafe" / "inputs" /
                      f"{source_name}.json").read_text(encoding="utf-8"))
    if mutate is not None:
        mutate(raw)
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    digest_map = {}
    for definition in raw["definitions"]:
        for member in definition["members"]:
            old_digest = member["digest"]
            if "frames" in member:
                extent = int(member["frames"]["num"])
                data = plate_data(extent, rgb=rgb)
                filename = f"{member['id']}.ppm"
            else:
                extent = int(member["samples"]["num"])
                data = wav_data(extent, stereo=stereo,
                                rate=member.get("sample_rate", SAMPLE_RATE))
                filename = f"{member['id']}.wav"
            (media_dir / filename).write_bytes(data)
            member["locator"] = f"media/{filename}"
            member["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
            digest_map[old_digest] = member["digest"]
    for track in raw["film"]["tracks"]:
        for item in track["items"]:
            for pin in item.get("pins", []) or []:
                if pin.get("digest") in digest_map:
                    pin["digest"] = digest_map[pin["digest"]]
    doc_path = tmp_path / "document.json"
    doc_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return doc_path


# ---------------------------------------------------------------------------
# Independent oracles and output readers
# ---------------------------------------------------------------------------

def expected_basis_rgb(frame):
    source = 24 + frame if frame < 72 else 24 + (frame - 72)
    return (source + 1, 0, 0)


def expected_trimmed_rgb(frame):
    if frame < 72:
        source = 24 + frame
    elif frame < 132:
        source = 24 + (frame - 72)
    else:
        return (0, 0, 0)
    return (source + 1, 0, 0)


def expected_pcm_bytes(first_sample, count, stereo=None):
    stereo = stereo or (lambda n: ((n % 257) - 128, -((n % 257) - 128)))
    return b"".join(struct.pack("<hh", *stereo(n))
                    for n in range(first_sample, first_sample + count))


def read_output_frame(path):
    parts = path.read_bytes().split(b"\n", 3)
    assert parts[0] == b"P6", path
    width, height = (int(part) for part in parts[1].split())
    assert parts[2] == b"255", path
    raster = parts[3]
    assert len(raster) == width * height * 3, path
    return width, height, raster


def assert_frame(path, expected_rgb):
    width, height, raster = read_output_frame(path)
    assert (width, height) == (WIDTH, HEIGHT)
    assert raster == bytes(expected_rgb) * (WIDTH * HEIGHT), path


def read_output_wav(path):
    with wave.open(str(path), "rb") as handle:
        params = (handle.getnchannels(), handle.getsampwidth(),
                  handle.getframerate(), handle.getnframes())
        raw = handle.readframes(handle.getnframes())
    return params, raw


def assert_audio(path, first_sample, expected_count):
    params, raw = read_output_wav(path)
    assert params == (2, 2, SAMPLE_RATE, expected_count)
    expected = expected_pcm_bytes(first_sample, expected_count)
    assert hashlib.sha256(raw).hexdigest() == hashlib.sha256(expected).hexdigest()
    assert raw == expected
    return raw


def run_cli(doc_path, out_dir, frame_range):
    return subprocess.run(
        [sys.executable, "-B", "-m", "open_timeline.render", str(doc_path),
         "--range", frame_range, "--out", str(out_dir)],
        cwd=ROOT, capture_output=True, text=True, timeout=120)


# ---------------------------------------------------------------------------
# Six-second renders: basis and trimmed
# ---------------------------------------------------------------------------

def test_basis_render_full_six_seconds(tmp_path):
    doc = write_document(tmp_path, "basis")
    out = tmp_path / "out"
    result = run_cli(doc, out, "0..144")
    assert result.returncode == 0, result.stderr
    names = sorted(p.name for p in out.glob("frame_*.ppm"))
    assert names == [f"frame_{i:06d}.ppm" for i in range(FILM_FRAMES)]
    for frame in range(FILM_FRAMES):
        assert_frame(out / f"frame_{frame:06d}.ppm", expected_basis_rgb(frame))
    # Boundary frames: end of first use (source 95) and start of second (24).
    assert_frame(out / "frame_000071.ppm", (96, 0, 0))
    assert_frame(out / "frame_000072.ppm", (25, 0, 0))
    assert_frame(out / "frame_000143.ppm", (96, 0, 0))
    raw = assert_audio(out / "audio.wav", 0, TOTAL_SAMPLES)
    samples = struct.unpack(f"<{TOTAL_SAMPLES * 2}h", raw)
    assert samples[0:2] == (-128, 128)
    assert samples[2 * 256:2 * 256 + 2] == (128, -128)
    # The final 24,000 stereo samples are the non-silent tail of the score.
    tail = samples[2 * 264000:]
    assert len(tail) == 48000
    assert tail[0:2] == (-67, 67)
    assert tail[-2:] == (31, -31)
    assert any(left != 0 for left in tail[0::2])


def test_trimmed_render_black_gap_and_continuous_score(tmp_path):
    doc = write_document(tmp_path, "trimmed")
    out = tmp_path / "out"
    assert main([str(doc), "--range", "0..144", "--out", str(out)]) == 0
    for frame in range(FILM_FRAMES):
        assert_frame(out / f"frame_{frame:06d}.ppm", expected_trimmed_rgb(frame))
    # Boundary frames named in the brief: 95 (film 71), 24 (film 72),
    # 83 (film 131, RGB (84,0,0)), then black from film 132 on.
    assert_frame(out / "frame_000071.ppm", (96, 0, 0))
    assert_frame(out / "frame_000072.ppm", (25, 0, 0))
    assert_frame(out / "frame_000131.ppm", (84, 0, 0))
    for frame in range(132, FILM_FRAMES):
        assert_frame(out / f"frame_{frame:06d}.ppm", (0, 0, 0))
    # The score runs continuously under the black gap: every one of the
    # 288,000 samples per channel still matches the Section 6.1 formula,
    # including the last 24,000 (film frames 132..143 = samples 264000..).
    raw = assert_audio(out / "audio.wav", 0, TOTAL_SAMPLES)
    samples = struct.unpack(f"<{TOTAL_SAMPLES * 2}h", raw)
    under_black_start = 132 * SAMPLES_PER_FRAME
    assert samples[2 * under_black_start:2 * under_black_start + 2] == (-67, 67)
    assert all(samples[2 * n] == (n % 257) - 128
               and samples[2 * n + 1] == -((n % 257) - 128)
               for n in range(under_black_start, TOTAL_SAMPLES))


# ---------------------------------------------------------------------------
# Ranges and changed input
# ---------------------------------------------------------------------------

def test_range_slice_agrees_with_full_and_through_black_boundary(tmp_path):
    doc = write_document(tmp_path, "trimmed")
    full = tmp_path / "full"
    sliced = tmp_path / "slice"
    assert main([str(doc), "--range", "0..144", "--out", str(full)]) == 0
    assert main([str(doc), "--range", "120..144", "--out", str(sliced)]) == 0
    names = sorted(p.name for p in sliced.glob("frame_*.ppm"))
    assert names == [f"frame_{i:06d}.ppm" for i in range(120, FILM_FRAMES)]
    for frame in range(120, FILM_FRAMES):
        assert (sliced / f"frame_{frame:06d}.ppm").read_bytes() == \
            (full / f"frame_{frame:06d}.ppm").read_bytes()
    assert_frame(sliced / "frame_000131.ppm", (84, 0, 0))
    assert_frame(sliced / "frame_000132.ppm", (0, 0, 0))
    _params, full_raw = read_output_wav(full / "audio.wav")
    _params, slice_raw = read_output_wav(sliced / "audio.wav")
    first = 120 * SAMPLES_PER_FRAME
    assert slice_raw == full_raw[first * 4:]
    assert slice_raw == expected_pcm_bytes(first, TOTAL_SAMPLES - first)


def test_black_only_slice_keeps_plate_size_and_score(tmp_path):
    doc = write_document(tmp_path, "trimmed")
    out = tmp_path / "black"
    assert main([str(doc), "--range", "132..144", "--out", str(out)]) == 0
    names = sorted(p.name for p in out.glob("frame_*.ppm"))
    assert names == [f"frame_{i:06d}.ppm" for i in range(132, FILM_FRAMES)]
    for frame in range(132, FILM_FRAMES):
        assert_frame(out / f"frame_{frame:06d}.ppm", (0, 0, 0))
    # Only the last 24,000 samples render, still following the score.
    assert_audio(out / "audio.wav", 264000, 24000)


def test_changed_input_media_changes_output(tmp_path):
    # A plate whose frame n is (200-n, 0, 0) and a score shifted by three
    # samples in its formula must render exactly that changed content:
    # the output follows the actual files, not the Section 6.1 defaults.
    doc = write_document(
        tmp_path, "basis",
        rgb=lambda n: (200 - n, 0, 0),
        stereo=lambda n: (((n + 3) % 257) - 128, -(((n + 3) % 257) - 128)))
    out = tmp_path / "out"
    assert main([str(doc), "--range", "0..144", "--out", str(out)]) == 0
    for frame in (0, 71, 72, 143):
        source = 24 + frame if frame < 72 else 24 + (frame - 72)
        assert_frame(out / f"frame_{frame:06d}.ppm", (200 - source, 0, 0))
    expected = expected_pcm_bytes(
        0, TOTAL_SAMPLES,
        stereo=lambda n: (((n + 3) % 257) - 128, -(((n + 3) % 257) - 128)))
    _params, raw = read_output_wav(out / "audio.wav")
    assert hashlib.sha256(raw).hexdigest() == hashlib.sha256(expected).hexdigest()
    assert raw != expected_pcm_bytes(0, TOTAL_SAMPLES)


def test_speed_two_consumes_source_twice_as_fast(tmp_path):
    def mutate(raw):
        items = raw["film"]["tracks"][0]["items"]
        for item in items:
            item["duration"] = {"num": "36", "den": "1", "unit": "frames"}
            item["speed"] = {"num": "2", "den": "1", "unit": "multiplier"}

    doc = write_document(tmp_path, "basis", mutate=mutate)
    out = tmp_path / "out"
    assert main([str(doc), "--range", "0..144", "--out", str(out)]) == 0
    for frame in range(FILM_FRAMES):
        if frame < 36:
            source = 24 + 2 * frame
        elif frame < 72:
            source = 24 + 2 * (frame - 36)
        else:
            source = None
        expected = (0, 0, 0) if source is None else (source + 1, 0, 0)
        assert_frame(out / f"frame_{frame:06d}.ppm", expected)
    assert_frame(out / "frame_000035.ppm", (95, 0, 0))
    assert_frame(out / "frame_000036.ppm", (25, 0, 0))
    assert_audio(out / "audio.wav", 0, TOTAL_SAMPLES)


def test_zero_gain_mutes_audio_slice(tmp_path):
    def mutate(raw):
        track = next(t for t in raw["film"]["tracks"] if t["family"] == "audio")
        track["items"][0]["effects"][0]["value"] = \
            {"num": "0", "den": "1", "unit": "linear"}

    doc = write_document(tmp_path, "basis", mutate=mutate)
    out = tmp_path / "out"
    assert main([str(doc), "--range", "0..2", "--out", str(out)]) == 0
    params, raw_pcm = read_output_wav(out / "audio.wav")
    assert params == (2, 2, SAMPLE_RATE, 2 * SAMPLES_PER_FRAME)
    assert raw_pcm == bytes(2 * SAMPLES_PER_FRAME * 4)


def test_parse_range():
    assert parse_range("0..144") == (0, 144)
    assert parse_range("132..144") == (132, 144)
    for bad in ("", "0-144", "144..0", "0..0", "-1..5", "0..", "a..b"):
        with pytest.raises(RenderError):
            parse_range(bad)


# ---------------------------------------------------------------------------
# Refusals happen before any output is written
# ---------------------------------------------------------------------------

def assert_refused_without_output(tmp_path, doc, code=None):
    out = tmp_path / "refused-out"
    with pytest.raises(RenderError) as caught:
        render_document(doc, out, (0, FILM_FRAMES))
    if code is not None:
        assert caught.value.code == code
    assert not out.exists() or not list(out.iterdir())


def test_missing_media_refused_before_output(tmp_path):
    doc = write_document(tmp_path, "basis")
    (tmp_path / "media" / "A.ppm").unlink()
    assert_refused_without_output(tmp_path, doc, "MISSING_MEDIA")


def test_missing_audio_refused_before_output(tmp_path):
    doc = write_document(tmp_path, "trimmed")
    (tmp_path / "media" / "S.wav").unlink()
    result = run_cli(doc, tmp_path / "refused-out", "0..144")
    assert result.returncode != 0
    assert "MISSING_MEDIA" in result.stderr
    out = tmp_path / "refused-out"
    assert not out.exists() or not list(out.iterdir())


def test_stale_digest_refused_before_output(tmp_path):
    doc = write_document(tmp_path, "basis")
    audio_path = tmp_path / "media" / "S.wav"
    tampered = bytearray(audio_path.read_bytes())
    tampered[100] ^= 0xFF
    audio_path.write_bytes(bytes(tampered))
    assert_refused_without_output(tmp_path, doc, "DIGEST_MISMATCH")


def test_unsupported_effect_refused_before_output(tmp_path):
    def mutate(raw):
        track = next(t for t in raw["film"]["tracks"] if t["family"] == "audio")
        track["items"][0]["effects"][0]["kind"] = "blur"

    doc = write_document(tmp_path, "basis", mutate=mutate)
    assert_refused_without_output(tmp_path, doc, "UNSUPPORTED_EFFECT")


def test_invalid_range_refused_before_output(tmp_path):
    doc = write_document(tmp_path, "basis")
    out = tmp_path / "refused-out"
    with pytest.raises(RenderError) as caught:
        render_document(doc, out, (0, FILM_FRAMES + 1))
    assert caught.value.code == "INVALID_RANGE"
    assert not out.exists()
    assert main([str(doc), "--range", "200..300", "--out", str(out)]) == 1
    assert not out.exists()


def test_unresolved_placement_refused_before_output(tmp_path):
    def mutate(raw):
        raw["defaults"] = [r for r in raw["defaults"]
                           if r["family"] != "picture"]

    doc = write_document(tmp_path, "basis", mutate=mutate)
    assert_refused_without_output(tmp_path, doc, "UNRESOLVED")


# ---------------------------------------------------------------------------
# Correction cases: output safety, required claims, strict JSON
# ---------------------------------------------------------------------------

def assert_no_output(out):
    assert not out.exists() or not list(out.iterdir())


def assert_refused(doc, out, code, frame_range=(0, FILM_FRAMES)):
    with pytest.raises(RenderError) as caught:
        render_document(doc, out, frame_range)
    assert caught.value.code == code
    assert_no_output(out)


def test_nonempty_output_directory_refused_and_preserved(tmp_path):
    doc = write_document(tmp_path, "basis")
    out = tmp_path / "out"
    out.mkdir()
    mine = out / "frame_mine.ppm"
    mine.write_bytes(b"not a rendered frame")
    note = out / "keep.txt"
    note.write_text("keep me", encoding="utf-8")
    with pytest.raises(RenderError) as caught:
        render_document(doc, out, (0, 1))
    assert caught.value.code == "OUTPUT_EXISTS"
    assert mine.read_bytes() == b"not a rendered frame"
    assert note.read_text(encoding="utf-8") == "keep me"
    assert sorted(p.name for p in out.iterdir()) == ["frame_mine.ppm", "keep.txt"]
    assert main([str(doc), "--range", "0..1", "--out", str(out)]) == 1
    assert mine.read_bytes() == b"not a rendered frame"
    assert sorted(p.name for p in out.iterdir()) == ["frame_mine.ppm", "keep.txt"]


def test_empty_existing_output_directory_renders(tmp_path):
    doc = write_document(tmp_path, "basis")
    out = tmp_path / "out"
    out.mkdir()
    assert main([str(doc), "--range", "0..1", "--out", str(out)]) == 0
    assert_frame(out / "frame_000000.ppm", expected_basis_rgb(0))
    assert_audio(out / "audio.wav", 0, SAMPLES_PER_FRAME)


def _producer_claim(raw, where):
    claim = {"vendor.producer": {"required": True}}
    if where == "film":
        raw["film"]["extensions"] = claim
    elif where == "track":
        raw["film"]["tracks"][1]["extensions"] = claim
    elif where == "use":
        raw["film"]["tracks"][0]["items"][0]["extensions"] = claim
    elif where == "clip":
        raw["definitions"][0]["body"]["items"][0]["extensions"] = claim
    elif where == "definition":
        raw["definitions"][0]["extensions"] = claim


@pytest.mark.parametrize("where", ["film", "track", "use", "clip", "definition"])
def test_required_producer_claim_refused_before_output(tmp_path, where):
    doc = write_document(tmp_path, "basis",
                         mutate=lambda raw: _producer_claim(raw, where))
    assert_refused(doc, tmp_path / "refused-out", "UNSUPPORTED_PRODUCER")


def test_optional_producer_data_renders(tmp_path):
    def mutate(raw):
        raw["film"]["tracks"][0]["items"][0]["extensions"] = {
            "vendor.producer": {"required": False},
            "vendor.extra": {"required": True},
            "vendor.producer-notes": {"required": True},
        }
        raw["definitions"][0]["body"]["items"][0]["extensions"] = {
            "vendor.producer": {"required": "true"},
        }

    doc = write_document(tmp_path, "basis", mutate=mutate)
    out = tmp_path / "out"
    assert main([str(doc), "--range", "0..2", "--out", str(out)]) == 0
    assert_frame(out / "frame_000000.ppm", expected_basis_rgb(0))
    assert_frame(out / "frame_000001.ppm", expected_basis_rgb(1))
    assert_audio(out / "audio.wav", 0, 2 * SAMPLES_PER_FRAME)

    sub = tmp_path / "int-required"
    doc2 = write_document(
        sub, "basis",
        mutate=lambda raw: raw["film"]["tracks"][0]["items"][0]
        .update({"extensions": {"vendor.producer": {"required": 1}}}))
    out2 = sub / "out"
    assert main([str(doc2), "--range", "0..1", "--out", str(out2)]) == 0
    assert_frame(out2 / "frame_000000.ppm", expected_basis_rgb(0))


def test_duplicate_json_keys_refused_before_output(tmp_path):
    doc = write_document(tmp_path, "basis")
    text = doc.read_text(encoding="utf-8")
    needle = '"document_id": "doc/cafe-twice"'
    assert needle in text
    doc.write_text(text.replace(
        needle, needle + ', "document_id": "doc/cafe-twice"', 1),
        encoding="utf-8")
    out = tmp_path / "refused-out"
    assert_refused(doc, out, "INVALID_SCHEMA")
    assert main([str(doc), "--range", "0..144", "--out", str(out)]) == 1
    assert_no_output(out)

    sub = tmp_path / "nested"
    doc2 = write_document(sub, "basis")
    text2 = doc2.read_text(encoding="utf-8")
    assert '"num": "24"' in text2
    doc2.write_text(text2.replace('"num": "24"', '"num": "24", "num": "24"', 1),
                    encoding="utf-8")
    assert_refused(doc2, sub / "refused-out", "INVALID_SCHEMA")


def test_nonfinite_json_numbers_refused_before_output(tmp_path):
    cases = [
        ("nan", "[NaN, false"),
        ("infinity", "[Infinity, false"),
        ("neg-infinity", "[-Infinity, false"),
        ("overflow", "[1e999, false"),
    ]
    for name, replacement in cases:
        sub = tmp_path / name
        doc = write_document(sub, "basis")
        text = doc.read_text(encoding="utf-8")
        assert "[0, false" in text, name
        doc.write_text(text.replace("[0, false", replacement, 1),
                       encoding="utf-8")
        assert_refused(doc, sub / "refused-out", "INVALID_SCHEMA")


# ---------------------------------------------------------------------------
# UF-2 renderable example and UF-3 compose loss notices
# ---------------------------------------------------------------------------

RENDERABLE = ROOT / "examples" / "renderable"


def test_uf2_renderable_cafe_example_digests_render_and_regeneration():
    doc = json.loads((RENDERABLE / "cafe.json").read_text(encoding="utf-8"))
    basis = json.loads((ROOT / "corpus" / "cafe" / "inputs" / "basis.json")
                       .read_text(encoding="utf-8"))
    for definition, basis_definition in zip(doc["definitions"],
                                            basis["definitions"]):
        for member in definition["members"]:
            data = (RENDERABLE / member["locator"]).read_bytes()
            assert member["digest"] == \
                "sha256:" + hashlib.sha256(data).hexdigest()
            if "frames" in member:
                width, height, frames = read_ppm_frames(data)
                assert (width, height) == (WIDTH, HEIGHT)
                assert len(frames) == int(member["frames"]["num"])
            else:
                rate, samples = read_pcm_wav(data)
                assert rate == SAMPLE_RATE
                assert len(samples) == int(member["samples"]["num"]) * 2
            member.pop("locator")
            member.pop("digest")
    for definition in basis["definitions"]:
        for member in definition["members"]:
            member.pop("locator")
            member.pop("digest")
    for source in (doc, basis):
        for track in source["film"]["tracks"]:
            for item in track["items"]:
                for pin in item.get("pins") or []:
                    pin.pop("digest", None)
    assert doc == basis

    # Regeneration runs into a temporary directory and is compared
    # byte for byte with the tracked files; the tracked tree itself
    # is never rewritten by this test.
    import importlib.util
    import tempfile

    def tracked_hashes():
        return {path.relative_to(RENDERABLE):
                hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(RENDERABLE.rglob("*"))
                if path.is_file()
                and "__pycache__" not in path.relative_to(RENDERABLE).parts
                and path.suffix != ".pyc"}

    before = tracked_hashes()
    with tempfile.TemporaryDirectory() as tmp:
        spec = importlib.util.spec_from_file_location(
            "renderable_generate_media", RENDERABLE / "generate_media.py")
        module = importlib.util.module_from_spec(spec)
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = previous
        out_dir = Path(tmp) / "renderable"
        module.build(out_dir=out_dir)
        generated = {path.relative_to(out_dir): path.read_bytes()
                     for path in sorted(out_dir.rglob("*")) if path.is_file()}
    assert set(generated) == {
        Path("cafe.json"), Path("media/cafe-a.ppm"),
        Path("media/cafe-b.ppm"), Path("media/score-s.wav")}
    for rel, data in generated.items():
        assert data == (RENDERABLE / rel).read_bytes(), rel
    assert before == tracked_hashes()


def test_uf2_renderable_cafe_example_renders(tmp_path):
    out = tmp_path / "out"
    summary = render_document(RENDERABLE / "cafe.json", out, (0, 144))
    assert summary["loss_notices"] == []
    assert_frame(out / "frame_000000.ppm", expected_basis_rgb(0))
    assert_frame(out / "frame_000131.ppm", expected_basis_rgb(131))
    assert_audio(out / "audio.wav", 0, TOTAL_SAMPLES)


def _renderable_copy(tmp_path, mutate):
    import shutil
    dest = tmp_path / "cafe"
    shutil.copytree(RENDERABLE, dest)
    doc_path = dest / "cafe.json"
    raw = json.loads(doc_path.read_text(encoding="utf-8"))
    mutate(raw)
    doc_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return dest, doc_path


def test_uf3_renderer_reports_compose_facts_it_does_not_apply(tmp_path):
    def add_use_style(raw):
        raw["film"]["tracks"][0]["items"][0]["extensions"] = {
            "teimlein.compose": {
                "opacity": {"num": "1", "den": "2", "unit": "linear"}}}

    dest, doc = _renderable_copy(tmp_path, add_use_style)
    summary = render_document(doc, dest / "out", (0, 72))
    assert [notice["path"] for notice in summary["loss_notices"]] == [
        "film/tracks[0]/items[0]/extensions/teimlein.compose"]
    notice = summary["loss_notices"][0]
    assert notice["feature"] == "teimlein.compose"
    assert notice["class"] == "export-only"
    assert notice["fields"] == ["opacity"]
    # The extension is not interpreted: pixels are the plain basis ones.
    assert_frame(dest / "out" / "frame_000000.ppm", expected_basis_rgb(0))
    assert_frame(dest / "out" / "frame_000071.ppm", expected_basis_rgb(71))

    # A range that does not contain the styled use reports nothing.
    summary = render_document(doc, dest / "out2", (72, 144))
    assert summary["loss_notices"] == []

    # Film-level facts are reported whatever the range.
    def add_film_facts(raw):
        raw["film"]["extensions"] = {"teimlein.compose": {"effects": []}}

    dest2, doc2 = _renderable_copy(tmp_path / "film", add_film_facts)
    proc = run_cli(doc2, dest2 / "cli-out", "0..2")
    assert proc.returncode == 0, proc.stderr
    assert "loss: film/extensions/teimlein.compose" in proc.stderr
    assert "teimlein.compose ignored by renderer" in proc.stderr
