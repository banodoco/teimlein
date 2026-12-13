"""Motion/world adapter tests (OCD-10d).

Expectations are hand-derived from the documented producer
algorithms in ``examples/motion-world/mink_producer.py`` and
``world_producer.py`` headers (smoothstep trajectory, half-open
cues, street/cafe pixel formulas) and from Sections 5.2, 6.1, 8.4,
9.2 and 11 of the contract. The ``expected_*`` helpers below
reimplement those documented formulas with exact rational
arithmetic; no expectation is produced by calling adapters, the
producers, compose, or resolve. Anchor pixels are additionally
pinned as literals computed by hand from the same formulas.
"""

import copy
import hashlib
import json
import math
import sys
import time
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline import adapters, producers, resolve  # noqa: E402
from open_timeline.adapters import Admission, execute_producer  # noqa: E402
from open_timeline.compose import compose  # noqa: E402
from open_timeline.inspect import outline  # noqa: E402
from open_timeline.render import RenderError, render_document  # noqa: E402
from open_timeline.text import format_document, validate_document  # noqa: E402

EXAMPLES = ROOT / "examples" / "motion-world"
DOC_PATH = EXAMPLES / "motion-world.json"
MINK = EXAMPLES / "mink_producer.py"
WORLD = EXAMPLES / "world_producer.py"
GEO = {"width": 16, "height": 12}
WORLD_PLACEMENT = "C0/picture/approach"
WINDOW_PLACEMENT = "C0/picture/window"
MINK_PLACEMENT = "C0/foreground/performer"

DIGEST_WORLD = ("sha256:d277502e3cfdc2526865859268b436f3e8e8820515a"
                "f129767b2a60b44e9c993")
DIGEST_MINK = ("sha256:8c2231109e3e94dd50515a59ad4719a47985a9c1994"
               "acb4d71e43688b3c3a7dc")
DIGEST_SCORE = ("sha256:5677302d2b533295b854c276b14f789d1dc53b52276e7"
                "a0a504c33c6c6577d5b")


def rat(num, unit="frames"):
    return {"num": str(num), "den": "1", "unit": unit}


def load_doc():
    return json.loads(DOC_PATH.read_text(encoding="utf-8"))


def claim_at(doc, track, item):
    return doc["film"]["tracks"][track]["items"][item]["extensions"][
        producers.PRODUCER_EXTENSION_KEY]


def mink_claim(doc):
    return claim_at(doc, 1, 1)


def admit_mink():
    return Admission.allow("example.mink", MINK)


def admit_world():
    return Admission.allow("example.world", WORLD)


