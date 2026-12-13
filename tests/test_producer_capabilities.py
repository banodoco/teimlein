"""Producer capability tests for ``open_timeline.producers`` (OCD-10b).

Expectations are derived from the contract: Section 9.2 (opening,
parsing, inspecting, formatting, editing, and validating never
import, probe, install, fetch, or execute referenced code; denial
launches nothing and writes nothing), Section 10.2 (only an explicit
required producer claim blocks at the capability stage; optional
extension data stays inert and preserved), Section 11.2
(``UNSUPPORTED_PRODUCER`` / ``UNSUPPORTED_SEEK`` / ``EXECUTION_DENIED``
remedies), and Section 13 (no producer kind is admitted in this
freeze). The mock producer below records every call and can write a
sentinel file; production code must never cause either. Synthetic
media for the one successful render are generated here from the
Section 6.1 probe recipes, never read from corpus expectations.
"""

import ast
import copy
import hashlib
import io
import json
import struct
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline import producers  # noqa: E402
from open_timeline.inspect import at_frame, main as inspect_main  # noqa: E402
from open_timeline.inspect import outline, uses  # noqa: E402
from open_timeline.render import RenderError, render_document  # noqa: E402
from open_timeline.text import format_document, validate_document  # noqa: E402

TINY = ROOT / "examples" / "tiny.json"
BASIS = ROOT / "corpus" / "cafe" / "inputs" / "basis.json"
KEY = producers.PRODUCER_EXTENSION_KEY


def tiny():
    return json.loads(TINY.read_text(encoding="utf-8"))


def picture(data):
    return data["film"]["tracks"][0]


def music(data):
    return data["film"]["tracks"][1]


def rat(num, unit="frames"):
    return {"num": str(num), "den": "1", "unit": unit}


def rich_claim():
    """A required claim exercising every declared facet."""
    return {
        "required": True,
        "producer": "vendor.example/render",
        "schema_version": 0,
        "ports": [
            {"name": "video", "version": 2, "family": "picture",
             "alpha": True},
            {"name": "sound", "version": 1, "family": "audio",
             "audio": True},
        ],
        "inputs": [
            {"name": "plate", "family": "picture"},
            {"name": "score", "family": "audio"},
        ],
        "outputs": [
            {"name": "sequence", "version": 1, "family": "picture",
             "alpha": True, "sequence_only": True},
        ],
        "defaults": {
            "in": rat(0),
            "duration": rat(72),
            "gain": {"num": "1", "den": "1", "unit": "linear"},
        },
        "time_request": {
            "start": rat(24), "duration": rat(72), "access": "sequence",
        },
        "alpha": True,
        "audio": True,
        "sequence_only": True,
        "proxy_policy": "declared-only",
    }


class MockProducer:
    """Sentinel producer: records calls and writes a file if invoked."""

    def __init__(self, sentinel=None):
        self.calls = []
        self.sentinel = sentinel

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.sentinel is not None:
            Path(self.sentinel).write_text("invoked", encoding="utf-8")
        return "rendered"


def attach(data, where, claim):
    extensions = {KEY: copy.deepcopy(claim)}
    if where == "film":
        data["film"]["extensions"] = extensions
    elif where == "track":
        picture(data)["extensions"] = extensions
    elif where == "use":
        picture(data)["items"][0]["extensions"] = extensions
    elif where == "use2":
        picture(data)["items"][1]["extensions"] = extensions
    elif where == "score":
        music(data)["items"][0]["extensions"] = extensions
    elif where == "definition":
        data["definitions"][0]["extensions"] = extensions
    elif where == "clip":
        data["definitions"][0]["body"]["items"][0]["extensions"] = extensions
    else:  # pragma: no cover
        raise AssertionError(where)
    return data


_wav_cache = {}


def _plate_bytes(frame_count=96):
    header = b"P6\n4 3\n255\n"
    frame = header + bytes((1, 0, 0)) * 12
    return frame * frame_count


def _wav_bytes(sample_count=288000):
    if sample_count not in _wav_cache:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(48000)
            handle.writeframes(b"".join(
                struct.pack("<hh", (n % 257) - 128, -((n % 257) - 128))
                for n in range(sample_count)))
        _wav_cache[sample_count] = buf.getvalue()
    return _wav_cache[sample_count]


