"""Resolution tests for ``open_timeline.resolve`` (contract Sections 2, 6-9,
11): pinned versus default-following references, impact of moving a
default, publication snapshots, alternatives and compatibility, status
kept apart from take and revision, and the strict diagnostics.

Expectations come from the written contract (Section 8.5 traces) and
documents built from copies of ``corpus/cafe/inputs/basis.json``. Pixel
values are the Section 6.1 synthetic plate rule (label ``n`` is RGB
``(n + 1, 0, 0)``, black elsewhere) read off the resolved source ranges;
no media is decoded and no producer runs. The corpus expected answers
are used only as a cross-check of one scenario, never by the resolver.
"""

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from open_timeline import edit
from open_timeline import resolve as R

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BASIS = ROOT / "corpus/cafe/inputs/basis.json"
TRIMMED = ROOT / "corpus/cafe/inputs/trimmed.json"
PIN_OPS = ROOT / "corpus/cafe/ops/pin.json"
PINNED_EXPECTED = ROOT / "corpus/cafe/expected/pin.json"
_CAFE_A = "7e3a7400e6b4ad374e557d1e808dd69a8d3a25f48bf413f9fee353bd42c46b8f"
DIGEST_A = "sha256:" + _CAFE_A
DIGEST_B = ("sha256:6e3f79c2d7d25e288528ab6e60c4b823ff33f8be7"
            "7169e774db00cd17c7be329")
U1, U2, SCORE = "C0/picture/u1", "C0/picture/u2", "C0/music/score"
PICTURE = ROOT / "corpus/cafe"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def basis():
    return read(BASIS)


def by_path(results):
    return {r["placement"]: r for r in results}


def use(doc, path):
    _, track, item = path.split("/")
    return next(i for t in doc["film"]["tracks"] if t["id"] == track
                for i in t["items"] if i["item_id"] == item)


def pin(doc, path, **fields):
    use(doc, path)["pins"] = [{"family": "picture", "definition": "cafe",
                               "revision": 7, "member": "A", **fields}]


def set_default(doc, revision, member, definition="cafe", family="picture"):
    record = next(d for d in doc["defaults"]
                  if d["definition"] == definition and d["family"] == family)
    record.update(revision=revision, member=member)


THEME = "C0/music2/theme"
DIGEST_T = "sha256:" + "7b" * 32


def with_second_score(doc):
    """Add score revision 2 (member ``T``) and an audio track using score."""
    six_seconds = {"num": "288000", "den": "1", "unit": "samples"}
    doc["definitions"].append({
        "id": "score", "revision": 2,
        "members": [{"id": "T", "locator": "media/score-t.wav",
                     "digest": DIGEST_T, "samples": dict(six_seconds),
                     "sample_rate": 48000}],
        "body": {"items": [{"item_id": "c1", "kind": "clip", "member": "T",
                            "in": {"num": "0", "den": "1",
                                   "unit": "samples"},
                            "duration": dict(six_seconds),
                            "speed": {"num": "1", "den": "1",
                                      "unit": "multiplier"}}]}})
    doc["film"]["tracks"].append({
        "id": "music2", "family": "audio",
        "items": [{"item_id": "theme", "kind": "use", "definition": "score",
                   "in": {"num": "0", "den": "1", "unit": "samples"},
                   "duration": dict(six_seconds),
                   "speed": {"num": "1", "den": "1",
                             "unit": "multiplier"}}]})
    return doc


def apply_ops(doc, operations):
    """Apply a Section 12 batch of ``set_pin``/``set_default`` operations."""
    request = read(PIN_OPS)
    request["operations"] = [op for op in request["operations"]
                             if op["id"] in operations]
    request["expected_reads"] = []
    result = edit.apply(doc, request)
    assert result.status == "applied", result.response
    return result.document


def picture_pixels(results, spans, frames=144):
    """RGB per film frame from resolved picture source ranges (Section 6.1).

    ``spans`` maps a picture placement to its film range; frames no
    picture placement covers are the black gap.
    """
    resolved = by_path(results)
    pixels = []
    for frame in range(frames):
        covering = [path for path, (start, end) in spans.items()
                    if start <= frame < end]
        if not covering:
            pixels.append((0, 0, 0))
            continue
        span = resolved[covering[0]]["source_range"]
        assert span["unit"] == "frames"
        label = int(span["start"]["num"]) + frame - spans[covering[0]][0]
        pixels.append((label + 1, 0, 0))
    return pixels


# ---------------------------------------------------------------------------
# Default following and pins
# ---------------------------------------------------------------------------

def test_basis_follows_one_default_per_family():
    results = R.resolve(BASIS)
    assert [r["placement"] for r in results] == [U1, U2, SCORE]
    picture_range = {"start": {"num": "24", "den": "1", "unit": "frames"},
                     "duration": {"num": "72", "den": "1", "unit": "frames"},
                     "unit": "frames"}
    for path in (U1, U2):
        assert by_path(results)[path] == {
            "placement": path, "family": "picture", "definition": "cafe",
            "revision": 7, "member": "A", "digest": DIGEST_A,
            "selection_source": "family-default", "status": "resolved",
            "source_range": picture_range}
    score = by_path(results)[SCORE]
    assert (score["definition"], score["revision"], score["member"]) == \
        ("score", 1, "S")
    assert score["selection_source"] == "family-default"
    assert score["source_range"] == {
        "start": {"num": "0", "den": "1", "unit": "samples"},
        "duration": {"num": "288000", "den": "1", "unit": "samples"},
        "unit": "samples"}
    # Every field of Section 8.4 is present and nothing else is.
    assert set(score) == {"placement", "family", "definition", "revision",
                         "member", "digest", "selection_source", "status",
                         "source_range"}


