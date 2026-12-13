"""Build the unpublished Open Timeline release candidate (OCD-11c).

Deterministically builds an unpublished candidate archive
(``open-timeline-0.0.0.dev0.tar.gz``) from exactly the recorded
include list below and writes ``release/MANIFEST.json`` beside it.
Standard library only; no network, no registry, no tag, no upload.

Determinism: entries are sorted by path and written with a fixed
mtime (0), uid/gid 0, empty uname/gname, mode 0644 and gzip mtime 0,
so building twice from the same tree gives byte-identical archives.

Usage::

    python3 tools/build_release.py --commit "$(git rev-parse HEAD)"

The candidate commit is passed in and checked against
``git rev-parse HEAD`` in the source root; a mismatch refuses the
build. The manifest records the candidate commit, the frozen
``schema_version`` / ``profile_id`` / ``otio_version`` (read from
``open_timeline/identity.py``), the per-file SHA-256 list, the archive
SHA-256, the supported-platform claims copied verbatim from
``docs/RELEASE-CHECKLIST.md``, the open limitations copied from
``docs/COMPATIBILITY.md`` (UF-6 and items (a)-(l)), and the corpus
media digests from ``corpus/*/manifest.json``. No new platform claim
is invented here.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

PACKAGE_NAME = "open-timeline"
PACKAGE_VERSION = "0.0.0.dev0"
ARCHIVE_FORMAT = "tar.gz"
FIXED_MTIME = 0
FIXED_MODE = 0o644

# The recorded include list: exactly these files enter the candidate.
INCLUDE_PATTERNS = [
    "pyproject.toml",
    "README.md",
    "GOVERNANCE.md",
    "LICENSE.md",
    "LICENSES/*",
    "open_timeline/*.py",
    "docs/*.md",
    "spec/contract.md",
    "corpus/cafe/**",
    "corpus/winter/**",
    "examples/**",
    "tests/*.py",
    "tests/conformance/*.py",
    "tools/*.py",
    "tools/*.txt",
    "clients/**",
    "trials/consumer/*",
    # Read-only inclusion (never modified): the support-policy tests
    # cite this workflow as platform evidence, so the extracted
    # candidate tree must contain it for the full suite to replay.
    ".github/workflows/focused-proof.yml",
]

_EXCLUDED_PARTS = {"__pycache__", ".git", ".pytest_cache"}
_EXCLUDED_SUFFIXES = {".pyc"}


def _is_excluded(rel: Path) -> bool:
    return (any(part in _EXCLUDED_PARTS for part in rel.parts)
            or rel.suffix in _EXCLUDED_SUFFIXES)


def expand_include(root: Path) -> list[str]:
    """Sorted POSIX relative paths selected by INCLUDE_PATTERNS."""
    root = Path(root)
    chosen: set[str] = set()
    for pattern in INCLUDE_PATTERNS:
        if pattern.endswith("/**"):
            base = root / pattern[:-3]
            for path in sorted(base.rglob("*")):
                if path.is_file():
                    rel = path.relative_to(root)
                    if not _is_excluded(rel):
                        chosen.add(rel.as_posix())
        elif "*" in pattern:
            directory, _, name_pattern = pattern.rpartition("/")
            base = root / directory if directory else root
            for path in sorted(base.glob(name_pattern)):
                if path.is_file() and fnmatch.fnmatch(path.name, name_pattern):
                    rel = path.relative_to(root)
                    if not _is_excluded(rel):
                        chosen.add(rel.as_posix())
        else:
            path = root / pattern
            if not path.is_file():
                raise FileNotFoundError(f"include pattern {pattern!r}: no such file")
            chosen.add(pattern)
    return sorted(chosen)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_head(root: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"git rev-parse HEAD failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def _identity_constants(root: Path) -> dict:
    """Frozen version constants from open_timeline/identity.py (AST only)."""
    tree = ast.parse((root / "open_timeline" / "identity.py").read_text(encoding="utf-8"))
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in ("SCHEMA_VERSION", "PROFILE_ID", "OTIO_VERSION"):
            values[node.targets[0].id] = ast.literal_eval(node.value)
    missing = {"SCHEMA_VERSION", "PROFILE_ID", "OTIO_VERSION"} - set(values)
    if missing:
        raise RuntimeError(f"identity constants missing: {sorted(missing)}")
    return values


def _check_pyproject(root: Path) -> None:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = data.get("project", {})
    if project.get("name") != PACKAGE_NAME or project.get("version") != PACKAGE_VERSION:
        raise RuntimeError(
            f"pyproject name/version {project.get('name')!r}/{project.get('version')!r} "
            f"!= {PACKAGE_NAME!r}/{PACKAGE_VERSION!r}")
    if project.get("dependencies"):
        raise RuntimeError("pyproject runtime dependencies must be empty (stdlib only)")


def parse_platform_claims(checklist_text: str) -> list[dict]:
    """Platform table rows copied verbatim from RELEASE-CHECKLIST.md."""
    start = checklist_text.index("## Supported platforms")
    section = checklist_text[start:]
    end = section.find("\n## ", 1)
    if end >= 0:
        section = section[:end]
    rows = []
    for line in section.splitlines():
        if not line.startswith("|") or "---" in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or cells[0] == "Platform":
            continue
        rows.append({"platform": cells[0], "claim": cells[1], "evidence": cells[2]})
    if not rows:
        raise RuntimeError("no platform rows found in RELEASE-CHECKLIST.md")
    return rows


def parse_limitations(compat_text: str) -> list[str]:
    """Open limitation items ((a)-(l) and UF-6) copied from COMPATIBILITY.md."""
    start = compat_text.index("## Known limitations")
    section = compat_text[start:]
    lines = section.splitlines()[1:]
    items: list[str] = []
    current: list[str] | None = None

    def flush():
        if current is not None:
            items.append(" ".join(" ".join(current).split()))

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("- (") or stripped.startswith("- UF-"):
            flush()
            current = [stripped[2:]]
        elif current is not None:
            if stripped:
                current.append(stripped)
            else:
                flush()
                current = None
    flush()
    if not items:
        raise RuntimeError("no limitation items found in COMPATIBILITY.md")
    return items


def corpus_media_digests(root: Path) -> list[dict]:
    """Corpus media digests copied from corpus/*/manifest.json files."""
    groups = []
    for manifest_path in sorted(Path(root).glob("corpus/*/manifest.json")):
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        media = []
        for case in data.get("cases", []):
            for entry in case.get("media", []):
                media.append({"case": case.get("id"), "path": entry.get("path"),
                              "digest": entry.get("digest")})
        groups.append({
            "corpus": manifest_path.parent.name,
            "manifest": manifest_path.relative_to(root).as_posix(),
            "media": media,
        })
    return groups