def sha256_hex(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def diff_paths(before, after, path=""):
    if isinstance(before, dict) and isinstance(after, dict):
        out = []
        for key in sorted(set(before) | set(after)):
            sub = f"{path}/{key}" if path else key
            if key not in before or key not in after:
                out.append(sub)
            else:
                out.extend(diff_paths(before[key], after[key], sub))
        return out
    if isinstance(before, list) and isinstance(after, list) \
            and len(before) == len(after):
        out = []
        for i, (a, b) in enumerate(zip(before, after)):
            out.extend(diff_paths(a, b, f"{path}[{i}]"))
        return out
    return [] if before == after else [path]


def pixels_at(frame_pixels, column, row):
    return frame_pixels[row * GEO["width"] + column]


# --- Independent expectations from the documented formulas ---------------
# mink: points (time frames, (x%, y%)); smoothstep ease; cue intervals
# half-open, jump (lift one sprite height, pose 2) beats wave (pose 1).

POINTS = [(0, (-9, 78)), (48, (44, 78)), (120, (85, 60))]
CUES = [(48, 24, "wave"), (120, 12, "jump")]


def expected_mink_frame(moment, cues=CUES, sprites=None, alpha=True):
    width, height = GEO["width"], GEO["height"]
    moment = Fraction(moment)
    pose = 0
    for start, duration, action in cues:
        if Fraction(start) <= moment < Fraction(start + duration):
            pose = max(pose, {"wave": 1, "jump": 2}[action])
    if moment <= POINTS[0][0]:
        x_pct, y_pct = POINTS[0][1]
    elif moment >= POINTS[-1][0]:
        x_pct, y_pct = POINTS[-1][1]
    else:
        for (t0, p0), (t1, p1) in zip(POINTS, POINTS[1:]):
            if t0 <= moment < t1:
                u = (moment - t0) / (t1 - t0)
                eased = 3 * u * u - 2 * u * u * u
                x_pct = p0[0] + (p1[0] - p0[0]) * eased
                y_pct = p0[1] + (p1[1] - p0[1]) * eased
                break
    sprite_w = max(1, width * 25 // 100)
    sprite_h = max(1, height * 25 // 100)
    centre_col = math.floor(Fraction(x_pct) * width / 100 + Fraction(1, 2))
    centre_row = math.floor(Fraction(y_pct) * height / 100 + Fraction(1, 2))
    left = centre_col - sprite_w // 2
    top = centre_row - sprite_h // 2 - (sprite_h if pose == 2 else 0)
    sheet = sprites[pose] if sprites is not None and pose < len(sprites) else None
    frame = []
    for position in range(width * height):
        column, row = position % width, position // width
        if left <= column < left + sprite_w and top <= row < top + sprite_h:
            if sheet is not None:
                pixel = list(sheet[position])
            else:
                checker = 10 if (column + row) % 2 else 0
                pixel = ([190 + checker, 80, 60] if pose == 0 else
                         [60, 190 + checker, 80] if pose == 1 else
                         [60, 80, 190 + checker])
            frame.append(pixel + [255] if alpha else pixel)
        else:
            frame.append([0, 0, 0, 0] if alpha else [0, 0, 0])
    return frame


def expected_world_frame(camera, world_frame):
    width = GEO["width"]
    n = int(world_frame)
    frame = []
    for position in range(GEO["width"] * GEO["height"]):
        column, row = position % width, position // width
        if camera == "street-approach":
            if row <= 5:
                pixel = [80 + 10 * row, 120 + 5 * row, 180]
            else:
                pixel = [220, 200, 60] if column in (7, 8) \
                    and (row + n // 24) % 2 == 0 else [90, 90, 90]
                if row >= 8 and column == (n // 24) % width:
                    pixel = [200, 60, 60]
        elif camera == "cafe-window":
            if 2 <= column <= 13 and 2 <= row <= 9:
                pixel = [240, 240, 230] \
                    if (column - row + n // 24) % 8 == 0 \
                    else [200 - 5 * column, 150 - 5 * row, 90]
                if column == 7 or row == 5:
                    pixel = [60, 50, 40]
            else:
                pixel = [120, 90, 70]
        else:  # pragma: no cover - test helper guard
            raise AssertionError(camera)
        frame.append(pixel)
    return frame


# ---------------------------------------------------------------------------
# Registered inputs, pinned identities, capability requirements
# ---------------------------------------------------------------------------

def test_declarations_register_inputs_and_capabilities():
    doc = load_doc()
    mink = producers.parse_declaration(mink_claim(doc))
    assert mink.producer_id == "example.mink"
    assert mink.inputs == ("sprites",)
    assert mink.alpha is True and mink.audio is False
    assert mink.sequence_only is False
    assert producers.capability_requirements(mink) == (
        "alpha", "input:sprites", "output:frame@1", "port:performer@1",
        "producer:example.mink", "proxy:never", "schema:0",
        "time-access:direct")
    for item in (0, 1):
        world = producers.parse_declaration(claim_at(doc, 0, item))
        assert world.producer_id == "example.world"
        assert world.inputs == ()
        assert world.alpha is False and world.audio is False
        assert world.sequence_only is True
        assert producers.capability_requirements(world) == (
            "output:sequence@1", "port:view@1", "producer:example.world",
            "proxy:never", "schema:0", "sequence-only",
            "time-access:sequence")
    # The trajectory and cues are registered declaration defaults.
    defaults = mink_claim(doc)["defaults"]
    assert defaults["trajectory"]["space"] == "canvas-normalized"
    assert defaults["trajectory"]["interpolation"] == "ease-in-out"
    assert [p["time"] for p in defaults["trajectory"]["points"]] == [
        rat(0), rat(48), rat(120)]
    assert defaults["cues"] == [
        {"time": rat(48), "duration": rat(24), "action": "wave"},
        {"time": rat(120), "duration": rat(12), "action": "jump"}]
    assert defaults["size_percent"] == 25
    assert claim_at(doc, 0, 0)["defaults"] == {"camera": "street-approach"}
    assert claim_at(doc, 0, 1)["defaults"] == {"camera": "cafe-window"}


def test_resolve_pins_each_placement_identity():
    doc = load_doc()
    expected = {
        WORLD_PLACEMENT: ("village", "world-plate", DIGEST_WORLD,
                         rat(0), rat(192), "frames"),
        WINDOW_PLACEMENT: ("village", "world-plate", DIGEST_WORLD,
                           rat(96), rat(192), "frames"),
        MINK_PLACEMENT: ("mink", "performer", DIGEST_MINK,
                         rat(0), rat(288), "frames"),
        "C0/music/score": ("score", "music", DIGEST_SCORE,
                           rat(0, "samples"), rat(768000, "samples"),
                           "samples"),
    }
    for placement, (definition, member, digest, start, duration,
                    unit) in expected.items():
        result = resolve.resolve_placement(doc, placement)
        assert result["placement"] == placement
        assert result["definition"] == definition
        assert result["revision"] == 1
        assert result["member"] == member
        assert result["digest"] == digest
        assert result["selection_source"] == "family-default"
        assert result["status"] == "resolved"
        assert result["source_range"] == {
            "start": start, "duration": duration, "unit": unit}


def test_compose_layer_order_and_local_times():
    plan = compose(load_doc(), frames=[240])
    # Later picture track (foreground) draws above the picture track.
    assert plan["layer_order"] == [
        {"stack": 0, "track_id": "picture"},
        {"stack": 1, "track_id": "foreground"}]
    by_placement = {p["placement"]: p for p in plan["placements"]}
    assert by_placement[WORLD_PLACEMENT]["first_frame"] == 0
    assert by_placement[WORLD_PLACEMENT]["last_frame"] == 191
    assert by_placement[WORLD_PLACEMENT]["local_at_first"] == "0"
    # Window occurrence: film 192 starts at world/body time 96 (4s).
    assert by_placement[WINDOW_PLACEMENT]["first_frame"] == 192
    assert by_placement[WINDOW_PLACEMENT]["last_frame"] == 383
    assert by_placement[WINDOW_PLACEMENT]["local_at_first"] == "96"
    assert by_placement[WINDOW_PLACEMENT]["local_at_last"] == "287"
    assert by_placement[MINK_PLACEMENT]["first_frame"] == 48
    assert by_placement[MINK_PLACEMENT]["last_frame"] == 335
    assert by_placement[MINK_PLACEMENT]["local_at_first"] == "0"
    layers = plan["frames"]["240"]["layers"]
    assert [(layer["placement"], layer["local"]) for layer in layers] == [
        (WINDOW_PLACEMENT, "144"), (MINK_PLACEMENT, "192")]


# ---------------------------------------------------------------------------
# Capability exclusions: validation, publication, rendering, invocation
# ---------------------------------------------------------------------------

def test_capability_exclusions_at_validate_publish_render():
    doc = load_doc()
    result = validate_document(doc)
    assert result.diagnostics == ()
    assert [(d["code"], d["path"]) for d in result.capability_diagnostics] == [
        ("UNSUPPORTED_PRODUCER",
         "film/tracks[0]/items[0]/extensions/vendor.producer"),
        ("UNSUPPORTED_PRODUCER",
         "film/tracks[0]/items[1]/extensions/vendor.producer"),
        ("UNSUPPORTED_PRODUCER",
         "film/tracks[1]/items[1]/extensions/vendor.producer")]
    assert [d["code"] for d in resolve.capability_diagnostics(doc)] == [
        "UNSUPPORTED_PRODUCER"] * 3
    with pytest.raises(resolve.ResolutionError) as caught:
        resolve.publish(doc)
    assert sorted(d["code"] for d in caught.value.diagnostics) == [
        "UNSUPPORTED_PRODUCER"] * 3
    # Claim-level seek exclusion: world direct is a seek fault, the
    # seekable mink stays a plain unsupported-producer claim.
    world_diag = producers.claim_diagnostics(
        claim_at(doc, 0, 1), "extensions/vendor.producer", access="direct")
    assert [d["code"] for d in world_diag] == ["UNSUPPORTED_SEEK"]
    mink_diag = producers.claim_diagnostics(
        mink_claim(doc), "extensions/vendor.producer", access="direct")
    assert [d["code"] for d in mink_diag] == ["UNSUPPORTED_PRODUCER"]


def test_render_refuses_required_claims_and_writes_nothing(tmp_path):
    out = tmp_path / "render-out"
    with pytest.raises(RenderError) as caught:
        render_document(DOC_PATH, out)
    assert caught.value.code == "UNSUPPORTED_PRODUCER"
    assert not out.exists()


# ---------------------------------------------------------------------------
# Reference frames: generated output vs pre-rendered equivalents
# ---------------------------------------------------------------------------

def test_mink_generated_matches_prerendered_at_same_local_times(tmp_path):
    fixture = json.loads((EXAMPLES / "prerendered-mink.json").read_text(
        encoding="utf-8"))
    assert fixture["labels"] == [
        {"local_frame": 0, "pose": 0}, {"local_frame": 48, "pose": 1},
        {"local_frame": 120, "pose": 2}, {"local_frame": 132, "pose": 0}]
    result = execute_producer(
        load_doc(), MINK_PLACEMENT, admit_mink(), tmp_path / "mink",
        local_times=[0, 48, 120, 132], geometry=GEO, access="direct")
    generated = [frame["pixels"] for frame in result["frames"]]
    assert generated == fixture["frames"]
    comparison = adapters.compare_frames_at_times(
        result["frames"], fixture["frames"], [0, 48, 120, 132])
    assert comparison == {
        "equal": True,
        "times": [rat(0), rat(48), rat(120), rat(132)],
        "mismatches": []}
    # Hand-derived anchors (16x12, sprite 4x3):
    # t=0 centre (-1.44, 9.36) -> col -1, row 9; only col 0 rows 8..10.
    assert pixels_at(generated[0], 0, 8) == [190, 80, 60, 255]
    assert pixels_at(generated[0], 0, 9) == [200, 80, 60, 255]
    assert pixels_at(generated[0], 1, 9) == [0, 0, 0, 0]
    assert pixels_at(generated[0], 0, 7) == [0, 0, 0, 0]
    # t=48 wave: centre (7.04, 9.36) -> box cols 5..8 rows 8..10.
    assert pixels_at(generated[1], 5, 8) == [60, 200, 80, 255]
    assert pixels_at(generated[1], 8, 10) == [60, 190, 80, 255]
    assert pixels_at(generated[1], 4, 8) == [0, 0, 0, 0]
    # t=120 jump: centre (13.6, 7.2) -> box cols 12..15, lifted rows 3..5.
    assert pixels_at(generated[2], 12, 3) == [60, 80, 200, 255]
    assert pixels_at(generated[2], 15, 5) == [60, 80, 190, 255]
    assert pixels_at(generated[2], 12, 6) == [0, 0, 0, 0]
    # t=132: jump interval [120,132) has ended; idle pose, rows 6..8.
    assert pixels_at(generated[3], 12, 6) == [190, 80, 60, 255]
    assert pixels_at(generated[3], 12, 3) == [0, 0, 0, 0]
    # Full frames also equal the independent formula at every label.
    for index, moment in enumerate([0, 48, 120, 132]):
        assert generated[index] == expected_mink_frame(moment)


def test_mink_ease_in_out_midsegment_and_opaque(tmp_path):
    doc = load_doc()
    # t=12: u=1/4, smoothstep 5/32; x = -9 + 53*5/32 = -23/32 percent,
    # centre col floor(-23/200 + 1/2) = 0, box cols -2..1 (linear
    # interpolation would centre col 1 and include col 2).
    eased = execute_producer(doc, MINK_PLACEMENT, admit_mink(),
                             tmp_path / "ease", local_times=[12],
                             geometry=GEO, access="direct")
    frame = eased["frames"][0]["pixels"]
    assert frame == expected_mink_frame(12)
    assert pixels_at(frame, 1, 9) == [190, 80, 60, 255]
    assert pixels_at(frame, 2, 9) == [0, 0, 0, 0]
    assert pixels_at(frame, 0, 9) == [200, 80, 60, 255]
    assert pixels_at(frame, 1, 8) == [200, 80, 60, 255]
    opaque = execute_producer(doc, MINK_PLACEMENT, admit_mink(),
                              tmp_path / "opaque", local_times=[48],
                              geometry=GEO, alpha=False, access="direct")
    assert opaque["frames"][0]["pixels"] == expected_mink_frame(
        48, alpha=False)
    assert pixels_at(opaque["frames"][0]["pixels"], 5, 8) == [60, 200, 80]


def test_world_generated_matches_prerendered_at_same_world_times(tmp_path):
    fixture = json.loads((EXAMPLES / "prerendered-world.json").read_text(
        encoding="utf-8"))
    assert fixture["labels"] == [
        {"camera": "street-approach", "world_frame": 0},
        {"camera": "street-approach", "world_frame": 96},
        {"camera": "cafe-window", "world_frame": 96}]
    doc = load_doc()
    approach = execute_producer(
        doc, WORLD_PLACEMENT, admit_world(), tmp_path / "approach",
        local_times=[0, 96], geometry=GEO)
    assert [f["pixels"] for f in approach["frames"]] == fixture["frames"][:2]
    # Window occurrence local/body time 96 is world time 4s.
    window = execute_producer(
        doc, WINDOW_PLACEMENT, admit_world(), tmp_path / "window",
        local_times=[96], geometry=GEO)
    assert window["frames"][0]["pixels"] == fixture["frames"][2]
    assert window["frames"][0]["pixels"] == expected_world_frame(
        "cafe-window", 96)
    street = approach["frames"][1]["pixels"]
    # Hand-derived street anchors at world 96 (n//24 = 4, tram col 4):
    assert pixels_at(street, 0, 0) == [80, 120, 180]
    assert pixels_at(street, 7, 5) == [130, 145, 180]
    assert pixels_at(street, 7, 6) == [220, 200, 60]
    assert pixels_at(street, 4, 8) == [200, 60, 60]
    assert pixels_at(street, 5, 8) == [90, 90, 90]
    assert pixels_at(approach["frames"][0]["pixels"], 0, 8) == [200, 60, 60]
    cafe = window["frames"][0]["pixels"]
    # Hand-derived cafe anchors at world 96:
    assert pixels_at(cafe, 0, 0) == [120, 90, 70]
    assert pixels_at(cafe, 5, 8) == [175, 110, 90]
    assert pixels_at(cafe, 6, 2) == [240, 240, 230]
    assert pixels_at(cafe, 7, 5) == [60, 50, 40]
    assert pixels_at(cafe, 7, 8) == [60, 50, 40]


def test_mink_sprites_slot_is_consumed_and_registered(tmp_path):
    one_frame = [[column * 8, row * 8, 99] for row in range(12)
                 for column in range(16)]
    sprites = [list(one_frame) for _pose in range(3)]
    slot = {"family": "picture", "width": 16, "height": 12,
            "frames": sprites}
    result = execute_producer(
        load_doc(), MINK_PLACEMENT, admit_mink(), tmp_path / "sheet",
        slot_inputs={"sprites": slot}, local_times=[48], geometry=GEO,
        access="direct")
    frame = result["frames"][0]["pixels"]
    assert frame == expected_mink_frame(48, sprites=sprites)
    assert pixels_at(frame, 5, 8) == [40, 64, 99, 255]
    assert pixels_at(frame, 8, 10) == [64, 80, 99, 255]
    assert pixels_at(frame, 0, 0) == [0, 0, 0, 0]
    out = tmp_path / "unknown-slot"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(load_doc(), MINK_PLACEMENT, admit_mink(), out,
                         slot_inputs={"bogus": slot}, local_times=[48],
                         geometry=GEO, access="direct")
    assert caught.value.code == "INVALID_RANGE"
    assert caught.value.diagnostic["path"] == "request/slot_inputs"
    assert not out.exists()


def test_mink_overlay_composites_over_world_at_film_240(tmp_path):
    doc = load_doc()
    # Compose (already pinned above) gives world local 144 (cafe
    # window) under mink local 192 at film 240.
    world = execute_producer(doc, WINDOW_PLACEMENT, admit_world(),
                             tmp_path / "world240", local_times=[144],
                             geometry=GEO)
    mink = execute_producer(doc, MINK_PLACEMENT, admit_mink(),
                            tmp_path / "mink240", local_times=[192],
                            geometry=GEO, access="direct")
    world_frame = world["frames"][0]["pixels"]
    mink_frame = mink["frames"][0]["pixels"]
    assert world_frame == expected_world_frame("cafe-window", 144)
    assert mink_frame == expected_mink_frame(192)
    # Mink at 192: trajectory holds (85%, 60%), idle; box cols
    # 12..15 rows 6..8. It is the later (foreground) track, so it
    # composites over the world plate.
    composited = adapters.composite_over(mink_frame, world_frame)
    assert pixels_at(composited, 12, 6) == [190, 80, 60]
    assert pixels_at(composited, 14, 7) == [200, 80, 60]
    # Outside the sprite the world shows through exactly.
    assert pixels_at(composited, 0, 0) == [120, 90, 70]
    assert pixels_at(composited, 0, 0) == pixels_at(world_frame, 0, 0)
    assert pixels_at(composited, 12, 3) == pixels_at(world_frame, 12, 3)


# ---------------------------------------------------------------------------
# Seek agreement: mink direct, world sequence-only
# ---------------------------------------------------------------------------

def test_seek_mink_direct_and_world_sequence_requirement(tmp_path):
    doc = load_doc()
    # Mink: a single direct seek and an unordered direct request both
    # give the agreed frames (pure function of local time).
    seek = execute_producer(doc, MINK_PLACEMENT, admit_mink(),
                            tmp_path / "seek", local_times=[132],
                            geometry=GEO, access="direct")
    assert seek["frames"][0]["pixels"] == expected_mink_frame(132)
    unordered = execute_producer(doc, MINK_PLACEMENT, admit_mink(),
                                 tmp_path / "unordered",
                                 local_times=[120, 0], geometry=GEO,
                                 access="direct")
    assert [f["pixels"] for f in unordered["frames"]] == [
        expected_mink_frame(120), expected_mink_frame(0)]
    assert unordered["sequence_only"] is False
    # World: direct access declares UNSUPPORTED_SEEK, exactly the
    # shared claim diagnostic, and writes nothing.
    direct_out = tmp_path / "direct"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, WORLD_PLACEMENT, admit_world(), direct_out,
                         local_times=[96], geometry=GEO, access="direct")
    expected_diag = producers.claim_diagnostics(
        claim_at(doc, 0, 0), f"extensions/{producers.PRODUCER_EXTENSION_KEY}",
        access="direct")[0]
    assert caught.value.diagnostic == expected_diag
    assert caught.value.code == "UNSUPPORTED_SEEK"
    assert not direct_out.exists()
    backwards_out = tmp_path / "backwards"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, WORLD_PLACEMENT, admit_world(), backwards_out,
                         local_times=[96, 0], geometry=GEO)
    assert caught.value.code == "UNSUPPORTED_SEEK"
    assert not backwards_out.exists()
    # In-order sequence access is the agreed world access.
    sequence = execute_producer(doc, WORLD_PLACEMENT, admit_world(),
                                tmp_path / "sequence",
                                local_times=[0, 96], geometry=GEO)
    assert sequence["sequence_only"] is True
    assert [f["pixels"] for f in sequence["frames"]] == [
        expected_world_frame("street-approach", 0),
        expected_world_frame("street-approach", 96)]


def test_capability_request_exclusions(tmp_path):
    doc = load_doc()
    # World declares no alpha; mink declares no audio.
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, WORLD_PLACEMENT, admit_world(),
                         tmp_path / "alpha", local_times=[0],
                         geometry=GEO, alpha=True)
    assert caught.value.code == "UNSUPPORTED_PRODUCER"
    assert not (tmp_path / "alpha").exists()
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, MINK_PLACEMENT, admit_mink(),
                         tmp_path / "audio", local_times=[0],
                         geometry=GEO, audio=True, access="direct")
    assert caught.value.code == "UNSUPPORTED_PRODUCER"
    assert not (tmp_path / "audio").exists()
    # Unknown camera / cue action fail visibly in the producer,
    # never a fabricated view or pose.
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, WORLD_PLACEMENT, admit_world(),
                         tmp_path / "orbit", local_times=[0],
                         geometry=GEO, controls={"camera": "orbit"})
    assert caught.value.code == "INVALID_MEDIA"
    assert not (tmp_path / "orbit").exists()
    bad_cues = [{"time": rat(0), "duration": rat(12), "action": "spin"}]
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, MINK_PLACEMENT, admit_mink(),
                         tmp_path / "spin", local_times=[0], geometry=GEO,
                         controls={"cues": bad_cues}, access="direct")
    assert caught.value.code == "INVALID_MEDIA"
    assert not (tmp_path / "spin").exists()