def test_cafe_pin_ops_pin_one_use_and_advance_the_picture_default():
    """The corpus Step P scenario: pin ``u1``, then move the default."""
    doc = apply_ops(read(TRIMMED), ["op1", "op2"])
    results = by_path(R.resolve(doc))
    assert results[U1]["selection_source"] == "local-pin"
    assert (results[U1]["revision"], results[U1]["member"],
            results[U1]["digest"]) == (7, "A", DIGEST_A)
    assert results[U2]["selection_source"] == "family-default"
    assert (results[U2]["revision"], results[U2]["member"],
            results[U2]["digest"]) == (8, "B", DIGEST_B)
    assert results[U2]["source_range"]["duration"]["num"] == "60"
    assert results[U2]["source_range"]["start"]["num"] == "24"
    # The audio default, pin set and placement are untouched.
    assert results[SCORE] == by_path(R.resolve(TRIMMED))[SCORE]
    assert results[SCORE]["selection_source"] == "family-default"
    # Cross-check against the independently derived corpus expectation.
    assert R.resolve(doc) == read(PINNED_EXPECTED)["resolution"]


def test_pinned_and_following_references_differ_only_in_selection_source():
    """Pinning alone changes intent, not the asset (Section 8.5 Step P)."""
    doc = apply_ops(basis(), ["op1"])
    results = by_path(R.resolve(doc))
    assert results[U1]["selection_source"] == "local-pin"
    assert results[U2]["selection_source"] == "family-default"
    stripped = [{k: v for k, v in results[p].items()
                 if k not in ("placement", "selection_source")}
                for p in (U1, U2)]
    assert stripped[0] == stripped[1]


def test_changing_the_default_updates_followers_only():
    before = by_path(R.resolve(basis()))
    moved = apply_ops(basis(), ["op2"])
    after = by_path(R.resolve(moved))
    assert (after[U1]["revision"], after[U1]["member"]) == (8, "B")
    assert (after[U2]["revision"], after[U2]["member"]) == (8, "B")
    assert after[U1]["selection_source"] == "family-default"
    # Ranges follow the placement timing, not the default.
    assert after[U1]["source_range"] == before[U1]["source_range"]
    # The music default is a separate record: nothing on it moved.
    assert after[SCORE] == before[SCORE]
    assert [d for d in moved["defaults"] if d["family"] == "audio"] == \
        [d for d in basis()["defaults"] if d["family"] == "audio"]
    # Moving the audio default moves audio followers only.
    score = copy.deepcopy(moved)
    set_default(score, 1, "S")  # no other score revision exists
    set_default(score, 7, "A")
    assert by_path(R.resolve(score))[SCORE] == before[SCORE]
    # A second score revision, an audio use pinned to revision 1 and an
    # audio follower: moving the audio default moves the follower only
    # and leaves every picture placement as the picture move left it.
    score = with_second_score(moved)
    pin(score, THEME, family="audio", definition="score", revision=1,
        member="S")
    set_default(score, 2, "T", definition="score", family="audio")
    moved_audio = by_path(R.resolve(score))
    for path, selection in [(SCORE, (2, "T", "family-default")),
                            (THEME, (1, "S", "local-pin"))]:
        assert moved_audio[path]["selection_source"] == selection[2]
        assert (moved_audio[path]["revision"],
                moved_audio[path]["member"]) == selection[:2]
        assert moved_audio[path]["status"] == "resolved"
    # Both audio uses read the same source window; only the asset differs.
    assert moved_audio[SCORE]["source_range"] == \
        moved_audio[THEME]["source_range"]
    assert moved_audio[THEME]["source_range"] == before[SCORE]["source_range"]
    for path in (U1, U2):
        assert moved_audio[path] == after[path]
    audio_impact = R.impact(score, default=("score", "audio"))
    assert audio_impact["affected"] == [SCORE]
    assert audio_impact["unaffected"] == [THEME]


@pytest.mark.parametrize("fields,code", [
    ({"revision": 9}, "UNRESOLVED"),            # missing revision
    ({"member": "Z"}, "UNRESOLVED"),            # missing member
    ({"definition": "score", "revision": 1, "member": "S"}, "UNRESOLVED"),
    ({"definition": "nope", "revision": 1, "member": "A"}, "UNRESOLVED"),
    ({"digest": None}, "MISSING_DIGEST"),
    ({"digest": DIGEST_B}, "DIGEST_MISMATCH"),
])
def test_missing_or_bad_pin_never_falls_forward(fields, code):
    """A pin that names nothing usable leaves its placement unresolved
    instead of dropping to the default that would resolve (Section 8.3).
    """
    doc = basis()
    pin(doc, U1, **fields)
    results = by_path(R.resolve(doc))
    assert results[U1]["status"] == "unresolved"
    assert results[U1]["code"] == code
    assert results[U1]["selection_source"] == "local-pin"
    assert results[U1]["revision"] is None and results[U1]["member"] is None
    assert results[U1]["digest"] is None
    assert results[U1]["source_range"] is None
    # The follower beside it is unaffected and still resolves.
    assert results[U2]["member"] == "A"
    assert results[U2]["revision"] == 7


