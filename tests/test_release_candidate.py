"""Release-candidate tests (OCD-11c): deterministic build and replay.

The candidate is built once (module scope) from a committed copy of
the repository root (see the ``committed`` fixture) into a temporary
directory; the checked-in ``release/`` output is never read or
written here. Expectations -- frozen versions, platform rows,
limitation items, corpus digests -- are derived from the documents
and code under test, not copied from the manifest. The replay test
uses the tool's quick subset (system interpreter, no fresh venv, no
full suite); the full replay is run by the maintainer or
orchestrator from ``tools/replay_release.py`` on a host with none of
the project state — its first recorded run was on the orchestrator's
container, not a hosted runner. No network.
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


def _head(root=ROOT):
    """HEAD sha under ``root``, or None outside a git checkout."""
    proc = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _git_env():
    return dict(os.environ,
                GIT_AUTHOR_DATE="2000-01-01T00:00:00Z",
                GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")


def _init_git_repo(path):
    """Init a git repo at ``path``, commit everything, return HEAD."""
    def git(*args):
        subprocess.run(["git", "-C", str(path), *args], check=True,
                       capture_output=True, text=True, encoding="utf-8",
                       env=_git_env())
    git("init", "-q")
    git("config", "user.email", "release-copy@example.invalid")
    git("config", "user.name", "Release Copy")
    git("add", "-A")
    git("commit", "-q", "-m", "committed copy")
    return _head(path)


@pytest.fixture(scope="module")
def committed(tmp_path_factory):
    # The builder takes its bytes from the candidate commit, so the
    # fixture commits a copy of this tree and builds from that
    # checkout: the manifest then describes exactly the copy's
    # documents and code, whatever the state of the working tree
    # under test. Outside a git checkout (an extracted archive with
    # no .git of its own and no parent checkout) there is no HEAD
    # to commit against, so these tests skip (recorded, never
    # passed); the replay hash checks cover that path.
    if _head() is None:
        pytest.skip("release candidate build requires a git checkout")
    copy_root = tmp_path_factory.mktemp("committed-copy") / "tree"
    shutil.copytree(
        ROOT, copy_root,
        ignore=shutil.ignore_patterns(
            ".git", "release", "__pycache__", ".pytest_cache", "*.pyc"))
    head = _init_git_repo(copy_root)
    return {"root": copy_root, "head": head}


@pytest.fixture(scope="module")
def candidate(committed, tmp_path_factory):
    out = tmp_path_factory.mktemp("release-candidate") / "release"
    manifest = build_release.build_candidate(
        committed["root"], out, committed["head"])
    archive = out / manifest["archive"]["name"]
    return {"out": out, "manifest": manifest, "archive": archive,
            "manifest_path": out / "MANIFEST.json",
            "copy": committed["root"], "head": committed["head"]}


def test_deterministic_rebuild_byte_identical(candidate, tmp_path):
    again = tmp_path / "again"
    manifest2 = build_release.build_candidate(
        candidate["copy"], again, candidate["head"])
    archive2 = again / manifest2["archive"]["name"]
    assert archive2.read_bytes() == candidate["archive"].read_bytes()
    assert (again / "MANIFEST.json").read_bytes() == \
        candidate["manifest_path"].read_bytes()
    assert manifest2["archive"]["sha256"] == \
        hashlib.sha256(archive2.read_bytes()).hexdigest()


def test_build_refuses_wrong_commit(committed, tmp_path):
    with pytest.raises(RuntimeError, match="candidate commit"):
        build_release.build_candidate(
            committed["root"], tmp_path / "out", "0" * 40)


def test_cli_refuses_wrong_commit(committed, tmp_path, capsys):
    rc = build_release.main([
        "--commit", "0" * 40, "--root", str(committed["root"]),
        "--out-dir", str(tmp_path / "cli-out")])
    assert rc == 2
    assert "candidate commit" in capsys.readouterr().err
    assert not (tmp_path / "cli-out").exists()


def _committed_bytes(copy_root, rel):
    proc = subprocess.run(
        ["git", "-C", str(copy_root), "show", f"HEAD:{rel}"],
        check=True, capture_output=True)
    return proc.stdout


def _archive_member_bytes(archive, rel):
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.getmember(
            f"open-timeline-0.0.0.dev0/{rel}")
        return tar.extractfile(member).read()


def test_modified_tracked_file_uses_committed_bytes(candidate, tmp_path):
    # Chosen behaviour (docs/RELEASE-CANDIDATE.md, Build): bytes are
    # taken from the commit, so a modified tracked file contributes
    # its committed bytes and the archive is unchanged.
    copy_root, rel = candidate["copy"], "examples/tiny.json"
    committed = _committed_bytes(copy_root, rel)
    victim = copy_root / rel
    original = victim.read_bytes()
    assert original == committed
    victim.write_bytes(b"corrupted working-tree bytes\n")
    try:
        out = tmp_path / "out"
        manifest = build_release.build_candidate(
            copy_root, out, candidate["head"])
        entry = next(e for e in manifest["files"] if e["path"] == rel)
        assert entry["sha256"] == hashlib.sha256(committed).hexdigest()
        assert entry["size"] == len(committed)
        assert _archive_member_bytes(
            out / manifest["archive"]["name"], rel) == committed
        assert manifest["archive"]["sha256"] == \
            candidate["manifest"]["archive"]["sha256"]
    finally:
        victim.write_bytes(original)


def test_untracked_file_under_examples_is_excluded(candidate, tmp_path):
    # Chosen behaviour: the include set comes from the commit tree,
    # so an untracked file under examples/ never enters the archive.
    copy_root = candidate["copy"]
    extra = copy_root / "examples" / "zz-untracked-probe.json"
    extra.write_bytes(b"{}\n")
    try:
        out = tmp_path / "out"
        manifest = build_release.build_candidate(
            copy_root, out, candidate["head"])
        assert "examples/zz-untracked-probe.json" not in \
            [e["path"] for e in manifest["files"]]
        assert manifest["archive"]["sha256"] == \
            candidate["manifest"]["archive"]["sha256"]
    finally:
        extra.unlink()


def test_deleted_tracked_file_uses_committed_bytes(candidate, tmp_path):
    copy_root, rel = candidate["copy"], "examples/tiny.json"
    committed = _committed_bytes(copy_root, rel)
    victim = copy_root / rel
    original = victim.read_bytes()
    victim.unlink()
    try:
        out = tmp_path / "out"
        manifest = build_release.build_candidate(
            copy_root, out, candidate["head"])
        entry = next(e for e in manifest["files"] if e["path"] == rel)
        assert entry["sha256"] == hashlib.sha256(committed).hexdigest()
        assert manifest["archive"]["sha256"] == \
            candidate["manifest"]["archive"]["sha256"]
    finally:
        victim.write_bytes(original)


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
    assert manifest["candidate_commit"] == candidate["head"]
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
    assert len(limitations) == 16  # items (a)-(o) plus UF-6
    assert limitations[0].startswith("(a) ")
    assert limitations[12].startswith("UF-6 ")
    assert limitations[-3].startswith("(m) ")
    assert limitations[-2].startswith("(n) ")
    assert limitations[-1].startswith("(o) ")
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
    # All three licences are named in the pyproject licence
    # expression and in the manifest's licences field.
    licence = project["license"]
    licence_text = licence["text"] if isinstance(licence, dict) else licence
    for name in ("Apache-2.0", "CC-BY-4.0", "CC0-1.0"):
        assert name in licence_text, name
    assert data["tool"]["open-timeline"]["licences"] == \
        ["Apache-2.0", "CC-BY-4.0", "CC0-1.0"]
    assert candidate["manifest"]["licences"] == \
        ["Apache-2.0", "CC-BY-4.0", "CC0-1.0"]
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


def test_git_entry_skips_inside_another_checkout(tmp_path):
    # A work dir inside a checkout whose HEAD happens to match the
    # manifest must not pass: the step is a skip unless the extracted
    # tree itself contains .git.
    repo = tmp_path / "checkout"
    repo.mkdir()
    (repo / "file.txt").write_text("x\n", encoding="utf-8")
    head = _init_git_repo(repo)
    src = repo / "work" / "src"
    src.mkdir(parents=True)
    assert not (src / ".git").exists()
    entry = replay_release._git_entry({"candidate_commit": head}, src)
    assert entry["status"] == "skip", entry
    entry = replay_release._git_entry({"candidate_commit": "0" * 40}, src)
    assert entry["status"] == "skip", entry


def test_git_entry_verifies_only_the_trees_own_checkout(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    (repo / "file.txt").write_text("x\n", encoding="utf-8")
    head = _init_git_repo(repo)
    assert (repo / ".git").exists()
    assert replay_release._git_entry(
        {"candidate_commit": head}, repo)["status"] == "pass"
    assert replay_release._git_entry(
        {"candidate_commit": "0" * 40}, repo)["status"] == "fail"


def test_replay_relative_work_dir_is_resolved(candidate, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = replay_release.run_replay(
        candidate["archive"], candidate["manifest_path"],
        "relative-work", quick=True)
    assert os.path.isabs(result["work_dir"]), result["work_dir"]
    assert result["ok"] is True