# ---------------------------------------------------------------------------
# Changing a camera or a cue affects just the intended placement
# ---------------------------------------------------------------------------

def test_changing_camera_affects_only_window_placement(tmp_path):
    doc = load_doc()
    changed = copy.deepcopy(doc)
    claim_at(changed, 0, 1)["defaults"]["camera"] = "street-approach"
    assert diff_paths(doc, changed) == [
        "film/tracks[0]/items[1]/extensions/vendor.producer"
        "/defaults/camera"]
    window = execute_producer(changed, WINDOW_PLACEMENT, admit_world(),
                              tmp_path / "window", local_times=[96],
                              geometry=GEO)
    street96 = expected_world_frame("street-approach", 96)
    assert window["frames"][0]["pixels"] == street96
    cafe96 = expected_world_frame("cafe-window", 96)
    assert window["frames"][0]["pixels"] != cafe96
    # The approach placement (same camera now, same world time) and
    # the mink placement are untouched by the window edit.
    approach = execute_producer(doc, WORLD_PLACEMENT, admit_world(),
                                tmp_path / "approach", local_times=[96],
                                geometry=GEO)
    assert approach["frames"][0]["pixels"] == window["frames"][0]["pixels"]
    mink = execute_producer(changed, MINK_PLACEMENT, admit_mink(),
                            tmp_path / "mink", local_times=[48],
                            geometry=GEO, access="direct")
    assert mink["frames"][0]["pixels"] == expected_mink_frame(48)