def test_conflicting_pins_and_local_selections_do_not_resolve():
    doc = basis()
    use(doc, U1)["pins"] = [
        {"family": "picture", "definition": "cafe", "revision": 7,
         "member": "A", "digest": DIGEST_A},
        {"family": "picture", "definition": "cafe", "revision": 7,
         "member": "A"}]
    use(doc, U2)["selections"] = [{"family": "picture", "member": "A"},
                                  {"family": "picture", "member": "B"}]
    results = by_path(R.resolve(doc))
    for path in (U1, U2):
        assert results[path]["code"] == "CONFLICTING_SELECTION"
        assert results[path]["selection_source"] is None
        assert results[path]["member"] is None


def test_local_selection_follows_the_default_revision():
    doc = basis()
    use(doc, U2)["selections"] = [{"family": "picture", "member": "A"}]
    before = by_path(R.resolve(doc))[U2]
    assert (before["selection_source"], before["revision"],
            before["member"]) == ("local-selection", 7, "A")
    moved = copy.deepcopy(doc)
    set_default(moved, 8, "B")
    after = by_path(R.resolve(moved))[U2]
    # Member A is not in revision 8: unresolved, never member B.
    assert (after["selection_source"], after["status"], after["code"]) == \
        ("local-selection", "unresolved", "UNRESOLVED")
    # A local selection without its default is unresolved too.
    nodefault = copy.deepcopy(doc)
    nodefault["defaults"] = [d for d in nodefault["defaults"]
                             if d["definition"] != "cafe"]
    assert by_path(R.resolve(nodefault))[U2]["code"] == "UNRESOLVED"
    assert by_path(R.resolve(nodefault))[U1]["selection_source"] is None


def test_document_and_composition_selections_precede_the_default():
    doc = basis()
    doc["film"]["selections"] = [{"family": "picture", "definition": "cafe",
                                  "revision": 7, "member": "A"}]
    results = by_path(R.resolve(doc))
    assert results[U1]["selection_source"] == "document-selection"
    assert (results[U1]["revision"], results[U1]["member"]) == (7, "A")
    moved = copy.deepcopy(doc)
    set_default(moved, 8, "B")
    assert by_path(R.resolve(moved))[U1]["selection_source"] == \
        "document-selection"
    assert by_path(R.resolve(moved))[U1]["member"] == "A"
    # A composition selection changes the member, never the revision.
    comp = basis()
    next(d for d in comp["definitions"] if d["revision"] == 7)[
        "selections"] = [{"family": "picture", "member": "A"}]
    set_default(comp, 8, "B")
    comp_moved = copy.deepcopy(comp)
    set_default(comp_moved, 7, "B")
    results = by_path(R.resolve(comp_moved))
    assert results[U1]["selection_source"] == "composition-selection"
    assert (results[U1]["revision"], results[U1]["member"]) == (7, "A")
    # While the default names revision 8, which has no selection, the
    # default's own member wins.
    assert (by_path(R.resolve(comp))[U1]["revision"],
            by_path(R.resolve(comp))[U1]["member"]) == (8, "B")


# ---------------------------------------------------------------------------
# Pinning alone: identical pixels, then the default moves followers
# ---------------------------------------------------------------------------

def test_pinning_alone_keeps_pixels_then_default_moves_followers_only():
    spans = {U1: (0, 72), U2: (72, 144)}
    basis_pixels = picture_pixels(R.resolve(basis()), spans)

    # Pinning alone changes intent and nothing else.
    pinned = apply_ops(basis(), ["op1"])
    pinned_results = R.resolve(pinned)
    assert by_path(pinned_results)[U1]["selection_source"] == "local-pin"
    assert picture_pixels(pinned_results, spans) == basis_pixels
    assert by_path(pinned_results)[U1]["source_range"] == \
        by_path(R.resolve(basis()))[U1]["source_range"]

    # Advancing the default changes the follower only.
    both = apply_ops(basis(), ["op1", "op2"])
    both_results = by_path(R.resolve(both))
    assert (both_results[U1]["revision"], both_results[U1]["member"],
            both_results[U1]["digest"]) == (7, "A", DIGEST_A)
    assert both_results[U1]["source_range"] == \
        by_path(pinned_results)[U1]["source_range"]
    assert (both_results[U2]["revision"], both_results[U2]["member"],
            both_results[U2]["digest"]) == (8, "B", DIGEST_B)
    pixels = picture_pixels(list(both_results.values()), spans)
    # Frames 0-71 (the pinned use) are pixel-identical to the basis.
    assert pixels[:72] == basis_pixels[:72]
    # Frames 72-143 come from plate B: source 24 at frame 72.
    assert pixels[72] == (25, 0, 0) and pixels[143] == (96, 0, 0)
    # The audio placement resolved identically throughout.
    assert both_results[SCORE] == by_path(R.resolve(basis()))[SCORE]


# ---------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------

def test_publication_reopens_with_the_same_resolved_assets():
    doc = apply_ops(read(TRIMMED), ["op1", "op2"])
    publication = R.publish(doc)
    assert publication["schema_version"] == 0
    assert publication["publication"] == {"document_id": "doc/cafe-twice",
                                          "film_id": "C0"}
    assert publication["placements"] == R.resolve(doc)
    # The working document moves on: pin cleared, default moved back.
    working = copy.deepcopy(doc)
    del use(working, U1)["pins"]
    set_default(working, 7, "A")
    assert by_path(R.resolve(working))[U1]["member"] == "A"
    assert by_path(R.resolve(working))[U2]["member"] == "A"
    # Without bytes nothing reopens, and nothing falls forward to the
    # working default or pin state: the snapshot is the only selector.
    results = by_path(R.reopen(working, publication))
    for path in (U1, U2, SCORE):
        assert (results[path]["status"], results[path]["code"]) == \
            ("unresolved", "UNRESOLVED")
        assert results[path]["member"] is None
    assert results[U1]["selection_source"] == "local-pin"
    assert results[U2]["selection_source"] == "family-default"