def write_renderable(tmp_path, mutate=None):
    """Basis document copy with real synthetic media and digests."""
    raw = json.loads(BASIS.read_text(encoding="utf-8"))
    if mutate is not None:
        mutate(raw)
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    digests = {}
    for definition in raw["definitions"]:
        for member in definition["members"]:
            if "frames" in member:
                data = _plate_bytes(int(member["frames"]["num"]))
                filename = f"{member['id']}.ppm"
            else:
                data = _wav_bytes(int(member["samples"]["num"]))
                filename = f"{member['id']}.wav"
            (media / filename).write_bytes(data)
            digests[member["digest"]] = (
                "sha256:" + hashlib.sha256(data).hexdigest())
            member["locator"] = f"media/{filename}"
            member["digest"] = digests[member["digest"]]
    for track in raw["film"]["tracks"]:
        for item in track["items"]:
            for pin in item.get("pins", []) or []:
                if pin.get("digest") in digests:
                    pin["digest"] = digests[pin["digest"]]
    doc = tmp_path / "document.json"
    doc.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return doc


def inventory(root):
    return sorted(str(p.relative_to(root))
                  for p in Path(root).rglob("*") if p.is_file())


# ---------------------------------------------------------------------------
# Declaration parsing: versioned ports, slots, time, alpha, audio, proxy
# ---------------------------------------------------------------------------

def test_rich_declaration_requirements_are_extracted():
    decl = producers.parse_declaration(rich_claim())
    assert decl.malformed == ()
    assert decl.producer_id == "vendor.example/render"
    assert decl.proxy_policy == "declared-only"
    assert decl.sequence_only and decl.alpha and decl.audio
    reqs = producers.capability_requirements(decl)
    assert set(reqs) == {
        "producer:vendor.example/render",
        "schema:0",
        "port:video@2",
        "port:sound@1",
        "input:plate",
        "input:score",
        "output:sequence@1",
        "alpha",
        "audio",
        "sequence-only",
        "time-access:sequence",
        "proxy:declared-only",
    }
    # No producer capability is admitted in this freeze.
    assert producers.unsupported_requirements(decl) == reqs
    assert producers.capabilities()["admitted_producers"] == []
    assert producers.capabilities()["admitted_requirements"] == []


def test_legacy_minimal_claim_requirements():
    decl = producers.parse_declaration({"required": True})
    assert decl.malformed == ()
    assert producers.capability_requirements(decl) == (
        "producer:(unnamed)", "proxy:undeclared")


@pytest.mark.parametrize("claim", [
    {"required": True, "ports": [{"name": "video", "version": "2"}]},
    {"required": True, "ports": [{"name": "video", "version": 0}]},
    {"required": True, "ports": [{"version": 1}]},
    {"required": True, "ports": "video"},
    {"required": True, "inputs": [{"family": "picture"}]},
    {"required": True, "inputs": "plate"},
    {"required": True, "schema_version": 1},
    {"required": True, "proxy_policy": "sometimes"},
    {"required": True, "alpha": "yes"},
    {"required": True, "time_request": {"access": "random"}},
    {"required": True, "time_request": {"start": 1.5}},
    {"required": True,
     "time_request": {"start": {"num": "1", "den": "0", "unit": "frames"}}},
    {"required": True, "defaults": {"duration": 72.0}},
    {"required": True, "defaults": {"in": "zero"}},
])
def test_malformed_required_facets_collapse_to_unsupported(claim):
    decl = producers.parse_declaration(claim)
    assert decl.malformed
    diags = producers.claim_diagnostics(claim, f"film/extensions/{KEY}")
    assert len(diags) == 1
    diag = diags[0]
    assert diag["stage"] == "capability"
    assert diag["code"] == "UNSUPPORTED_PRODUCER"
    assert diag["actual"] == claim
    assert diag["remedy"] == "strip the claim for a render claim"


def test_exact_rational_time_request_is_well_formed():
    claim = rich_claim()
    claim["time_request"] = {
        "start": {"num": "1", "den": "2", "unit": "seconds"},
        "duration": rat(3), "access": "bounded-replay",
    }
    assert producers.parse_declaration(claim).malformed == ()
    float_time = rich_claim()
    float_time["time_request"] = {"start": 0.5, "access": "sequence"}
    assert producers.parse_declaration(float_time).malformed