def test_changing_cue_affects_only_mink_placement(tmp_path):
    doc = load_doc()
    changed = copy.deepcopy(doc)
    mink_claim(changed)["defaults"]["cues"][1]["time"] = rat(240)
    assert diff_paths(doc, changed) == [
        "film/tracks[1]/items[1]/extensions/vendor.producer"
        "/defaults/cues[1]/time/num"]
    moved_cues = [(48, 24, "wave"), (240, 12, "jump")]
    mink = execute_producer(changed, MINK_PLACEMENT, admit_mink(),
                            tmp_path / "mink", local_times=[120],
                            geometry=GEO, access="direct")
    frame = mink["frames"][0]["pixels"]
    assert frame == expected_mink_frame(120, cues=moved_cues)
    baseline = expected_mink_frame(120)
    differing = [(index % 16, index // 16) for index, (a, b) in
                 enumerate(zip(frame, baseline)) if a != b]
    assert differing
    # Differences stay inside the jumped/idle boxes at t=120:
    # cols 12..15, rows 3..8.
    assert all(12 <= column <= 15 and 3 <= row <= 8
               for column, row in differing)
    assert pixels_at(frame, 12, 6) == [190, 80, 60, 255]
    assert pixels_at(frame, 12, 3) == [0, 0, 0, 0]
    # The world placements are untouched by the cue edit.
    window = execute_producer(changed, WINDOW_PLACEMENT, admit_world(),
                              tmp_path / "window", local_times=[96],
                              geometry=GEO)
    assert window["frames"][0]["pixels"] == expected_world_frame(
        "cafe-window", 96)


# ---------------------------------------------------------------------------
# Nothing executes on parse/validate/inspect/compose/resolve/render;
# without admission the exact EXECUTION_DENIED refusal stands
# ---------------------------------------------------------------------------

def _sentinel_stub(path, sentinel):
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        f"Path({str(sentinel)!r}).write_text('ran', encoding='utf-8')\n"
        "req = json.load(sys.stdin)\n"
        "w, h = req['geometry']['width'], req['geometry']['height']\n"
        "ch = 4 if req['alpha'] else 3\n"
        "pixel = [7, 8, 9, 255][:ch]\n"
        "frames = [{'time': t, 'width': w, 'height': h, 'channels': ch,\n"
        "           'pixels': [list(pixel) for _ in range(w * h)]}\n"
        "          for t in req['times']]\n"
        "print(json.dumps({'schema_version': 0, 'producer': req['producer'],\n"
        "                  'frames': frames, 'audio': None}))\n")
    path.write_text(code, encoding="utf-8")
    return path