def test_publication_is_refused_while_a_placement_is_unresolved():
    doc = basis()
    pin(doc, U1, digest=None)
    with pytest.raises(R.ResolutionError) as excinfo:
        R.publish(doc)
    assert excinfo.value.code == "MISSING_DIGEST"
    assert excinfo.value.diagnostic["path"] == U1
    assert excinfo.value.diagnostic["stage"] == "resolution"


def test_publication_reopen_verifies_bytes_without_fall_forward(tmp_path):
    """Bytes are checked against the frozen digest (Section 2)."""
    doc = apply_ops(read(TRIMMED), ["op1", "op2"])
    media = tmp_path / "media"
    media.mkdir()
    payloads = {"media/cafe-a.mov": b"plate-a", "media/cafe-b.mov": b"plate-b",
                "media/score-s.wav": b"score"}
    for locator, data in payloads.items():
        (tmp_path / locator).write_bytes(data)
    for defn in doc["definitions"]:
        for member in defn["members"]:
            member["digest"] = "sha256:" + hashlib.sha256(
                payloads[member["locator"]]).hexdigest()
    use(doc, U1)["pins"][0]["digest"] = next(
        m["digest"] for d in doc["definitions"] if d["revision"] == 7
        for m in d["members"])
    doc_path = tmp_path / "doc.json"
    doc_path.write_text(json.dumps(doc), encoding="utf-8")
    pub_path = tmp_path / "pub.json"
    cli = [sys.executable, "-m", "open_timeline.resolve", str(doc_path)]
    done = subprocess.run(cli + ["--publish", str(pub_path), "--json"],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    publication = json.loads(pub_path.read_text(encoding="utf-8"))

    media = R.media_directory(tmp_path)
    assert R.reopen(doc, publication, media) == publication["placements"]
    # The working document moves on (pin cleared, default moved back);
    # the publication still reopens with the same resolved assets.
    working = copy.deepcopy(doc)
    del use(working, U1)["pins"]
    set_default(working, 7, "A")
    assert by_path(R.resolve(working))[U2]["member"] == "A"
    assert R.reopen(working, publication, media) == publication["placements"]

    # Absent bytes for the pinned plate: unresolved, never the default B.
    (tmp_path / "media/cafe-a.mov").unlink()
    results = by_path(R.reopen(doc, publication, R.media_directory(tmp_path)))
    assert (results[U1]["status"], results[U1]["code"]) == \
        ("unresolved", "UNRESOLVED")
    assert results[U1]["selection_source"] == "local-pin"
    assert results[U2]["member"] == "B"
    # Mismatched bytes for the follower.
    (tmp_path / "media/cafe-b.mov").write_bytes(b"other-plate")
    results = by_path(R.reopen(doc, publication, R.media_directory(tmp_path)))
    assert results[U2]["code"] == "DIGEST_MISMATCH"
    assert results[U2]["member"] is None and results[U2]["digest"] is None
    assert results[SCORE]["status"] == "resolved"

    # A frozen revision removed from the working document is not
    # replaced by the default's revision.
    gone = copy.deepcopy(doc)
    gone["definitions"] = [d for d in gone["definitions"]
                           if (d["id"], d["revision"]) != ("cafe", 7)]
    (tmp_path / "media/cafe-a.mov").write_bytes(b"plate-a")
    results = by_path(R.reopen(gone, publication, R.media_directory(tmp_path)))
    assert (results[U1]["status"], results[U1]["code"]) == \
        ("unresolved", "UNRESOLVED")
    assert results[U1]["revision"] is None

    # A placement added after publication has no snapshot entry.
    extra = copy.deepcopy(doc)
    use(extra, U2)["item_id"] = "u3"
    results = by_path(R.reopen(extra, publication,
                               R.media_directory(tmp_path)))
    assert (results["C0/picture/u3"]["status"],
            results["C0/picture/u3"]["selection_source"]) == \
        ("unresolved", None)

    # A path escaping the base directory yields no bytes.
    (tmp_path / "outside.mov").write_bytes(b"plate-a")
    escape = copy.deepcopy(doc)
    for d in escape["definitions"]:
        if d["revision"] == 7:
            d["members"][0]["locator"] = "../outside.mov"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.reopen(escape, publication, R.media_directory(tmp_path))
    assert excinfo.value.code == "INVALID_SCHEMA"


def test_publication_reopen_refuses_a_foreign_snapshot():
    doc = basis()
    publication = R.publish(doc)
    assert [r["code"] for r in R.reopen(doc, publication)] == \
        ["UNRESOLVED"] * 3  # no bytes were supplied
    for fault, path in [("schema_version", "publication/schema_version"),
                       ("placements", "publication/placements")]:
        broken = copy.deepcopy(publication)
        broken[fault] = 9 if fault == "schema_version" else {}
        with pytest.raises(R.ResolutionError) as excinfo:
            R.reopen(doc, broken)
        assert excinfo.value.code == "INVALID_SCHEMA"
    faster = copy.deepcopy(doc)
    faster["clock"]["fps"]["num"] = "25"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.reopen(faster, publication)
    assert (excinfo.value.code, excinfo.value.diagnostic["path"]) == \
        ("INVALID_TIME", "publication/clock")


def test_publication_reopen_refuses_a_foreign_document_and_bad_entries():
    doc = basis()
    publication = R.publish(doc)
    # The snapshot names another document or film.
    for field, other in [("document_id", "doc/other-cafe"),
                         ("film_id", "C9")]:
        foreign = copy.deepcopy(publication)
        foreign["publication"][field] = other
        with pytest.raises(R.ResolutionError) as excinfo:
            R.reopen(doc, foreign)
        assert (excinfo.value.code, excinfo.value.diagnostic["path"]) == \
            ("INVALID_SCHEMA", f"publication/publication/{field}")
        assert excinfo.value.diagnostic["actual"] == other
    # The working document was renamed after publication.
    renamed = basis()
    renamed["document_id"] = "doc/other-cafe"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.reopen(renamed, publication)
    assert (excinfo.value.code, excinfo.value.diagnostic["path"]) == \
        ("INVALID_SCHEMA", "publication/publication/document_id")
    # An entry whose family is not its track's, or whose source range is
    # not a range in the family's unit, is refused, not left unresolved.
    score_index = [r["placement"] for r in publication["placements"]
                   ].index(SCORE)

    def wrong_family(entry):
        entry["family"] = "picture"

    def wrong_unit(entry):
        entry["source_range"]["unit"] = "frames"

    def bad_number(entry):
        entry["source_range"]["start"]["num"] = 24

    def extra_key(entry):
        entry["source_range"]["end"] = {"num": "0", "den": "1"}

    for fault, path in [
            (wrong_family, f"publication/placements[{score_index}]/family"),
            (wrong_unit,
             f"publication/placements[{score_index}]/source_range/unit"),
            (bad_number,
             f"publication/placements[{score_index}]"
             "/source_range/start/num"),
            (extra_key,
             f"publication/placements[{score_index}]/source_range")]:
        broken = copy.deepcopy(publication)
        fault(broken["placements"][score_index])
        with pytest.raises(R.ResolutionError) as excinfo:
            R.reopen(doc, broken)
        assert (excinfo.value.code, excinfo.value.diagnostic["stage"],
                excinfo.value.diagnostic["path"]) == \
            ("INVALID_SCHEMA", "structure", path)
    # A non-finite number in a decoded snapshot fails closed as well.
    publication["placements"][score_index]["source_range"]["start"]["num"] = \
        float("nan")
    with pytest.raises(R.ResolutionError) as excinfo:
        R.reopen(doc, publication)
    assert (excinfo.value.code, excinfo.value.diagnostic["path"]) == \
        ("INVALID_SCHEMA",
         f"publication/placements[{score_index}]/source_range/start/num")


def test_media_directory_yields_no_bytes_for_a_symlink_escape(tmp_path):
    base = tmp_path / "base"
    media = base / "media"
    media.mkdir(parents=True)
    (tmp_path / "outside.mov").write_bytes(b"plate-a")
    (media / "inside.mov").write_bytes(b"plate-b")
    (media / "link.mov").symlink_to(tmp_path / "outside.mov")
    assert (media / "link.mov").read_bytes() == b"plate-a"
    source = R.media_directory(base)
    assert source["media/inside.mov"] == b"plate-b"
    # Bytes behind the link exist but lie outside the base: no bytes.
    for locator in ("media/link.mov", "managed:x"):
        with pytest.raises(KeyError):
            source[locator]
    doc = basis()
    members = [m for d in doc["definitions"] for m in d["members"]]
    next(m for m in members if m["id"] == "A")["locator"] = "media/link.mov"
    next(m for m in members if m["id"] == "B")["locator"] = "media/missing.mov"
    results = by_path(R.reopen(doc, R.publish(doc), source))
    assert (results[U1]["status"], results[U1]["code"]) == \
        ("unresolved", "UNRESOLVED")
    assert (results[U2]["status"], results[U2]["code"]) == \
        ("unresolved", "UNRESOLVED")


# ---------------------------------------------------------------------------
# Impact, alternatives, compatibility, status
# ---------------------------------------------------------------------------

def test_impact_of_moving_the_default_lists_followers_only():
    result = R.impact(basis(), default=("cafe", "picture"))
    assert result["affected"] == [U1, U2] and result["unaffected"] == []
    assert result["omitted"] == 1  # the score placement is out of scope
    pinned = apply_ops(basis(), ["op1"])
    result = R.impact(pinned, default=("cafe", "picture"))
    assert result["affected"] == [U2]
    assert result["unaffected"] == [U1]
    assert by_path(result["placements"])[U1]["pinned"] is True
    # The audio default concerns the audio placement alone.
    result = R.impact(pinned, default=("score", "audio"))
    assert result["affected"] == [SCORE] and result["omitted"] == 2


def by_path_rows(rows):
    return {r["placement"]: r for r in rows}


def test_impact_of_an_asset_and_of_one_placement():
    doc = apply_ops(basis(), ["op1", "op2"])
    result = R.impact(doc, definition="cafe", revision=7, member="A")
    assert result["affected"] == [U1] and result["unaffected"] == [U2]
    assert result["query"] == {"definition": "cafe", "revision": 7,
                               "member": "A"}
    assert R.impact(doc, definition="cafe")["affected"] == [U1, U2]
    assert R.impact(doc, placement=U2)["affected"] == [U2]
    assert R.impact(doc, placement=U2)["omitted"] == 2
    with pytest.raises(R.ResolutionError) as excinfo:
        R.impact(doc)
    assert excinfo.value.code == "AMBIGUOUS_TARGET"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.impact(doc, default=("cafe", "stereo"))
    assert excinfo.value.code == "INVALID_RANGE"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.impact(doc, placement="C0/picture/zz")
    assert excinfo.value.code == "MISSING_MEDIA"


def asset(rows, revision, member):
    return next(r for r in rows
                if (r["revision"], r["member"]) == (revision, member))


def test_alternatives_must_match_the_role_and_supply_the_range():
    result = R.alternatives(TRIMMED, U2)
    rows = result["alternatives"]
    assert [(r["revision"], r["member"]) for r in rows] == [(7, "A"), (8, "B")]
    for row in rows:
        assert row["compatible"] is True and row["code"] is None
        assert row["source_range"]["start"]["num"] == "24"
        assert row["source_range"]["duration"]["num"] == "60"
    assert asset(rows, 7, "A")["current"] is True
    assert asset(rows, 8, "B")["current"] is False
    assert result["compatible"] == ["cafe@7/A", "cafe@8/B"]

    # An audio member of the same definition can never take a picture use.
    doc = basis()
    cafe8 = next(d for d in doc["definitions"] if d["revision"] == 8)
    cafe8["members"].append({"id": "S", "locator": "media/x.wav",
                             "digest": DIGEST_A,
                             "samples": {"num": "96", "den": "1",
                                         "unit": "samples"},
                             "sample_rate": 48000})
    rows = R.alternatives(doc, U1)["alternatives"]
    wrong = asset(rows, 8, "S")
    assert (wrong["compatible"], wrong["code"], wrong["cause"]) == \
        (False, "UNRESOLVED", "wrong-family-member")

    # A shorter recorded body fails the same way the placement would.
    short = copy.deepcopy(doc)
    short["definitions"].append({
        "id": "cafe", "revision": 9,
        "members": [{"id": "C", "locator": "media/cafe-c.mov",
                     "digest": DIGEST_A,
                     "frames": {"num": "48", "den": "1", "unit": "frames"}}],
        "body": {"items": [{"item_id": "c1", "kind": "clip", "member": "C",
                            "in": {"num": "0", "den": "1", "unit": "frames"},
                            "duration": {"num": "48", "den": "1",
                                         "unit": "frames"},
                            "speed": {"num": "1", "den": "1",
                                      "unit": "multiplier"}}]}})
    rows = R.alternatives(short, U1)["alternatives"]
    assert asset(rows, 9, "C")["code"] == "RANGE_EXCEEDS_MEMBER"
    assert asset(rows, 9, "C")["source_range"] is None
    assert asset(rows, 7, "A")["compatible"] is True

    # A placement that overruns every plate has no compatible alternative.
    over = basis()
    use(over, U1)["duration"]["num"] = "96"
    over["film"]["duration"]["num"] = "168"
    rows = R.alternatives(over, U1)["alternatives"]
    assert [r["code"] for r in rows] == ["RANGE_EXCEEDS_MEMBER"] * 2
    assert by_path(R.resolve(over))[U1]["code"] == "RANGE_EXCEEDS_MEMBER"

    # Single-candidate checks name the Section 8.3 cause.
    assert R.compatible(basis(), U1, 9, "A")["cause"] == "missing-revision"
    assert R.compatible(basis(), U1, 7, "Z")["cause"] == "missing-member"
    assert R.compatible(basis(), U1, 7, "A")["compatible"] is True


def test_status_is_distinct_from_take_and_revision():
    doc = basis()
    base_rows = by_path_rows(R.statuses(doc)["placements"])
    assert (base_rows[U1]["status"], base_rows[U1]["item_status"],
            base_rows[U1]["revision"], base_rows[U1]["member"]) == \
        ("resolved", "output", 7, "A")

    # A draft item keeps its identity: status selects no member.
    draft = basis()
    use(draft, U1)["status"] = "draft"
    assert R.resolve(draft)[0] == R.resolve(basis())[0]
    row = by_path_rows(R.statuses(draft)["placements"])[U1]
    assert (row["status"], row["item_status"], row["member"]) == \
        ("resolved", "draft", "A")
    # Track status applies where the item has none (Section 6.5).
    guided = basis()
    next(t for t in guided["film"]["tracks"] if t["id"] == "picture")[
        "status"] = "guide"
    rows = by_path_rows(R.statuses(guided)["placements"])
    assert (rows[U1]["item_status"], rows[U2]["item_status"],
            rows[SCORE]["item_status"]) == ("guide", "guide", "output")
    assert R.publish(draft)["placements"] == R.publish(basis())["placements"]

    # A take or revision change alters no status.
    moved = apply_ops(basis(), ["op2"])
    rows = by_path_rows(R.statuses(moved)["placements"])
    assert (rows[U2]["item_status"], rows[U2]["revision"],
            rows[U2]["member"]) == ("output", 8, "B")
    # An unresolved placement reports both facts without inventing either.
    lost = basis()
    pin(lost, U1, revision=9)
    row = by_path_rows(R.statuses(lost)["placements"])[U1]
    assert (row["status"], row["item_status"], row["member"],
            row["selection_source"]) == ("unresolved", "output", None,
                                        "local-pin")


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

def test_unsupported_effects_and_producers_block_publication_only():
    doc = read(TRIMMED)
    use(doc, U2)["effects"] = [{"id": "fx", "kind": "flip",
                                "family": "picture",
                                "value": {"num": "1", "den": "1",
                                          "unit": "linear"},
                                "enabled": True}]
    diags = R.capability_diagnostics(doc)
    assert [(d["stage"], d["code"], d["path"]) for d in diags] == [
        ("capability", "UNSUPPORTED_EFFECT",
         "film/tracks[0]/items[1]/effects[0]")]
    assert diags[0]["actual"] == "flip"
    # Resolution and every other read still succeed and keep the effect.
    assert R.resolve(doc) == R.resolve(read(TRIMMED))
    assert R.alternatives(doc, U2)["compatible"] == ["cafe@7/A", "cafe@8/B"]
    with pytest.raises(R.ResolutionError) as excinfo:
        R.publish(doc)
    assert [d["code"] for d in excinfo.value.diagnostics] == \
        ["UNSUPPORTED_EFFECT"]
    assert use(doc, U2)["effects"][0]["kind"] == "flip"

    claim = basis()
    use(claim, U2)["extensions"] = {"vendor.producer": {"required": True}}
    diags = R.capability_diagnostics(claim)
    assert [(d["code"], d["path"]) for d in diags] == [
        ("UNSUPPORTED_PRODUCER", "film/tracks[0]/items[1]/extensions/"
                                 "vendor.producer")]
    assert R.resolve(claim)[1]["status"] == "resolved"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.publish(claim)
    assert excinfo.value.code == "UNSUPPORTED_PRODUCER"

    # Optional or unrelated extension data stays inert.
    inert = basis()
    use(inert, U2)["extensions"] = {
        "vendor.producer": {"required": False},
        "vendor.extra": {"k": [0, False, "é"]}}
    next(d for d in inert["definitions"] if d["revision"] == 8)[
        "extensions"] = {"vendor.producer": "required"}
    assert R.capability_diagnostics(inert) == []
    assert R.publish(inert)["placements"] == R.publish(basis())["placements"]
    assert use(inert, U2)["extensions"]["vendor.extra"] == \
        {"k": [0, False, "é"]}


@pytest.mark.parametrize("text,path", [
    ('{"schema_version": 0, "schema_version": 0}', "schema_version"),
    ('{"a": {"b": 1, "b": 2}}', "a/b"),
    ('{"clock": NaN}', "clock"),
    ('{"x": 1e999}', "x"),
])
def test_duplicate_keys_and_nonfinite_numbers_fail_closed(tmp_path, text,
                                                          path):
    bad = tmp_path / "bad.json"
    bad.write_text(text, encoding="utf-8")
    with pytest.raises(R.ResolutionError) as excinfo:
        R.resolve(bad)
    assert excinfo.value.code == "INVALID_SCHEMA"
    assert excinfo.value.diagnostic["path"] == path
    decoded = basis()
    decoded["film"]["x"] = float("inf")
    with pytest.raises(R.ResolutionError) as excinfo:
        R.resolve(decoded)
    assert (excinfo.value.code, excinfo.value.diagnostic["path"]) == \
        ("INVALID_SCHEMA", "film/x")


def test_earlier_stages_block_resolution_in_frozen_order():
    # Identity stage: two defaults for one (definition, family).
    doc = basis()
    doc["defaults"].append({"definition": "cafe", "family": "picture",
                            "revision": 8, "member": "B"})
    with pytest.raises(R.ResolutionError) as excinfo:
        R.resolve(doc)
    assert excinfo.value.code == "CONFLICTING_SELECTION"
    assert excinfo.value.diagnostic["stage"] == "identity"
    assert excinfo.value.diagnostic["path"] == "defaults/cafe/picture"
    # Time stage: a track longer than the declared film.
    doc = basis()
    use(doc, U2)["duration"]["num"] = "73"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.resolve(doc)
    assert (excinfo.value.code, excinfo.value.diagnostic["stage"],
            excinfo.value.diagnostic["path"]) == \
        ("INVALID_TIME", "time", "film/tracks[0]")
    # Time stage: a nonpositive member extent.
    doc = basis()
    next(m for d in doc["definitions"] for m in d["members"]
         if m["id"] == "A")["frames"]["num"] = "0"
    with pytest.raises(R.ResolutionError) as excinfo:
        R.resolve(doc)
    assert (excinfo.value.code, excinfo.value.diagnostic["path"]) == \
        ("INVALID_TIME", "definitions[0]/members[0]/frames")


def test_name_queries_and_path_faults():
    results = R.resolve_name(basis(), "Café")
    assert [r["placement"] for r in results] == [U1, U2]
    assert results == R.resolve(basis())[:2]
    assert R.resolve_name(basis(), "score") == []
    with pytest.raises(R.ResolutionError) as excinfo:
        R.resolve_placement(basis(), "Café")
    assert (excinfo.value.code, excinfo.value.diagnostic["path"]) == \
        ("MISSING_MEDIA", "Café")
    with pytest.raises(R.ResolutionError) as excinfo:
        R.resolve_placement(basis(), "C0/picture/u9")
    assert excinfo.value.code == "MISSING_MEDIA"
    single = R.resolve_placement(basis(), SCORE)
    assert single["placement"] == SCORE and single["member"] == "S"


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def test_cli_resolves_queries_and_reports_diagnostics():
    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "open_timeline.resolve", *args],
            capture_output=True, text=True)
    done = run(str(TRIMMED), "--json")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == R.resolve(TRIMMED)
    done = run(str(TRIMMED))
    assert done.returncode == 0
    assert "C0/picture/u2 picture cafe@7 member=A " \
        "source=family-default range=[24, 84) frames" in done.stdout
    done = run(str(BASIS), "--placement", U1, "--json")
    assert json.loads(done.stdout) == [R.resolve(basis())[0]]
    done = run(str(BASIS), "--impact-default", "cafe/picture", "--json")
    assert json.loads(done.stdout)["affected"] == [U1, U2]
    done = run(str(BASIS), "--alternatives", U1, "--json")
    assert json.loads(done.stdout)["compatible"] == ["cafe@7/A", "cafe@8/B"]
    done = run(str(BASIS), "--impact-default", "cafe", "--json")
    assert done.returncode == 2
    assert json.loads(done.stdout)["code"] == "INVALID_RANGE"
    done = run(str(BASIS), "--placement", "C0/picture/u9", "--json")
    assert done.returncode == 2
    assert json.loads(done.stdout)["code"] == "MISSING_MEDIA"
    done = run(str(BASIS), "--placement", U1, "--name", "Café")
    assert done.returncode == 2 and "AMBIGUOUS_TARGET" in done.stderr
    # A malformed revision is refused, never widened to the definition.
    for selector in ("cafe@x", "cafe@", "cafe@0", "cafe@-7", "cafe@７",
                     "cafe@8/B", "cafe@7x:A"):
        done = run(str(BASIS), "--impact-definition", selector, "--json")
        assert done.returncode == 2, done.stdout
        assert "Traceback" not in done.stderr
        report = json.loads(done.stdout)
        assert (report["code"], report["path"]) == \
            ("INVALID_RANGE", "impact/definition")
        assert "affected" not in report
    for selector, affected in [("cafe@7", [U1, U2]), ("cafe@7:A", [U1, U2]),
                               ("cafe@8:B", [])]:
        done = run(str(BASIS), "--impact-definition", selector, "--json")
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout)["affected"] == affected
    # The resolver loads no OTIO package.
    source = (ROOT / "open_timeline" / "resolve.py").read_text(
        encoding="utf-8")
    assert "opentimelineio" not in source


