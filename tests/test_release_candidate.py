"""Release-candidate tests (OCD-11c): deterministic build and replay.

The candidate is built once (module scope) from the repository root
into a temporary directory; the checked-in ``release/`` output is
never read or written here. Expectations -- frozen versions, platform
rows, limitation items, corpus digests -- are derived from the
documents and code under test, not copied from the manifest. The
replay test uses the tool's quick subset (system interpreter, no
fresh venv, no full suite); the full replay runs from
``tools/replay_release.py`` on the hosted clean host. No network.
"""

import os
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline import identity  # noqa: E402


def _load_tool(name):
    path = ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


build_release = _load_tool("build_release")
replay_release = _load_tool("replay_release")


def _head():
    """HEAD sha, or None outside a git checkout (e.g. extracted archive)."""
    proc = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


@pytest.fixture(scope="module")
def candidate(tmp_path_factory):
    # Rebuilding needs a git checkout to check the candidate commit
    # against HEAD. In an extracted candidate archive there is no
    # .git, so these tests skip (recorded, never passed) there; the
    # hosted CI checkout and the replay hash checks cover that path.
    if _head() is None:
        pytest.skip("release candidate build requires a git checkout")
    out = tmp_path_factory.mktemp("release-candidate") / "release"
    manifest = build_release.build_candidate(ROOT, out, _head())
    archive = out / manifest["archive"]["name"]
    return {"out": out, "manifest": manifest, "archive": archive,
            "manifest_path": out / "MANIFEST.json"}


def test_deterministic_rebuild_byte_identical(candidate, tmp_path):
    again = tmp_path / "again"
    manifest2 = build_release.build_candidate(ROOT, again, _head())
    archive2 = again / manifest2["archive"]["name"]
    assert archive2.read_bytes() == candidate["archive"].read_bytes()
    assert (again / "MANIFEST.json").read_bytes() == \
        candidate["manifest_path"].read_bytes()
    assert manifest2["archive"]["sha256"] == \
        hashlib.sha256(archive2.read_bytes()).hexdigest()


def test_build_refuses_wrong_commit(tmp_path):
    if _head() is None:
        pytest.skip("release candidate build requires a git checkout")
    with pytest.raises(RuntimeError, match="candidate commit"):
        build_release.build_candidate(ROOT, tmp_path / "out", "0" * 40)


def test_manifest_no_pycache_or_pyc(candidate):
    paths = [entry["path"] for entry in candidate["manifest"]["files"]]
    assert paths == sorted(paths)
    for rel in paths:
        assert "__pycache__" not in Path(rel).parts, rel
        assert not rel.endswith(".pyc"), rel
        assert ".git/" not in rel, rel
    with tarfile.open(candidate["archive"], "r:gz") as tar:
        names = tar.getnames()
    assert names == sorted(names)
    assert all("__pycache__" not in n and not n.endswith(".pyc") for n in names)


def test_manifest_frozen_versions_and_corpus(candidate):
    manifest = candidate["manifest"]
    assert manifest["unpublished"] is True
    assert manifest["candidate_commit"] == _head()
    assert manifest["schema_version"] == identity.SCHEMA_VERSION
    assert manifest["profile_id"] == identity.PROFILE_ID
    assert manifest["otio_version"] == identity.OTIO_VERSION
    cafe_manifest = json.loads(
        (ROOT / "corpus/cafe/manifest.json").read_text(encoding="utf-8"))
    expected_media = sorted(
        (case["id"], entry["path"], entry["digest"])
        for case in cafe_manifest["cases"] for entry in case["media"])
    groups = {g["corpus"]: g for g in manifest["corpus_media"]}
    actual_media = sorted(
        (m["case"], m["path"], m["digest"]) for m in groups["cafe"]["media"])
    assert actual_media == expected_media


def test_manifest_limitations_and_platforms_match_docs(candidate):
    manifest = candidate["manifest"]
    compat = (ROOT / "docs/COMPATIBILITY.md").read_text(encoding="utf-8")
    limitations = build_release.parse_limitations(compat)
    assert manifest["open_limitations"] == limitations
    assert len(limitations) == 13  # items (a)-(l) plus UF-6
    assert limitations[0].startswith("(a) ")
    assert limitations[-1].startswith("UF-6 ")
    release = (ROOT / "docs/RELEASE-CHECKLIST.md").read_text(encoding="utf-8")
    assert manifest["supported_platforms"] == \
        build_release.parse_platform_claims(release)
    assert manifest["supported_platforms"]  # copied rows, no new claims


def test_pyproject_metadata(candidate):
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    assert project["name"] == "open-timeline"
    assert project["version"] == "0.0.0.dev0"
    assert project["requires-python"] == ">=3.12"
    assert project["dependencies"] == []
    assert project["license"]["text"] == "Apache-2.0"
    assert "scripts" not in project  # console-free: python -m open_timeline.*
    assert candidate["manifest"]["version"] == project["version"]


def test_hash_verification_catches_tampered_file_and_archive(candidate, tmp_path):
    manifest = candidate["manifest"]
    assert replay_release.verify_archive_hash(manifest, candidate["archive"]) == []
    src = tmp_path / "src"
    replay_release.extract_archive(candidate["archive"], src)
    assert replay_release.verify_extracted(manifest, src) == []

    victim = src / "open_timeline/render.py"
    data = bytearray(victim.read_bytes())
    data[0] ^= 0xFF
    victim.write_bytes(bytes(data))
    errors = replay_release.verify_extracted(manifest, src)
    assert any("open_timeline/render.py" in e and "sha256" in e for e in errors), errors

    tampered = tmp_path / "tampered.tar.gz"
    blob = bytearray(candidate["archive"].read_bytes())
    blob[len(blob) // 2] ^= 0xFF
    tampered.write_bytes(bytes(blob))
    errors = replay_release.verify_archive_hash(manifest, tampered)
    assert errors and "archive sha256 mismatch" in errors[0]


def test_replay_quick_runs_documented_subset(candidate, tmp_path):
    result = replay_release.run_replay(
        candidate["archive"], candidate["manifest_path"],
        tmp_path / "replay-work", quick=True)
    assert result["hash_status"] == "pass", result["hash_errors"]
    assert result["ok"] is True, [
        (c["name"], c["status"], c["detail"]) for c in result["commands"]]
    by_name = {c["name"]: c for c in result["commands"]}
    assert by_name["python3 -m open_timeline.corpus corpus/cafe/manifest.json"]["status"] == "pass"
    assert by_name["python3 -m pytest -q tests/test_support_policy.py"]["status"] == "pass"
    assert by_name["renderable render (examples/renderable/README.md)"]["status"] == "pass"
    assert by_name["otio_profile round-trip identity"]["status"] == "pass"
    # Missing optional tools are recorded skips, never passes.
    for name, entry in by_name.items():
        if entry["status"] == "skip":
            assert "node" in name or "opentimelineio" in name or "git" in name, name
    if shutil.which("node") is None:
        assert by_name["node --version"]["status"] == "skip"
    probe = by_name["opentimelineio version probe"]
    if probe["status"] == "pass":
        assert probe["stdout_tail"].strip() == identity.OTIO_VERSION


def test_replay_relative_work_dir_is_resolved(candidate, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = replay_release.run_replay(
        candidate["archive"], candidate["manifest_path"],
        "relative-work", quick=True)
    assert os.path.isabs(result["work_dir"]), result["work_dir"]
    assert result["ok"] is True