# ---------------------------------------------------------------------------
# Unsupported-capability diagnostics, identical in validation and rendering
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("where,path", [
    ("film", "film/extensions/vendor.producer"),
    ("track", "film/tracks[0]/extensions/vendor.producer"),
    ("use", "film/tracks[0]/items[0]/extensions/vendor.producer"),
    ("definition", "definitions[0]/extensions/vendor.producer"),
    ("clip", "definitions[0]/body/items[0]/extensions/vendor.producer"),
])
def test_required_claim_recognised_identically_everywhere(where, path):
    claim = rich_claim()
    data = attach(tiny(), where, claim)
    result = validate_document(data)
    assert result.diagnostics == ()
    assert not result.valid
    assert len(result.capability_diagnostics) == 1
    diag = result.capability_diagnostics[0]
    assert diag["stage"] == "capability"
    assert diag["code"] == "UNSUPPORTED_PRODUCER"
    assert diag["path"] == path
    assert diag["actual"] == claim
    # The shared check itself, and the renderer-facing node check,
    # recognise the identical required capability with the same code.
    assert producers.claim_diagnostics(claim, path)[0]["code"] == diag["code"]
    node = {"extensions": {KEY: claim}}
    node_diags = producers.node_diagnostics([node], "somewhere")
    assert [d["code"] for d in node_diags] == ["UNSUPPORTED_PRODUCER"]
    # The shared check is what validation returns, byte for byte.
    assert producers.required_diagnostics(data) == tuple(
        result.capability_diagnostics)
    assert "producer:vendor.example/render" in producers.requirements_for(data)


@pytest.mark.parametrize("claim", [
    {"required": False},
    {},
    {"required": "true"},
    {"required": 1},
    {"required": None},
    True,
    "vendor.example/render",
    {"producer": "vendor.example/render"},
    {"nested": {"required": True}},
])
def test_optional_claims_stay_inert_and_preserved(claim):
    data = tiny()
    data["film"]["extensions"] = {KEY: copy.deepcopy(claim)}
    assert producers.is_required_claim(claim) is False
    assert producers.required_diagnostics(data) == ()
    result = validate_document(data)
    assert result.valid
    assert result.capability_diagnostics == ()
    formatted = format_document(data)
    reparsed = json.loads(formatted)
    assert reparsed["film"]["extensions"] == {KEY: claim}


def test_sequence_only_direct_access_is_unsupported_seek():
    claim = rich_claim()
    claim["time_request"] = {
        "start": rat(24), "duration": rat(72), "access": "direct"}
    diags = producers.claim_diagnostics(
        claim, "film/extensions/vendor.producer")
    assert [d["code"] for d in diags] == ["UNSUPPORTED_SEEK"]
    assert diags[0]["remedy"] == "use bounded replay or materialise"
    # Sequential access to the same sequence-only output is the plain
    # unsupported-producer fault, not a seek fault.
    claim["time_request"]["access"] = "sequence"
    diags = producers.claim_diagnostics(
        claim, "film/extensions/vendor.producer")
    assert [d["code"] for d in diags] == ["UNSUPPORTED_PRODUCER"]
    # A scoped direct request upgrades a sequence-only claim to a seek
    # fault, while a scoped sequential request does not.
    data = attach(tiny(), "use", claim)
    direct = producers.scoped_diagnostics(
        data, producers.OutputRequest(
            placements=("C0/picture/u1",), access="direct"))
    assert [d["code"] for d in direct] == ["UNSUPPORTED_SEEK"]
    sequential = producers.scoped_diagnostics(
        data, producers.OutputRequest(
            placements=("C0/picture/u1",), access="sequence"))
    assert [d["code"] for d in sequential] == ["UNSUPPORTED_PRODUCER"]


def test_declared_direct_sequence_claim_refused_by_render(tmp_path):
    claim = rich_claim()
    claim["time_request"] = {
        "start": rat(24), "duration": rat(72), "access": "direct"}
    data = attach(tiny(), "use", claim)
    result = validate_document(data)
    assert [d["code"] for d in result.capability_diagnostics] == [
        "UNSUPPORTED_SEEK"]
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(RenderError) as caught:
        render_document(doc, out)
    assert caught.value.code == "UNSUPPORTED_SEEK"
    assert not out.exists() or not list(out.iterdir())


# ---------------------------------------------------------------------------
# Scoped output requests
# ---------------------------------------------------------------------------

