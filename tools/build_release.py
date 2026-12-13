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
build (non-zero exit). All archive bytes are taken from that commit
itself (``git ls-tree`` for the include set, ``git show`` for each
file's bytes), never from the working tree, so the manifest can
never name a commit its bytes do not come from: a modified or
deleted tracked file contributes its committed bytes, and an
untracked file never enters the archive because the include set is
computed from the commit tree. The manifest facts read from the
tree (identity constants, the pyproject check, the platform claims,
the open limitations and the corpus digests) are likewise read from
the commit's bytes. The manifest records the candidate commit, the
frozen ``schema_version`` / ``profile_id`` / ``otio_version`` (read
from ``open_timeline/identity.py``), the per-file SHA-256 list, the
archive SHA-256, the three licences, the supported-platform claims
copied verbatim from ``docs/RELEASE-CHECKLIST.md``, the open
limitations copied from ``docs/COMPATIBILITY.md`` (UF-6 and items
(a)-(o)), and the corpus media digests from
``corpus/*/manifest.json``. No new platform claim is invented here.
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
# Code (Apache-2.0), prose (CC-BY-4.0) and synthetic media (CC0-1.0);
# see LICENSE.md and LICENSES/, which ship in the candidate.
LICENCES = ["Apache-2.0", "CC-BY-4.0", "CC0-1.0"]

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


def _git_bytes(root: Path, args: list[str]) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args[:2])} failed: "
            f"{proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc.stdout


def _matches_include(rel: str) -> bool:
    """True when POSIX path ``rel`` is selected by INCLUDE_PATTERNS."""
    for pattern in INCLUDE_PATTERNS:
        if pattern.endswith("/**"):
            base = pattern[:-3]
            if rel == base or rel.startswith(base + "/"):
                return True
        elif "*" in pattern:
            directory, _, name_pattern = pattern.rpartition("/")
            parent = rel.rpartition("/")[0]
            if directory:
                if parent != directory:
                    continue
            elif parent:
                continue
            if fnmatch.fnmatchcase(Path(rel).name, name_pattern):
                return True
        elif rel == pattern:
            return True
    return False


def expand_include_from_commit(root: Path, commit: str) -> list[str]:
    """Sorted paths selected by INCLUDE_PATTERNS in ``commit``'s tree.

    The include set is computed from the commit itself (``git
    ls-tree``), never from the working tree, so untracked files are
    excluded and deleted tracked files are still included.
    """
    raw = _git_bytes(root, ["ls-tree", "-r", "-z", "--name-only", commit])
    present = [p for p in raw.decode("utf-8").split("\0") if p]
    present_set = set(present)
    for pattern in INCLUDE_PATTERNS:
        if "*" not in pattern and pattern not in present_set:
            raise RuntimeError(
                f"include pattern {pattern!r}: no such file in commit {commit}")
    return sorted(rel for rel in present
                  if _matches_include(rel) and not _is_excluded(Path(rel)))


def commit_bytes(root: Path, commit: str, rel_paths: list[str]) -> dict:
    """Bytes of each path as recorded in ``commit`` (``git show``)."""
    blobs = {}
    for rel in rel_paths:
        blobs[rel] = _git_bytes(root, ["show", f"{commit}:{rel}"])
    return blobs


def _blob_text(root: Path, rel: str, blobs) -> str:
    if blobs is not None and rel in blobs:
        return blobs[rel].decode("utf-8")
    return (Path(root) / rel).read_text(encoding="utf-8")


def _identity_constants(root: Path, blobs=None) -> dict:
    """Frozen version constants from open_timeline/identity.py (AST only)."""
    tree = ast.parse(_blob_text(root, "open_timeline/identity.py", blobs))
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


def _check_pyproject(root: Path, blobs=None) -> None:
    data = tomllib.loads(_blob_text(root, "pyproject.toml", blobs))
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
    """Open limitation items ((a)-(o) and UF-6) copied from COMPATIBILITY.md."""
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


def corpus_media_digests(root: Path, blobs=None) -> list[dict]:
    """Corpus media digests copied from corpus/*/manifest.json files.

    With ``blobs`` (the candidate commit's bytes) the manifests are
    read from there; otherwise from the working tree under ``root``.
    """
    if blobs is not None:
        rels = sorted(rel for rel in blobs
                      if len(Path(rel).parts) == 3
                      and Path(rel).parts[0] == "corpus"
                      and Path(rel).name == "manifest.json")
        texts = {rel: blobs[rel].decode("utf-8") for rel in rels}
    else:
        texts = {p.relative_to(root).as_posix():
                 p.read_text(encoding="utf-8")
                 for p in sorted(Path(root).glob("corpus/*/manifest.json"))}
        rels = sorted(texts)
    groups = []
    for rel in rels:
        data = json.loads(texts[rel])
        media = []
        for case in data.get("cases", []):
            for entry in case.get("media", []):
                media.append({"case": case.get("id"), "path": entry.get("path"),
                              "digest": entry.get("digest")})
        groups.append({
            "corpus": Path(rel).parent.name,
            "manifest": rel,
            "media": media,
        })
    return groups


def build_archive(root: Path, rel_paths: list[str], out_path: Path,
                  blobs=None) -> None:
    """Write the deterministic .tar.gz candidate archive.

    Entry bytes come from ``blobs`` when given (the candidate
    commit's bytes), otherwise from the working tree under ``root``.
    """
    root = Path(root)
    top = f"{PACKAGE_NAME}-{PACKAGE_VERSION}"
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw,
                       compresslevel=9, mtime=FIXED_MTIME) as gz:
        with tarfile.open(fileobj=gz, mode="w",
                          format=tarfile.USTAR_FORMAT) as tar:
            for rel in rel_paths:
                data = blobs[rel] if blobs is not None else (root / rel).read_bytes()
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
    commit = commit.strip()
    # Include set and bytes come from the commit itself, so a dirty
    # working tree (modified, deleted or untracked files) can never
    # put bytes into the archive that the manifest's commit does not
    # name. This also reproduces the clean-tree archive byte for byte.
    rel_paths = expand_include_from_commit(root, commit)
    if not rel_paths:
        raise RuntimeError("include list expanded to no files")
    blobs = commit_bytes(root, commit, rel_paths)
    _check_pyproject(root, blobs)
    constants = _identity_constants(root, blobs)
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_name = f"{PACKAGE_NAME}-{PACKAGE_VERSION}.{ARCHIVE_FORMAT}"
    archive_path = out_dir / archive_name
    build_archive(root, rel_paths, archive_path, blobs=blobs)
    files = []
    for rel in rel_paths:
        data = blobs[rel]
        files.append({"path": rel, "sha256": sha256_bytes(data),
                      "size": len(data)})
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
        "licences": list(LICENCES),
        "files": files,
        "supported_platforms": parse_platform_claims(
            _blob_text(root, "docs/RELEASE-CHECKLIST.md", blobs)),
        "open_limitations": parse_limitations(
            _blob_text(root, "docs/COMPATIBILITY.md", blobs)),
        "corpus_media": corpus_media_digests(root, blobs),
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