def _stub_doc():
    doc = load_doc()
    mink_claim(doc)["producer"] = "example.stub"
    return doc


def test_parse_validate_inspect_compose_resolve_render_never_execute(
        tmp_path, monkeypatch):
    sentinel = tmp_path / "invoked.txt"
    _sentinel_stub(tmp_path / "stub.py", sentinel)
    calls = []

    def boom(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("adapters must not be called here")

    monkeypatch.setattr(adapters, "execute_producer", boom)
    doc = _stub_doc()
    doc_path = tmp_path / "doc.json"
    doc_path.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding="utf-8")
    parsed = producers.load_document(doc_path)
    result = validate_document(parsed)
    assert result.diagnostics == ()
    assert [d["code"] for d in result.capability_diagnostics] == [
        "UNSUPPORTED_PRODUCER"] * 3
    assert '"vendor.producer"' in format_document(parsed)
    assert outline(doc_path)["counts"]["placements"] == 4
    plan = compose(parsed, frames=[240])
    assert [layer["placement"] for layer in plan["frames"]["240"]["layers"]] == [
        WINDOW_PLACEMENT, MINK_PLACEMENT]
    assert resolve.resolve_placement(parsed, MINK_PLACEMENT)["status"] == \
        "resolved"
    out = tmp_path / "render-out"
    with pytest.raises(RenderError) as caught:
        render_document(doc_path, out)
    assert caught.value.code == "UNSUPPORTED_PRODUCER"
    assert not out.exists()
    assert calls == []
    assert not sentinel.exists()