def test_scoped_request_by_placement_and_family():
    data = attach(tiny(), "use", rich_claim())
    req = producers.OutputRequest(placements=("C0/picture/u1",))
    diags = producers.scoped_diagnostics(data, req)
    assert len(diags) == 1
    assert diags[0]["path"] == (
        "film/tracks[0]/items[0]/extensions/vendor.producer")
    assert producers.scoped_diagnostics(
        data, producers.OutputRequest(placements=("C0/picture/u2",))) == ()
    assert producers.scoped_diagnostics(
        data, producers.OutputRequest(families=("audio",))) == ()
    assert len(producers.scoped_diagnostics(
        data, producers.OutputRequest(families=("picture",)))) == 1
    assert producers.scoped_diagnostics(
        data, producers.OutputRequest(placements=())) == ()
    # Requirements follow the same scope.
    assert "producer:vendor.example/render" in producers.requirements_for(
        data, req)
    assert producers.requirements_for(
        data, producers.OutputRequest(placements=("C0/picture/u2",))) == ()
    assert req.to_dict() == {"placements": ["C0/picture/u1"]}


def test_scoped_request_reaches_definition_clip_track_and_film_claims():
    claim = rich_claim()
    by_definition = attach(tiny(), "definition", claim)
    hit = producers.scoped_diagnostics(
        by_definition,
        producers.OutputRequest(placements=("C0/picture/u2",)))
    assert [d["path"] for d in hit] == [
        "definitions[0]/extensions/vendor.producer"]
    miss = producers.scoped_diagnostics(
        by_definition,
        producers.OutputRequest(placements=("C0/music/score",)))
    assert miss == ()

    by_clip = attach(tiny(), "clip", claim)
    hit = producers.scoped_diagnostics(
        by_clip,
        producers.OutputRequest(placements=("C0/picture/u1",)))
    assert [d["path"] for d in hit] == [
        "definitions[0]/body/items[0]/extensions/vendor.producer"]

    by_track = attach(tiny(), "track", claim)
    assert producers.scoped_diagnostics(
        by_track,
        producers.OutputRequest(families=("audio",))) == ()
    assert len(producers.scoped_diagnostics(
        by_track,
        producers.OutputRequest(families=("picture",)))) == 1

    by_film = attach(tiny(), "film", claim)
    # A film-level claim affects every scoped output request.
    assert len(producers.scoped_diagnostics(
        by_film, producers.OutputRequest(
            placements=("C0/music/score",)))) == 1


def test_scoped_request_excludes_draft_placements():
    data = attach(tiny(), "use", rich_claim())
    picture(data)["items"][0]["status"] = "draft"
    # Document-wide diagnosis still reports the claim...
    assert len(producers.required_diagnostics(data)) == 1
    # ...but a scoped output request never asks for draft content.
    assert producers.scoped_diagnostics(
        data, producers.OutputRequest(
            placements=("C0/picture/u1",))) == ()
    assert producers.scoped_diagnostics(
        data, producers.OutputRequest()) == ()


def test_output_request_validation_and_echo():
    req = producers.OutputRequest(
        placements=["C0/picture/u1"], families=["picture"], alpha=True,
        audio=False, access="sequence", proxy_policy="never")
    assert req.to_dict() == {
        "placements": ["C0/picture/u1"],
        "families": ["picture"],
        "alpha": True,
        "audio": False,
        "access": "sequence",
        "proxy_policy": "never",
    }
    for kwargs in ({"access": "random"}, {"families": ("video",)},
                   {"alpha": "yes"}, {"proxy_policy": "sometimes"},
                   {"placements": "C0/picture/u1"}):
        with pytest.raises(producers.ProducerCapabilityError) as caught:
            producers.OutputRequest(**kwargs)
        assert caught.value.code == "INVALID_RANGE"


def test_diagnose_dict_shape():
    data = attach(tiny(), "use2", rich_claim())
    result = producers.diagnose(
        data, producers.OutputRequest(placements=("C0/picture/u2",)))
    assert result["valid"] is False
    assert result["request"] == {"placements": ["C0/picture/u2"]}
    assert result["diagnostics"][0]["code"] == "UNSUPPORTED_PRODUCER"
    assert "output:sequence@1" in result["requirements"]
    clean = producers.diagnose(tiny())
    assert clean == {"valid": True, "diagnostics": [],
                     "requirements": [], "request": None}