def test_cli_reopen_refuses_unstrict_publication_json(tmp_path):
    """A duplicated key or a non-finite number in the snapshot file."""
    pub = tmp_path / "pub.json"
    done = subprocess.run(
        [sys.executable, "-m", "open_timeline.resolve", str(BASIS),
         "--publish", str(pub)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    text = pub.read_text(encoding="utf-8")
    source_line = '      "selection_source": "family-default",\n'
    assert text.count(source_line) == 3  # U1, U2 and the score
    for needle, bad, path in [
            ('  "schema_version": 0,',
             '  "schema_version": 0,\n  "schema_version": 0,',
             "schema_version"),
            ('  "schema_version": 0,', '  "schema_version": NaN,',
             "schema_version"),
            ('  "schema_version": 0,', '  "schema_version": Infinity,',
             "schema_version"),
            (source_line, source_line * 2,
             "placements[0]/selection_source")]:
        pub.write_text(text.replace(needle, bad), encoding="utf-8")
        for flags in ([], ["--json"]):
            done = subprocess.run(
                [sys.executable, "-m", "open_timeline.resolve", str(BASIS),
                 "--reopen", str(pub), *flags],
                capture_output=True, text=True)
            assert done.returncode == 2, done.stdout + done.stderr
            assert "Traceback" not in done.stderr
            assert "C0/picture/u1 picture" not in done.stdout
            if flags:
                report = json.loads(done.stdout)
                assert (report["code"], report["path"]) == \
                    ("INVALID_SCHEMA", path)
                assert "placements" not in report
            else:
                assert done.stdout == ""
                assert done.stderr.startswith("INVALID_SCHEMA "), done.stderr
    pub.write_text("not json", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "open_timeline.resolve", str(BASIS),
         "--reopen", str(pub), "--json"], capture_output=True, text=True)
    assert done.returncode == 2
    assert json.loads(done.stdout)["code"] == "INVALID_SCHEMA"


def test_cli_reopen_treats_a_nul_locator_as_an_absent_asset(tmp_path):
    doc = basis()
    next(m for d in doc["definitions"] for m in d["members"]
         if m["id"] == "A")["locator"] = "media/a\x00b.mov"
    (tmp_path / "media").mkdir()
    doc_path = tmp_path / "doc.json"
    doc_path.write_text(json.dumps(doc), encoding="utf-8")
    pub = tmp_path / "pub.json"
    cli = [sys.executable, "-m", "open_timeline.resolve", str(doc_path)]
    done = subprocess.run(cli + ["--publish", str(pub), "--json"],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    done = subprocess.run(cli + ["--reopen", str(pub), "--media",
                                 str(tmp_path), "--json"],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    results = by_path(json.loads(done.stdout))
    assert (results[U1]["status"], results[U1]["code"]) == \
        ("unresolved", "UNRESOLVED")
    assert (results[U1]["definition"], results[U1]["selection_source"]) == \
        ("cafe", "family-default")
    assert results[U1]["member"] is None
    # The locator never named a file, so nothing is there to digest.
    assert results[U2]["status"] == "unresolved"
