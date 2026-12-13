# Release checklist (OCD-10)

Run this list for every release candidate and every freeze claim.
Record the exact commit, the commands below and their results with the
candidate (`GOVERNANCE.md`); repeat the checks if integration changes
the result, and recheck the merged result afterwards. The policy,
platform claims and known-limitation gate are defined in
`docs/COMPATIBILITY.md` and `docs/VERSIONING.md`; this document is the
evidence procedure, not a second policy.

## Maintainers

Owner: banodoco (repository owner). Interim technical maintainer: the Plan 129 orchestrator, until the owner appoints a permanent maintainer (pending owner decision). The interim technical maintainer's authority is limited to `release/18/plan-129` per `GOVERNANCE.md`.

Stewardship and permanent maintainers are an owner decision; a
permanent steward and backup release contact must be recorded before
public release (`GOVERNANCE.md`). Do not publish, tag or merge to
`main` without the separate owner authorization `GOVERNANCE.md`
requires.

Record the candidate versions on every run: `schema_version` `0`,
`profile_id` `provisional.open-timeline/otio-profile@0`, and
`otio_version` `0.18.1` (Section 1 of `spec/contract.md`; licences in
`LICENSE.md` and `LICENSES/`).

## Supported platforms, with measured evidence

| Platform | Claim | Evidence on record |
| --- | --- | --- |
| Python 3.12 on hosted ubuntu-24.04 CI | Supported | `.github/workflows/focused-proof.yml`: `runs-on: ubuntu-24.04`, `python-version: '3.12'`; the workflow checks out the exact dispatched SHA and runs `tools/focused_proof.py` per selector in a fresh venv |
| Python 3.13 locally | Supported locally; not a CI claim | Local development measured on Python 3.13.18 (`clients/DECISION.md`, `examples/portable-edit-demo/RESULTS.md`); reproduce locally with the commands below before claiming it for a candidate |
| Node 22 for the TypeScript client | Supported | `clients/DECISION.md` measured Node v22.23.5; `clients/typescript/client.mjs` is plain Node ESM with no build step and no npm dependencies |
| Production runtime | Standard library only | `open_timeline/` imports only the Python standard library; in particular there is no `opentimelineio` import in production code (the OTIO profile module serialises by hand) |
| OpenTimelineIO 0.18.1 | Optional tests only | `tests/test_interchange.py` and `tests/test_portable_edit_demo.py` use `pytest.importorskip("opentimelineio")`, so hosted CI skips the stock-OTIO checks; the demo record (`examples/portable-edit-demo/RESULTS.md`) used a throwaway venv with `opentimelineio==0.18.1` and recorded stock `__version__` `0.18.1` |

A platform without evidence in this table is not claimed. In
particular Python 3.13 in hosted CI, Windows and macOS hosts, browser
or WASM execution, and native bindings are `not claimed`
(`docs/COMPATIBILITY.md`, Section 13 of `spec/contract.md`).

## Clean-host rebuild

On a host with none of the project state carried over:

1. Check out the exact candidate revision into a fresh directory and
   record it: `git rev-parse HEAD`. The recorded value must equal the
   commit under release; the hosted workflow enforces the same check
   against its dispatched SHA.
2. Create a fresh virtual environment and install only the pinned
   test requirements: `python3 -m venv /tmp/ot-release-venv`, activate
   it, then `python3 -m pip install -r tools/proof-requirements.txt`.
   Production code needs nothing beyond the standard library.
3. Run the full suite and the corpus replay below. A missing optional
   `opentimelineio` is a recorded skip of the guarded stock tests,
   never a pass: if a stock-OTIO claim is made, install
   `opentimelineio==0.18.1` into the venv and re-run, recording
   `python3 -c "import opentimelineio; print(opentimelineio.__version__)"`
   output `0.18.1`.
4. Run the TypeScript client parity tests on Node 22 (they are part of
   the full suite). A Node-absent skip is "not a pass": without Node
   the TypeScript client claim is unverified for that candidate.