# ---------------------------------------------------------------------------
# No execution by parse / format / validate / inspect / render; no installs
# ---------------------------------------------------------------------------

def test_open_format_validate_inspect_render_never_invoke_a_producer(
        tmp_path, monkeypatch):
    sentinel = tmp_path / "invoked.txt"
    mock = MockProducer(sentinel)
    invoke_calls = []

    def counting_invoke(*args, **kwargs):
        invoke_calls.append((args, kwargs))
        raise AssertionError("invoke_producer must not be called here")

    monkeypatch.setattr(producers, "invoke_producer", counting_invoke)
    real_claim_check = producers.claim_diagnostics
    check_calls = []

    def counting_claim_check(*args, **kwargs):
        check_calls.append(args)
        return real_claim_check(*args, **kwargs)

    monkeypatch.setattr(producers, "claim_diagnostics", counting_claim_check)

    data = attach(tiny(), "use2", rich_claim())
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    before = inventory(tmp_path)

    parsed = producers.load_document(doc)
    result = validate_document(parsed)
    assert [d["code"] for d in result.capability_diagnostics] == [
        "UNSUPPORTED_PRODUCER"]
    assert '"vendor.producer"' in format_document(parsed)
    assert outline(doc)["counts"]["placements"] == 3
    assert len(uses(doc, name="Café")["matches"]) == 2
    framed = at_frame(doc, 72)
    assert {c["placement"] for c in framed["contributors"]} == {
        "C0/picture/u2", "C0/music/score"}
    # Opening, formatting, validating, and inspecting installed and
    # wrote nothing beyond the document the test itself wrote.
    assert inventory(tmp_path) == before

    # Rendering consults the shared check and refuses the required
    # claim before writing output; still nothing is invoked.
    render_root = tmp_path / "render"
    render_root.mkdir()
    render_doc = write_renderable(
        render_root,
        mutate=lambda raw: attach(raw, "use2", rich_claim()))
    render_before = inventory(render_root)
    out = render_root / "out"
    with pytest.raises(RenderError) as caught:
        render_document(render_doc, out)
    assert caught.value.code == "UNSUPPORTED_PRODUCER"
    assert inventory(render_root) == render_before

    # A clean slice render succeeds, again without any invocation.
    clean_root = tmp_path / "clean"
    clean_root.mkdir()
    clean_doc = write_renderable(clean_root)
    clean_out = clean_root / "out"
    render_document(clean_doc, clean_out, (0, 2))
    assert (clean_out / "frame_000000.ppm").is_file()
    assert (clean_out / "audio.wav").is_file()
    assert sorted(p.name for p in clean_out.iterdir()) == [
        "audio.wav", "frame_000000.ppm", "frame_000001.ppm"]

    assert invoke_calls == []
    assert mock.calls == []
    assert not sentinel.exists()
    assert check_calls  # validation and rendering used the shared check


def test_denied_execution_is_refused_without_side_effects(tmp_path):
    sentinel = tmp_path / "invoked.txt"
    mock = MockProducer(sentinel)
    claim = rich_claim()
    calls = [
        lambda: producers.invoke_producer(claim),
        lambda: producers.invoke_producer(
            claim, producers.OutputRequest(), executor=mock),
        lambda: producers.invoke_producer(
            claim, executor=mock, admission=object()),
        lambda: producers.invoke_producer(None, executor=mock),
        lambda: producers.invoke_producer("vendor.example/render",
                                          executor=mock),
    ]
    for call in calls:
        with pytest.raises(producers.ProducerExecutionDenied) as caught:
            call()
        assert caught.value.code == "EXECUTION_DENIED"
        diag = caught.value.diagnostic
        assert diag["stage"] == "operation"
        assert diag["remedy"] == "admit explicitly or do not invoke"
    assert mock.calls == []
    assert not sentinel.exists()
    assert inventory(tmp_path) == []
    # The diagnostic names the refused producer when the claim carries one.
    with pytest.raises(producers.ProducerExecutionDenied) as caught:
        producers.invoke_producer(claim, executor=mock)
    assert caught.value.diagnostic["actual"] == "vendor.example/render"
    assert mock.calls == []