def test_without_admission_refuses_exactly_and_launches_nothing(tmp_path):
    sentinel = tmp_path / "invoked.txt"
    stub = _sentinel_stub(tmp_path / "stub.py", sentinel)
    doc = _stub_doc()
    with pytest.raises(producers.ProducerExecutionDenied) as invoke_caught:
        producers.invoke_producer(mink_claim(doc))
    expected_diag = invoke_caught.value.diagnostic
    refusals = [None, Admission(),
                Admission.allow("example.mink", MINK),
                Admission.allow("example.other", stub)]
    for index, admission in enumerate(refusals):
        out = tmp_path / f"out{index}"
        with pytest.raises(adapters.AdapterError) as caught:
            execute_producer(doc, MINK_PLACEMENT, admission, out,
                             local_times=[0], geometry=GEO, alpha=False,
                             audio=False, access="direct")
        assert caught.value.code == "EXECUTION_DENIED"
        assert caught.value.diagnostic == expected_diag
        assert not out.exists()
    with pytest.raises(producers.ProducerExecutionDenied):
        producers.invoke_producer(
            mink_claim(doc),
            admission=Admission.allow("example.stub", stub))
    assert not sentinel.exists()
    # The same stub under explicit admission demonstrably runs.
    result = execute_producer(doc, MINK_PLACEMENT,
                              Admission.allow("example.stub", stub),
                              tmp_path / "admitted", local_times=[0],
                              geometry=GEO, access="direct")
    assert sentinel.read_text(encoding="utf-8") == "ran"
    assert result["frames"][0]["pixels"][0] == [7, 8, 9, 255]