def build_archive(root: Path, rel_paths: list[str], out_path: Path) -> None:
    """Write the deterministic .tar.gz candidate archive."""
    root = Path(root)
    top = f"{PACKAGE_NAME}-{PACKAGE_VERSION}"
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw,
                       compresslevel=9, mtime=FIXED_MTIME) as gz:
        with tarfile.open(fileobj=gz, mode="w",
                          format=tarfile.USTAR_FORMAT) as tar:
            for rel in rel_paths:
                data = (root / rel).read_bytes()
                info = tarfile.TarInfo(name=f"{top}/{rel}")
                info.size = len(data)
                info.mtime = FIXED_MTIME
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                info.mode = FIXED_MODE
                info.type = tarfile.REGTYPE
                tar.addfile(info, io.BytesIO(data))
    Path(out_path).write_bytes(raw.getvalue())


def build_candidate(root: Path, out_dir: Path, commit: str) -> dict:
    """Build archive + manifest under ``out_dir``; return the manifest."""
    root = Path(root).resolve()
    out_dir = Path(out_dir)
    head = git_head(root)
    if commit.strip() != head:
        raise RuntimeError(
            f"candidate commit {commit.strip()!r} != git rev-parse HEAD {head!r}")
    _check_pyproject(root)
    constants = _identity_constants(root)
    rel_paths = expand_include(root)
    if not rel_paths:
        raise RuntimeError("include list expanded to no files")
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_name = f"{PACKAGE_NAME}-{PACKAGE_VERSION}.{ARCHIVE_FORMAT}"
    archive_path = out_dir / archive_name
    build_archive(root, rel_paths, archive_path)
    files = []
    for rel in rel_paths:
        path = root / rel
        files.append({"path": rel, "sha256": sha256_file(path),
                      "size": path.stat().st_size})
    manifest = {
        "unpublished": True,
        "name": PACKAGE_NAME,
        "version": PACKAGE_VERSION,
        "candidate_commit": head,
        "schema_version": constants["SCHEMA_VERSION"],
        "profile_id": constants["PROFILE_ID"],
        "otio_version": constants["OTIO_VERSION"],
        "archive": {"name": archive_name, "format": ARCHIVE_FORMAT,
                    "sha256": sha256_file(archive_path),
                    "size": archive_path.stat().st_size},
        "include_patterns": list(INCLUDE_PATTERNS),
        "files": files,
        "supported_platforms": parse_platform_claims(
            (root / "docs" / "RELEASE-CHECKLIST.md").read_text(encoding="utf-8")),
        "open_limitations": parse_limitations(
            (root / "docs" / "COMPATIBILITY.md").read_text(encoding="utf-8")),
        "corpus_media": corpus_media_digests(root),
        "determinism": {"mtime": FIXED_MTIME, "uid": 0, "gid": 0,
                        "uname": "", "gname": "", "mode": "0644",
                        "sorted_entries": True, "gzip_mtime": FIXED_MTIME},
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (out_dir / "MANIFEST.json").write_text(text, encoding="utf-8")
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 tools/build_release.py",
        description="Build the unpublished deterministic release candidate.")
    parser.add_argument("--commit", required=True,
                        help="candidate git commit (checked against git rev-parse HEAD)")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]),
                        help="source root (default: repository root)")
    parser.add_argument("--out-dir", default=None,
                        help="output directory (default: <root>/release)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    out_dir = Path(args.out_dir) if args.out_dir else root / "release"
    try:
        manifest = build_candidate(root, out_dir, args.commit)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"build_release: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "archive": manifest["archive"]["name"],
        "archive_sha256": manifest["archive"]["sha256"],
        "manifest": "MANIFEST.json",
        "files": len(manifest["files"]),
        "candidate_commit": manifest["candidate_commit"],
        "unpublished": True,
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
