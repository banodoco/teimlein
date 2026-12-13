# Release candidate (OCD-11c)

This document describes the unpublished release candidate for the
independent review: how to build it, verify it and replay it on a
clean host, and what it is not.

## Status: unpublished

The candidate in `release/` (`open-timeline-0.0.0.dev0.tar.gz` plus
`MANIFEST.json`) is **unpublished**. There is no tag, no upload, no
registry publication and no `main` merge. It exists so a reviewer
can rebuild the exact bytes from the recorded commit, verify every
hash, and replay the documented commands on a clean CPU host.
Publishing needs the separate owner authorization `GOVERNANCE.md`
requires, and the open owner decisions below are preconditions for
publishing (not for building or reviewing this candidate).

## What the candidate is

- A deterministic sdist-like `.tar.gz` built with the Python
  standard library only (`tools/build_release.py`): sorted entries,
  fixed mtime 0, uid/gid 0, mode 0644, gzip mtime 0. Building twice
  from the same tree gives byte-identical archives.
- Exactly the files in the recorded include list in
  `tools/build_release.py` (`INCLUDE_PATTERNS`), mirrored by the
  `files` list in `release/MANIFEST.json` with a SHA-256 and size
  per file. No `__pycache__` or `.pyc` file is included.
- Package metadata in `pyproject.toml`: name `open-timeline`,
  provisional version `0.0.0.dev0`, Python >=3.12, no runtime
  dependencies (standard library only), Apache-2.0 licence text for
  the code (see `LICENSE.md` and `LICENSES/` for code, prose and
  synthetic-media terms), and no console entry point. The CLI is
  `python3 -m open_timeline.<module>` as documented.
- A manifest (`release/MANIFEST.json`) recording the candidate git
  commit, `schema_version` 0, `profile_id`
  `provisional.open-timeline/otio-profile@0`, `otio_version` 0.18.1,
  the archive SHA-256, the supported-platform claims copied verbatim
  from `docs/RELEASE-CHECKLIST.md` (no new claims), the open
  limitations copied from `docs/COMPATIBILITY.md` (UF-6 and items
  (a)-(l)), and the corpus media digests from
  `corpus/cafe/manifest.json`.

## What the candidate is not

- Not published, tagged, uploaded or registered anywhere.
- Not a freeze claim: the open limitations in the manifest still
  block any freeze or release that depends on them
  (`docs/COMPATIBILITY.md`, `docs/RELEASE-CHECKLIST.md`).
- Not a new platform claim: platform rows are copied from
  `docs/RELEASE-CHECKLIST.md`; a platform without evidence there is
  not claimed.
- Not built with network-installed build tools: the deterministic
  builder is standard-library only. The setuptools backend declared
  in `pyproject.toml` is for conventional builds in a build venv;
  the candidate archive does not use it, and replay installs only
  the pinned test requirements below.

## Pinned versions

| Item | Value | Source |
| --- | --- | --- |
| Package version (provisional) | `0.0.0.dev0` | `pyproject.toml` |
| `schema_version` | `0` | `spec/contract.md` Section 1 |
| `profile_id` | `provisional.open-timeline/otio-profile@0` | `spec/contract.md` Section 1 |
| `otio_version` | `0.18.1` | `spec/contract.md` Section 1 |
| Python | >=3.12 (hosted CI measured 3.12) | `docs/RELEASE-CHECKLIST.md` |
| Test requirements | pinned in `tools/proof-requirements.txt` (`pytest==8.4.2` and its pinned dependencies) | `tools/proof-requirements.txt` |
| Node (TypeScript client) | Node 22 | `docs/RELEASE-CHECKLIST.md` |

The pinned test requirements file governs; this table does not
restate versions that could drift from it.

## Build

From the repository root at the exact candidate commit:

```sh
python3 tools/build_release.py --commit "$(git rev-parse HEAD)"
```

The commit is passed in and checked against `git rev-parse HEAD`;
a mismatch refuses the build. Output: `release/MANIFEST.json` and
`release/open-timeline-0.0.0.dev0.tar.gz`. The builder prints a
JSON summary with the archive SHA-256.

## Verify and replay

On a clean host with none of the project state carried over, run
the full replay (fresh venv, pinned test requirements only):

```sh
python3 tools/replay_release.py \
    --archive release/open-timeline-0.0.0.dev0.tar.gz \
    --manifest release/MANIFEST.json
```

The replay extracts the archive into a fresh empty directory,
verifies the archive hash and every per-file hash and size against
the manifest (exit non-zero on any mismatch), creates a fresh
venv, installs only `tools/proof-requirements.txt`, and runs the
documented commands: `python3 -m pytest -q`,
`python3 -m pytest -q tests/test_support_policy.py`,
`python3 -m open_timeline.corpus corpus/cafe/manifest.json`,
`python3 tools/focused_proof.py "tests/test_support_policy.py"`,
the OTIO profile CLI examples from `docs/CLARIFICATIONS.md`
Section 5 (write, check, read, export-flattened), and the
renderable commands from `examples/renderable/README.md` (render
and regenerate; regeneration is checked byte-identical against the
manifest). It prints one machine-readable JSON result.

A missing Node or `opentimelineio` is a recorded skip in that
result, never a pass. `--quick` runs a small fast subset (no fresh
venv, no full suite) and is what the unit tests in
`tests/test_release_candidate.py` exercise; the full replay above
is the hosted-workflow command.

## Open owner decisions before publishing

Per `GOVERNANCE.md`, a permanent steward and a backup release
contact must be recorded before public release. Both are currently
open owner decisions (the interim technical maintainer named in
`docs/RELEASE-CHECKLIST.md` is not a permanent appointment). Do
not publish, tag or merge to `main` until the owner records those
appointments and separately authorizes publication.

## Carried findings fixed in this candidate

- `open_timeline/render.py`: the duplicate `loss_report` summary
  alias was removed; `loss_notices` is the single name (no test or
  documented contract used the alias).
- `open_timeline/otio_profile.py`: foreign native `metadata` is now
  refused on Gap, Track and Timeline nodes as well as Clip (see
  decision 8 in that module), and `-o` refuses an existing output
  file with `PRESERVATION_REQUIRED` (exit 1) unless `--overwrite`
  is given, matching the render CLI refusal behaviour.
- `tests/test_reference_render.py`: the UF-2 regeneration test now
  generates into a temporary directory and compares bytes with the
  tracked files instead of rewriting them.
- `docs/CLARIFICATIONS.md` Section 6: the UF-7 dissolve `role`
  label is advisory; a reader ignoring `role` still sees
  `arrival` at frame 192.

## Evidence: clean-host run (recorded by orchestrator)

The table below is filled by the orchestrator after the hosted
clean-host run. No values are invented here.

| Evidence | Recorded value |
| --- | --- |
| Candidate git commit (`git rev-parse HEAD`) | recorded by orchestrator |
| Archive SHA-256 | recorded by orchestrator |
| Manifest SHA-256 | recorded by orchestrator |
| Host (OS, CPU) | recorded by orchestrator |
| Python version | recorded by orchestrator |
| Pinned test requirements installed in fresh venv | recorded by orchestrator |
| Full suite result (`python3 -m pytest -q`) | recorded by orchestrator |
| Corpus replay result | recorded by orchestrator |
| Node version / TypeScript parity result (or recorded skip) | recorded by orchestrator |
| `opentimelineio` version probe (or recorded skip) | recorded by orchestrator |
| Replay result JSON (`ok`, per-command statuses) | recorded by orchestrator |