## Hash verification

- Checkout identity: `git rev-parse HEAD` output recorded above and
  compared with the candidate commit, mirroring
  `.github/workflows/focused-proof.yml`.
- Corpus media: `python3 -m open_timeline.corpus corpus/cafe/manifest.json`
  verifies the SHA-256 of the media synthesised from each checked-in
  recipe against the `sha256:` digests in `corpus/cafe/manifest.json`
  before comparison (Section 14.1), and exits zero only when every
  case passes. Note the digests cover the synthesised media bytes, not
  the recipe file bytes, so verify them through the runner, not with a
  raw file hash.
- Expected answers are never updated by a check (Section 14.1): a
  failing case is a failed release, not a licence to refresh
  `corpus/cafe/expected/`.

## Replay commands

From the repository root, on the clean host:

```sh
git rev-parse HEAD
python3 -m pytest -q
python3 -m pytest -q tests/test_support_policy.py
python3 -m open_timeline.corpus corpus/cafe/manifest.json
python3 tools/focused_proof.py "tests/test_support_policy.py"
```

Expected results: the full suite passes (guarded stock-OTIO tests
skip unless OTIO 0.18.1 is installed); the corpus runner prints one
JSON object with every case `"passed": true` (`cafe.basis`,
`cafe.trim`, `cafe.pin`, `duplicate.identical`) and exits `0`.
Optional broader replay, recorded as skipped rather than passed when
OTIO is absent: `python3 examples/portable-edit-demo/run_demo.py`
(with `--skip-otio` for the stdlib-only steps).

## Known limitations / required before freeze

Copy of the gate in `docs/COMPATIBILITY.md`: every item below is open
until the named source changes and the policy test still passes. Do
not claim a freeze or a release that depends on an open item.

- (a) adapter pin swap between hash and exec — run the verified copy (`open_timeline/adapters.py`)
- (b) a detached grandchild survives a successful run — kill the group after a normal exit (`open_timeline/adapters.py`)
- (c) a relative admission root resolves against cwd (`open_timeline/adapters.py`)
- (d) a setsid child escapes and admission is not a sandbox (`open_timeline/adapters.py`)
- (e) stronger overlay and flattening proofs (OCD-10c condition 4) (`open_timeline/adapters.py`)
- (f) borrowed diagnostic codes INVALID_MEDIA, OUTPUT_EXISTS and INVALID_RANGE-for-timeout must be reconciled with §11.2 (OCD-10c condition 5) (`open_timeline/render.py`, `open_timeline/adapters.py`)
- (g) the Python client does not wrap timeout or missing-interpreter errors in ClientError and has no output cap (`clients/python/client.py`)
- (h) clients do not guard '-'-prefixed arguments (`clients/python/client.py`, `clients/typescript/client.mjs`)
- (i) expected_reads do not bind to the operation target (`open_timeline/edit.py`)
- (j) a §12.3 addendum for `windows` (`spec/contract.md` Section 12.3, `open_timeline/edit.py`; specified in `docs/CLARIFICATIONS.md` Section 2 pending promotion)
- (k) compose validation reports in object order rather than §7 stage order (`open_timeline/compose.py`)
- (l) teimlein.compose is an implementation extension, not a v0 wire claim (`open_timeline/compose.py`)
- UF-6 (approved limitation, disclosed): Winter's `foreground` snow track occludes the 2x interior and glass reflection in a composite render; the 2x mapping is verified via compose and resolve (`open_timeline/compose.py`)
- (m) Winter as shipped refuses to render because its `corpus/winter/media/*.json` members are descriptors, not bytes (`open_timeline/render.py`)
- (n) the independent consumer's Winter render ran on media synthesized by the trial, not on shipped bytes
- (o) the `teimlein.compose` grade, dissolve, opacity and transform facts never reach pixels in the reference renderer; they appear only as loss notices (`open_timeline/render.py`)