def test_unsupported_required_output_cannot_pass_as_complete_render(tmp_path):
    doc = write_renderable(
        tmp_path, mutate=lambda raw: attach(raw, "use2", rich_claim()))
    data = json.loads(doc.read_text(encoding="utf-8"))
    assert not validate_document(data).valid
    out = tmp_path / "complete-out"
    with pytest.raises(RenderError) as caught:
        render_document(doc, out)
    assert caught.value.code == "UNSUPPORTED_PRODUCER"
    assert not out.exists()
    # The scoped check explains the refusal: u2 is affected, u1 is not,
    # and the renderer agrees by rendering the unaffected slice.
    assert producers.scoped_diagnostics(
        data, producers.OutputRequest(
            placements=("C0/picture/u1",))) == ()
    assert len(producers.scoped_diagnostics(
        data, producers.OutputRequest(
            placements=("C0/picture/u2",)))) == 1
    slice_out = tmp_path / "slice-out"
    render_document(doc, slice_out, (0, 2))
    assert (slice_out / "frame_000000.ppm").is_file()


# ---------------------------------------------------------------------------
# Inspection stays available; CLI; strict loading; no interchange logic
# ---------------------------------------------------------------------------

def test_inspection_stays_available_with_required_claim(tmp_path, capsys):
    data = attach(tiny(), "use2", rich_claim())
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert outline(doc)["counts"]["placements"] == 3
    framed = at_frame(doc, 72)
    by_placement = {c["placement"]: c for c in framed["contributors"]}
    assert by_placement["C0/picture/u2"]["source_index"] == 24
    assert by_placement["C0/music/score"]["source_index"] == 144000
    matched = uses(doc, name="Café")
    assert [m["placement"] for m in matched["matches"]] == [
        "C0/picture/u1", "C0/picture/u2"]
    assert inspect_main([str(doc), "--at", "72", "--json"]) == 0
    cli = json.loads(capsys.readouterr().out)
    assert {c["placement"] for c in cli["contributors"]} == {
        "C0/picture/u2", "C0/music/score"}


def test_producers_cli(tmp_path, capsys):
    data = attach(tiny(), "use2", rich_claim())
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert producers.main([str(doc), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is False
    assert payload["diagnostics"][0]["code"] == "UNSUPPORTED_PRODUCER"
    assert payload["diagnostics"][0]["path"] == (
        "film/tracks[0]/items[1]/extensions/vendor.producer")
    assert "producer:vendor.example/render" in payload["requirements"]
    assert producers.main(
        [str(doc), "--json", "--placement", "C0/picture/u1"]) == 0
    scoped = json.loads(capsys.readouterr().out)
    assert scoped["valid"] is True
    assert scoped["request"] == {"placements": ["C0/picture/u1"]}
    assert producers.main([str(doc)]) == 1
    assert "UNSUPPORTED_PRODUCER" in capsys.readouterr().out
    assert producers.main(["--capabilities", "--json"]) == 0
    caps = json.loads(capsys.readouterr().out)
    assert caps["admitted_producers"] == []
    assert caps["proxy_policies"] == [
        "never", "declared-only", "allow-substitution"]


def test_strict_loading_reused_and_no_interchange_logic(tmp_path):
    from open_timeline.inspect import InspectionError

    source = (ROOT / "open_timeline" / "producers.py").read_text(
        encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "opentimelineio" not in imported
    assert "otio" not in imported
    for token in ("OTIO_SCHEMA", "media_references",
                  "active_media_reference_key", "metadata.p",
                  "SerializableCollection"):
        assert token not in source

    duplicate = tmp_path / "dup.json"
    duplicate.write_text('{"a": 1, "a": 2}', encoding="utf-8")
    with pytest.raises(InspectionError) as caught:
        producers.load_document(duplicate)
    assert caught.value.code == "INVALID_SCHEMA"

    nonfinite = tmp_path / "nan.json"
    nonfinite.write_text('{"a": NaN}', encoding="utf-8")
    with pytest.raises(InspectionError) as caught:
        producers.load_document(nonfinite)
    assert caught.value.code == "INVALID_SCHEMA"

    profile = tmp_path / "doc.otio"
    profile.write_text("{}", encoding="utf-8")
    with pytest.raises(InspectionError) as caught:
        producers.load_document(profile)
    assert caught.value.code == "INVALID_SCHEMA"

    decoded = {"film": {"extensions": {
        KEY: {"required": True, "x": float("nan")}}}}
    with pytest.raises(producers.ProducerCapabilityError) as caught:
        producers.required_diagnostics(decoded)
    assert caught.value.code == "INVALID_SCHEMA"