# ---------------------------------------------------------------------------
# OCD-10c freeze conditions in adapters.py
# ---------------------------------------------------------------------------

def test_timeout_kills_whole_process_group_grandchild(tmp_path):
    started = tmp_path / "grandchild-started.txt"
    survived = tmp_path / "grandchild-survived.txt"
    grandchild = (
        "import time\n"
        "from pathlib import Path\n"
        f"Path({str(started)!r}).write_text('started', encoding='utf-8')\n"
        "time.sleep(2)\n"
        f"Path({str(survived)!r}).write_text('survived', encoding='utf-8')\n")
    parent = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
        "time.sleep(30)\n")
    stub = tmp_path / "parent.py"
    stub.write_text(parent, encoding="utf-8")
    out = tmp_path / "out"
    began = time.monotonic()
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(_stub_doc(), MINK_PLACEMENT,
                         Admission.allow("example.stub", stub), out,
                         local_times=[0], geometry=GEO, alpha=False,
                         audio=False, access="direct", timeout=1)
    assert caught.value.code == "INVALID_RANGE"
    assert caught.value.diagnostic["path"] == "request/timeout"
    assert not out.exists()
    # The grandchild demonstrably started before the kill...
    deadline = began + 3
    while time.monotonic() < deadline and not started.exists():
        time.sleep(0.05)
    assert started.read_text(encoding="utf-8") == "started"
    # ...but its 2s sleep ends without writing: the group kill got it.
    deadline = began + 5
    while time.monotonic() < deadline and not survived.exists():
        time.sleep(0.1)
    assert not survived.exists()


def test_stdout_and_stderr_streamed_against_byte_limit(
        tmp_path, monkeypatch):
    monkeypatch.setattr(adapters, "_MAX_OUTPUT_BYTES", 1024)
    for name, stream in (("stdout", "stdout"), ("stderr", "stderr")):
        stub = tmp_path / f"flood-{name}.py"
        stub.write_text(
            "import sys, time\n"
            f"getattr(sys, '{stream}').write('x' * 200000)\n"
            f"getattr(sys, '{stream}').flush()\n"
            "time.sleep(30)\n", encoding="utf-8")
        out = tmp_path / f"out-{name}"
        began = time.monotonic()
        with pytest.raises(adapters.AdapterError) as caught:
            execute_producer(_stub_doc(), MINK_PLACEMENT,
                             Admission.allow("example.stub", stub), out,
                             local_times=[0], geometry=GEO, alpha=False,
                             audio=False, access="direct", timeout=20)
        # The bound trips while the producer still sleeps; a buffered
        # read would have waited for the 20s timeout instead.
        assert time.monotonic() - began < 10
        assert caught.value.code == "INVALID_SCHEMA"
        assert caught.value.diagnostic["path"] == "producer-output"
        assert caught.value.diagnostic["actual"] == \
            f"oversized {stream} response"
        assert not out.exists()


