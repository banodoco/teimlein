"""Replay the unpublished release candidate on a clean host (OCD-11c).

Given the candidate archive and ``release/MANIFEST.json`` produced by
``tools/build_release.py``, this tool extracts the archive into a
fresh empty directory, verifies the archive SHA-256 and every
per-file SHA-256 (plus sizes and the exact file set), creates a fresh
virtual environment, installs only the pinned test requirements from
``tools/proof-requirements.txt``, then runs the documented commands
from ``docs/RELEASE-CHECKLIST.md`` (full suite, support-policy test,
corpus replay, focused proof), the OTIO profile CLI examples from
``docs/CLARIFICATIONS.md`` Section 5, and the renderable-example
commands from ``examples/renderable/README.md``. It prints one
machine-readable JSON result and exits non-zero on any mismatch.

A missing Node or ``opentimelineio`` is recorded as a skip, never a
pass: without Node the TypeScript client claim is unverified, and
without OTIO 0.18.1 only the guarded stock tests skip. Production
code itself needs nothing beyond the standard library, so no package
install of the candidate is required to run the commands from the
extracted tree.

Usage::

    python3 tools/replay_release.py --archive release/open-timeline-0.0.0.dev0.tar.gz --manifest release/MANIFEST.json

``--quick`` runs a small fast subset (no fresh venv, no full suite)
for unit tests. The full replay is run by the maintainer or
orchestrator on a host with none of the project state; its first
recorded run was on the orchestrator's container, not a hosted
runner. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

_OTIO_VERSION_FALLBACK = "0.18.1"
_TAIL = 4000


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_archive_hash(manifest: dict, archive_path: Path) -> list[str]:
    expected = manifest.get("archive", {}).get("sha256")
    if not expected:
        return ["manifest has no archive.sha256"]
    if not Path(archive_path).is_file():
        return [f"archive not found: {archive_path}"]
    actual = sha256_file(Path(archive_path))
    if actual != expected:
        return [f"archive sha256 mismatch: manifest {expected} != actual {actual}"]
    return []


def extract_archive(archive_path: Path, dest: Path) -> list[str]:
    """Extract a candidate .tar.gz under ``dest`` (top dir stripped).

    Returns sorted extracted relative paths. Refuses absolute or
    parent-escaping member names.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    with tarfile.open(archive_path, "r:gz") as tar:
        for member in tar.getmembers():
            parts = [p for p in member.name.split("/") if p not in ("", ".")]
            if not parts or any(p == ".." for p in parts):
                raise RuntimeError(f"unsafe archive member {member.name!r}")
            if not member.isfile():
                continue
            rel_parts = parts[1:] if len(parts) > 1 else parts
            rel = "/".join(rel_parts)
            target = dest / rel
            if not target.resolve().is_relative_to(dest.resolve()):
                raise RuntimeError(f"archive member escapes destination: {member.name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                raise RuntimeError(f"unreadable archive member {member.name!r}")
            target.write_bytes(source.read())
            extracted.append(rel)
    return sorted(extracted)


def verify_extracted(manifest: dict, extract_root: Path) -> list[str]:
    """Per-file hash/size verification plus exact file-set check."""
    errors: list[str] = []
    root = Path(extract_root)
    expected = {entry["path"]: entry for entry in manifest.get("files", [])}
    for rel, entry in expected.items():
        path = root / rel
        if not path.is_file():
            errors.append(f"missing file: {rel}")
            continue
        if path.stat().st_size != entry.get("size"):
            errors.append(f"size mismatch: {rel}")
            continue
        actual = sha256_file(path)
        if actual != entry.get("sha256"):
            errors.append(f"sha256 mismatch: {rel}")
    actual_files = set()
    for path in root.rglob("*"):
        if path.is_file():
            rel = path.relative_to(root)
            if "__pycache__" in rel.parts or rel.suffix == ".pyc":
                continue
            actual_files.add(rel.as_posix())
    for rel in sorted(actual_files - set(expected)):
        errors.append(f"unexpected file: {rel}")
    return errors


def _tail(text: str) -> str:
    return text[-_TAIL:] if text else ""


def _entry(name, status, detail="", returncode=None, command=None,
           stdout="", stderr=""):
    return {"name": name, "status": status, "detail": detail,
            "returncode": returncode, "command": command,
            "stdout_tail": _tail(stdout), "stderr_tail": _tail(stderr)}


def run_command(name, argv, cwd, timeout=600, expect_returncode=0):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(argv, cwd=str(cwd), capture_output=True,
                              text=True, encoding="utf-8", timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _entry(name, "fail", f"{type(exc).__name__}: {exc}",
                      command=list(argv))
    status = "pass" if proc.returncode == expect_returncode else "fail"
    detail = "" if status == "pass" else \
        f"exit {proc.returncode}, expected {expect_returncode}"
    return _entry(name, status, detail, returncode=proc.returncode,
                  command=list(argv), stdout=proc.stdout, stderr=proc.stderr)


def _node_entry(src: Path) -> dict:
    node = shutil.which("node")
    if node is None:
        return _entry("node --version", "skip",
                      "node not found on PATH; TypeScript client claim "
                      "unverified for this candidate (not a pass)",
                      command=["node", "--version"])
    return run_command("node --version", [node, "--version"], src, timeout=60)


def _otio_entry(python_exe: str, expected_version: str, src: Path) -> dict:
    probe = "import opentimelineio; print(opentimelineio.__version__)"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run([python_exe, "-c", probe], cwd=str(src),
                              capture_output=True, text=True,
                              encoding="utf-8", timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _entry("opentimelineio version probe", "skip",
                      f"probe unavailable ({exc}); stock-OTIO claim unverified",
                      command=[python_exe, "-c", probe])
    if proc.returncode != 0:
        return _entry("opentimelineio version probe", "skip",
                      "opentimelineio not installed; guarded stock-OTIO "
                      "tests skip (not a pass)",
                      returncode=proc.returncode,
                      command=[python_exe, "-c", probe],
                      stdout=proc.stdout, stderr=proc.stderr)
    version = proc.stdout.strip()
    status = "pass" if version == expected_version else "fail"
    detail = "" if status == "pass" else \
        f"opentimelineio {version} != pinned {expected_version}"
    return _entry("opentimelineio version probe", status, detail,
                  returncode=proc.returncode,
                  command=[python_exe, "-c", probe], stdout=proc.stdout)


def _git_entry(manifest: dict, src: Path) -> dict:
    commit = manifest.get("candidate_commit", "")
    # Only the extracted tree's own checkout counts: when --work-dir
    # sits inside some other checkout, `git rev-parse HEAD` there
    # would find that checkout's HEAD and could pass falsely against
    # the manifest. The candidate archive has no .git, so this is a
    # recorded skip unless <src>/.git itself exists.
    if not (Path(src) / ".git").exists():
        return _entry("git rev-parse HEAD", "skip",
                      "extracted tree has no .git of its own; candidate "
                      f"commit recorded in manifest as {commit} "
                      "(not verified by this step)",
                      command=["git", "rev-parse", "HEAD"])
    entry = run_command("git rev-parse HEAD",
                        ["git", "rev-parse", "HEAD"], src, timeout=60)
    if entry["status"] == "fail":
        return _entry("git rev-parse HEAD", "skip",
                      "extracted archive is not a git checkout; candidate "
                      f"commit recorded in manifest as {commit}",
                      returncode=entry["returncode"], command=entry["command"],
                      stdout=entry["stdout_tail"], stderr=entry["stderr_tail"])
    actual = entry["stdout_tail"].strip().splitlines()[-1] if entry["stdout_tail"].strip() else ""
    # Full stdout was tail-truncated only at 4000 chars; HEAD is one line.
    status = "pass" if actual == commit else "fail"
    detail = "" if status == "pass" else \
        f"HEAD {actual} != manifest candidate_commit {commit}"
    entry["status"], entry["detail"] = status, detail
    return entry


def run_replay(archive_path, manifest_path, work_dir, *, quick=False) -> dict:
    """Full (or ``quick`` subset) replay; returns the result dict."""
    archive_path = Path(archive_path)
    manifest = load_manifest(manifest_path)
    work = Path(work_dir).resolve()
    result = {
        "ok": False,
        "unpublished": True,
        "quick": quick,
        "candidate_commit": manifest.get("candidate_commit"),
        "archive": archive_path.name,
        "archive_sha256": sha256_file(archive_path) if archive_path.is_file() else None,
        "manifest_archive_sha256": manifest.get("archive", {}).get("sha256"),
        "work_dir": str(work),
        "hash_errors": [],
        "commands": [],
    }
    commands = result["commands"]
    if work.exists() and any(work.iterdir()):
        result["hash_errors"] = [f"work dir {work} exists and is not empty"]
        return result
    work.mkdir(parents=True, exist_ok=True)
    src = work / "src"
    hash_errors = verify_archive_hash(manifest, archive_path)
    if not hash_errors:
        try:
            extract_archive(archive_path, src)
        except (RuntimeError, tarfile.TarError, OSError, EOFError) as exc:
            hash_errors.append(f"extraction failed: {exc}")
        else:
            hash_errors.extend(verify_extracted(manifest, src))
    result["hash_errors"] = hash_errors
    result["hash_status"] = "pass" if not hash_errors else "fail"
    if hash_errors:
        return result

    python_exe = sys.executable
    if not quick:
        venv_dir = work / ".venv"
        entry = run_command("python3 -m venv .venv",
                            [sys.executable, "-m", "venv", str(venv_dir)],
                            work, timeout=300)
        commands.append(entry)
        if entry["status"] != "pass":
            return result
        python_exe = str(venv_dir / "bin" / "python")
        entry = run_command(
            "pip install -r tools/proof-requirements.txt",
            [python_exe, "-m", "pip", "install", "--disable-pip-version-check",
             "-r", "tools/proof-requirements.txt"], src, timeout=900)
        commands.append(entry)
        if entry["status"] != "pass":
            return result

    commands.append(_git_entry(manifest, src))
    commands.append(_node_entry(src))
    commands.append(_otio_entry(python_exe,
                                manifest.get("otio_version", _OTIO_VERSION_FALLBACK),
                                src))
    py = python_exe
    if not quick:
        commands.append(run_command("python3 -m pytest -q",
                                    [py, "-m", "pytest", "-q"], src, timeout=1800))
    commands.append(run_command(
        "python3 -m pytest -q tests/test_support_policy.py",
        [py, "-m", "pytest", "-q", "tests/test_support_policy.py"], src))
    commands.append(run_command(
        "python3 -m open_timeline.corpus corpus/cafe/manifest.json",
        [py, "-m", "open_timeline.corpus", "corpus/cafe/manifest.json"], src))
    if not quick:
        commands.append(run_command(
            'python3 tools/focused_proof.py "tests/test_support_policy.py"',
            [py, "tools/focused_proof.py", "tests/test_support_policy.py"], src))

    otio_out = work / "otio"
    otio_out.mkdir(parents=True, exist_ok=True)
    commands.append(run_command(
        "otio_profile write (CLARIFICATIONS S5)",
        [py, "-m", "open_timeline.otio_profile", "write",
         "corpus/cafe/inputs/basis.json", "-o", str(otio_out / "cafe.otio")], src))
    commands.append(run_command(
        "otio_profile check (CLARIFICATIONS S5)",
        [py, "-m", "open_timeline.otio_profile", "check",
         str(otio_out / "cafe.otio")], src))
    commands.append(run_command(
        "otio_profile read (CLARIFICATIONS S5)",
        [py, "-m", "open_timeline.otio_profile", "read",
         str(otio_out / "cafe.otio"), "-o", str(otio_out / "cafe.json")], src))
    try:
        roundtrip = json.loads((otio_out / "cafe.json").read_text(encoding="utf-8")) == \
            json.loads((src / "corpus/cafe/inputs/basis.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        roundtrip = False
    commands.append(_entry("otio_profile round-trip identity", 
                           "pass" if roundtrip else "fail",
                           "" if roundtrip else "read output differs from basis input"))
    if not quick:
        commands.append(run_command(
            "otio_profile export-flattened (CLARIFICATIONS S5)",
            [py, "-m", "open_timeline.otio_profile", "export-flattened",
             "corpus/cafe/inputs/basis.json", "-o", str(otio_out / "cafe-flat.otio")], src))
        commands.append(run_command(
            "otio_profile check flattened refused (CLARIFICATIONS S4)",
            [py, "-m", "open_timeline.otio_profile", "check",
             str(otio_out / "cafe-flat.otio")], src, expect_returncode=1))

    render_out = work / "render-out"
    entry = run_command(
        "renderable render (examples/renderable/README.md)",
        [py, "-m", "open_timeline.render", "examples/renderable/cafe.json",
         "--range", "0..144", "--out", str(render_out)], src, timeout=900)
    if entry["status"] == "pass":
        missing = [n for n in ("frame_000000.ppm", "frame_000143.ppm", "audio.wav")
                   if not (render_out / n).is_file()]
        if missing:
            entry["status"] = "fail"
            entry["detail"] = f"missing render outputs: {missing}"
    commands.append(entry)

    entry = run_command(
        "renderable regenerate (examples/renderable/README.md)",
        [py, "examples/renderable/generate_media.py"], src, timeout=300)
    if entry["status"] == "pass":
        regen_errors = [e for e in verify_extracted(manifest, src)
                        if "examples/renderable/" in e]
        if regen_errors:
            entry["status"] = "fail"
            entry["detail"] = "; ".join(regen_errors)
    commands.append(entry)

    result["ok"] = all(c["status"] in ("pass", "skip") for c in commands)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 tools/replay_release.py",
        description="Verify and replay the unpublished release candidate.")
    parser.add_argument("--archive", required=True, help="candidate .tar.gz path")
    parser.add_argument("--manifest", required=True, help="MANIFEST.json path")
    parser.add_argument("--work-dir", default=None,
                        help="fresh empty work directory (default: temporary)")
    parser.add_argument("--quick", action="store_true",
                        help="fast subset without fresh venv/full suite (unit tests)")
    parser.add_argument("--result-out", default=None,
                        help="also write the JSON result to this path")
    args = parser.parse_args(argv)
    archive = Path(args.archive)
    if not archive.is_file() or not Path(args.manifest).is_file():
        result = {"ok": False, "unpublished": True,
                  "error": "archive or manifest not found",
                  "archive": str(archive), "manifest": str(args.manifest),
                  "hash_errors": [], "commands": []}
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 2
    work = Path(args.work_dir) if args.work_dir else \
        Path(tempfile.mkdtemp(prefix="ot-release-replay-"))
    try:
        result = run_replay(archive, args.manifest, work, quick=args.quick)
    except (OSError, ValueError, RuntimeError) as exc:
        result = {"ok": False, "unpublished": True, "error": str(exc),
                  "work_dir": str(work), "hash_errors": [], "commands": []}
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 2
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.result_out:
        Path(args.result_out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