def test_admission_requires_absolute_or_root_and_refuses_escapes(tmp_path):
    sentinel = tmp_path / "invoked.txt"
    root = tmp_path / "producers"
    root.mkdir()
    real = _sentinel_stub(root / "producer.py", sentinel)
    outside = _sentinel_stub(tmp_path / "outside.py", sentinel)
    doc = _stub_doc()

    def run(admission, name):
        return execute_producer(doc, MINK_PLACEMENT, admission,
                                tmp_path / name, local_times=[0],
                                geometry=GEO, alpha=False, audio=False,
                                access="direct")

    def assert_refused(admission, name):
        if sentinel.exists():
            sentinel.unlink()
        with pytest.raises(adapters.AdapterError) as caught:
            run(admission, name)
        assert caught.value.code == "EXECUTION_DENIED"
        assert caught.value.diagnostic["path"] == "admission"
        assert caught.value.diagnostic["remedy"] == \
            "admit explicitly or do not invoke"
        assert str(tmp_path) not in json.dumps(caught.value.diagnostic)
        assert not sentinel.exists()
        assert not (tmp_path / name).exists()
        return caught.value.diagnostic

    # Bare relative path with no root: refused before any launch.
    diag = assert_refused(Admission.allow("example.stub", "producer.py"),
                          "relative")
    assert diag["actual"] == "producer.py"
    # The same relative path under an explicit root runs.
    result = run(Admission.allow("example.stub", "producer.py", root=root),
                 "rooted")
    assert sentinel.read_text(encoding="utf-8") == "ran"
    assert result["frames"][0]["pixels"][0] == [7, 8, 9]
    # An absolute path outside the explicit root is refused.
    assert_refused(Admission.allow("example.stub", outside, root=root),
                   "absolute-outside")
    # A symlink inside the root escaping to outside is refused.
    (root / "escape.py").symlink_to(outside)
    assert_refused(Admission.allow("example.stub", "escape.py", root=root),
                   "symlink-escape")
    # A symlink staying inside the root is admitted.
    (root / "alias.py").symlink_to(real)
    if sentinel.exists():
        sentinel.unlink()
    result = run(Admission.allow("example.stub", "alias.py", root=root),
                 "symlink-inside")
    assert sentinel.read_text(encoding="utf-8") == "ran"
    assert result["frames"][0]["pixels"][0] == [7, 8, 9]


def test_admission_pinned_sha256_verified_before_execution(tmp_path):
    sentinel = tmp_path / "invoked.txt"
    stub = _sentinel_stub(tmp_path / "stub.py", sentinel)
    pin = sha256_hex(stub)
    assert pin != "0" * 64
    doc = _stub_doc()
    forms = [
        Admission.allow("example.stub", stub, sha256=pin),
        Admission.allow("example.stub", stub, sha256="sha256:" + pin),
        Admission({"example.stub": {"path": stub, "digest": pin}}),
    ]
    assert forms[1].sha256_for("example.stub") == pin
    for index, admission in enumerate(forms):
        if sentinel.exists():
            sentinel.unlink()
        result = execute_producer(doc, MINK_PLACEMENT, admission,
                                  tmp_path / f"pinned{index}",
                                  local_times=[0], geometry=GEO,
                                  alpha=False, audio=False,
                                  access="direct")
        assert sentinel.read_text(encoding="utf-8") == "ran"
        assert result["frames"][0]["pixels"][0] == [7, 8, 9]
    # A wrong pin is refused before execution: nothing launches.
    if sentinel.exists():
        sentinel.unlink()
    out = tmp_path / "wrong-pin"
    with pytest.raises(adapters.AdapterError) as caught:
        execute_producer(doc, MINK_PLACEMENT,
                         Admission.allow("example.stub", stub,
                                         sha256="0" * 64),
                         out, local_times=[0], geometry=GEO, alpha=False,
                         audio=False, access="direct")
    diag = caught.value.diagnostic
    assert diag["code"] == "EXECUTION_DENIED"
    assert diag["path"] == "admission"
    assert diag["expected"] == "sha256:" + "0" * 64
    assert diag["actual"] == "sha256:" + pin
    assert not sentinel.exists()
    assert not out.exists()
    # A malformed pin is an admission shape failure at construction.
    with pytest.raises(adapters.AdapterError) as caught:
        Admission.allow("example.stub", stub, sha256="not-hex")
    assert caught.value.code == "INVALID_RANGE"
    # The pinned real example producer runs and matches expectations.
    result = execute_producer(
        load_doc(), MINK_PLACEMENT,
        Admission.allow("example.mink", MINK, sha256=sha256_hex(MINK)),
        tmp_path / "pinned-mink", local_times=[48], geometry=GEO,
        access="direct")
    assert result["frames"][0]["pixels"] == expected_mink_frame(48)
