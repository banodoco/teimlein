# OCD-9c results — portable edit without Astrid

Observed on this worktree (branch `task/129/OCD-9c`, base
`e6e0540122e3dc459a0271dc6e4fc3efa0811d21`), Python 3.13.18.
No Astrid binary was on `PATH` (`astrid`/`Astrid` lookup: none).
OTIO runs used a throwaway venv at `/tmp/ocd9c-demo-venv` with
`opentimelineio==0.18.1` (stock `__version__` `0.18.1`); nothing
was installed globally. One full run (with OTIO) took 1840.8 ms
total in its own timings; one `--skip-otio` run took 1353.5 ms in
an earlier run and the targeted test file takes about 1.7–1.8 s.
Timings below are from the final with-OTIO run printed by
`run_demo.py`; they are single-run wall times on this host, not
benchmarks. Exit codes are the subprocess exit codes recorded by
the demo.

This record is for OCD-9c only. It is not OCD-12 conformance
evidence and must not be read as claiming the Section 5 profile
reader/writer exists.

## What worked

| Step | Observed result | Exit | Time |
| --- | --- | --- | --- |
| 2 validate hand edit | `valid=true`, no diagnostics | 0 | 85.3 ms |
| 2 inspect 71 | `C0/picture/u1` source 95 | 0 | 85.9 ms |
| 2 inspect 72 | `C0/picture/u2` source 24 | 0 | 87.2 ms |
| 2 inspect 131 | `C0/picture/u2` source 83 | 0 | 91.6 ms |
| 2 inspect 132 | `C0/picture/gap/trailing`, gap, black fill, `[132,144)` | 0 | 90.3 ms |
| 2 inspect 143 | `C0/picture/gap/trailing`, black fill, `[132,144)` | 0 | 89.9 ms |
| 3 client trim | `applied`, `changed_ids=[C0/picture/gap/trailing, C0/picture/u2]` | 0 | 122.5 ms |
| 4 semantic equality | hand diff = client diff = client patch, one entry `film/tracks[0]/items[1]/duration` 72→60 frames; basis→client differing lines = 1; hand bytes equal client bytes | — | in-process |
| 5 second reader | `u2` duration 60, `[72,132)`; trailing gap 12, `[132,144)`; film 144 | — | in-process |
| 6 render result | frames 71 `(96,0,0)`, 72 `(25,0,0)`, 131 `(84,0,0)`, 132–143 all `(0,0,0)` | 0 | 254.2 ms |
| 6 render basis | 132 `(85,0,0)`, 143 `(96,0,0)`, no black tail | 0 | 260.7 ms |
| 6 score | result PCM sha256 `f24419f0892a341c2f7ae975289902ab1f08abc823a4e7581fa9d4354643ad18` (288000 samples/channel) identical for basis and result renders | — | in-process |
| 8 OTIO total | build + stock readback + round-trip + both external edits | — | 19.5 ms in-process |
| 9 duplicate key | refused `INVALID_SCHEMA` at `schema_version` line 2 col 24 | 1 | 87.6 ms |
| 9 `NaN` | refused `INVALID_SCHEMA` at `clock/sample_rate` line 13 col 20 | 1 | 90.5 ms |

The edit and the rendered result agree: after the trim, inspect
shows `u2` ending at 132, the second reader derives the 12-frame
trailing gap, and the render is black exactly on frames 132–143
while frame 131 is source 83 (`(84,0,0)`). No broad rewrite was
needed: the client's canonical output differs from the basis on
exactly one source line (the `num` value 72→60), the same line the
hand substitution changed, and the hand-edited bytes are identical
to the client bytes for this canonical basis.

## What failed, and what caught it

**7a — coherent wrong target is NOT refused by the client.**
Trimming `C0/picture/u1` to 60 with a coherent request
(`expected_duration` 72, `expected_reads` retargeted to `u1`) was
`applied` (exit 0, 127.1 ms), changed `C0/picture/u1` plus the
derived gap, and changed the file. The demo caught it only by
comparing the scoped patch and `changed_ids` against the intended
patch (`items[0]` vs `items[1]`). Both uses are 72 frames, so
duration/`expected_reads` checks alone cannot distinguish them.
This is the Section 12 hazard in concrete form: the remedy in the
current design is the scoped IDs in the response, which a caller
must check; the client does not refuse a well-formed request aimed
at the wrong 72-frame use.

**7b — stale `expected_duration` is refused.** Expecting 60 when
the basis holds 72 gave exit 1 (108.3 ms), `STALE_BASIS` at
`film/tracks[0]/items[1]/duration` (expected 60, actual 72),
`patch: null`, empty `changed_ids`, and the target file byte-for-byte
untouched.

**7c — replay is refused.** Re-running `trim.json` against the
already-trimmed client file gave exit 1 (121.7 ms), `refused`, file
untouched.

**8ci — native-only trim diverges silently in stock OTIO.**
Changing only the OTIO clip range (u2 duration 60→48) makes stock
OTIO report a 132-frame picture track, while `metadata.p` still
authored 60. The demo checker diagnosed one `INVALID_SCHEMA`
native-mismatch at
`/children[0]/tracks/children[0]/children[1]/source_range/duration/value`
(expected 60.0, actual 48.0) and reconstruction from `metadata.p`
still yields the authored result. Stock OTIO itself reported no
error.

**8cii — stripped pin is invisible to stock OTIO.** Removing
`metadata.p` from the pinned `u1` clip of `examples/tiny.json`
(pin: cafe rev 7 member A with A's digest) leaves a file stock
OTIO opens normally (`Café`, source 24 duration 72, active key
`A`, empty metadata). The demo checker diagnosed the missing
`metadata.p` at that clip, and reconstruction failed. Without the
future profile reader, nothing distinguishes "pinned to A" from
"currently showing A", and the digest claim, speed, in-point and
definition are unrecoverable from the stripped file. The original
survives only in the unstripped profile.

No other step failed. In particular the demo's own first OTIO
probe script failed once on an API mistake of mine
(`opentimelineio.adapters.to_json_string` does not exist in
0.18.1; `write_to_string` is the API) — recorded here so the
stock-round-trip result below is not mistaken for a first-try pass
on that detail. The shipped demo uses `write_to_string`.

## The three OTIO comparisons, separately

**Stock OTIO readback (8a).** Stock 0.18.1 opened all three
hand-built profiles (`SerializableCollection` with a `Timeline`
`C0` and stacks `cafe@7`, `cafe@8`, `score@1`). Basis: picture
track `Video` 144 frames with two `Café` clips of 72.0 (active
`A`, `A`); music `Audio` 144 with clip `score` 144.0 (active `S`).
Result: picture clips 72.0 (`A`), 60.0 (`A`), `Gap` `gap/trailing`
12.0; music unchanged 144.0; timeline duration 144.0. Tiny (pinned):
72.0 (`A`), 60.0 (`B`), gap 12.0. So a stock reader does see a
useful cut: tracks, kinds, clip order, ranges, the trim, and the
trailing gap. It cannot tell the two `Café` clips apart by name —
both are named `Café`; only order, range, active key and
`metadata.p` distinguish u1 from u2.

**Preserved profile intent (8b).** For basis, result and tiny,
reconstructing the view from `metadata.p` reproduced the authored
view exactly (including u2's `note` and `vendor.extra` extension,
the tiny pin with digest, both defaults, speeds, and the score
gain effect), both directly from the built profile and after a
stock OTIO read/write round-trip (`write_to_string` then reparse).
The demo checker also reported no native mismatches on the
unstripped profiles.

**Safe external edits (8c).** Only two behaviours were shown safe:
(i) a native-only edit is *detectable* by recomputing the native
projection from `metadata.p` and refusing the mismatch — the
authored intent remains recoverable from `metadata.p`; (ii) a
stripped `metadata.p` is *detectable as absent* by the same
checker. What cannot be detected or recovered without the future
profile reader: what a stripped pin claimed (member revision,
digest claim, pin-versus-follow), whether a native-only range or
a stripped clip was edited by a conforming or a careless tool,
and any intent that lived only in removed metadata. Stock OTIO
accepts both files without complaint, so "stock opens it" must
never be treated as "profile intact" (contract Sections 2, 5.2).

## Strict reader (step 9 / step 4 join)

All parallel tools in this demo already join on the one strict
document reader: `open_timeline.text` refused both the duplicate
key and the `NaN` inserted into a basis copy (exit 1,
`INVALID_SCHEMA`, see table), and validate/inspect/edit/render
were exercised only on documents that pass it. JSON decoding with
the plain `json` module (step 5) is used only as the independent
second reader, after the strict reader has accepted the file.

## Limits

- The hand-built OTIO mapper in `run_demo.py` covers the café
  documents only: selection is local-pin then family-default (it
  raises on local/document selections), bodies are the café
  single-clip bodies composed by the Section 5.3 envelope rule for
  these shapes, and speeds/rates are the café values (speed 1,
  24 fps). Fractional rates, non-unit speeds, authored gaps,
  internal cuts inside an envelope (which Section 5.3 says the
  native duplicate cannot describe), missing-reference applies,
  and multi-clip bodies were not exercised by this demo, whatever
  `tests/test_contract.py` covers separately.
- The demo profile checker is a prototype diagnosis (missing
  `metadata.p`, native-mismatch by full reprojection). It is not
  the future profile reader: it does not resolve placements
  (Section 8), run Section 7 precedence, check binary64 bit
  equality per Section 5.3, or emit Section 11 diagnostics.
- Rendering needed generated Section 6.1 probe media because the
  corpus media are descriptors; only member `locator`/`digest`
  were rewritten for the render copies. Real media decoding,
  admission and producers are out of scope (Section 9.2).
- One host, one run per configuration, sub-second timings;
  machine-load variance of roughly ±50% was seen between runs.
- The wrong-target finding (7a) is about the view client's
  scoped-ID contract, not about OTIO. A caller that ignores
  `changed_ids`/patch can be misled today.

## Disposition (recommendation for the orchestrator)

**Keep the OTIO profile per D2. Do not trigger the D15
native-model-adapter comparison on this evidence.**

D15 keeps the profile when (a) the stock reader sees a useful cut
and (b) one edit preserves all authored intent through the profile
reader. Both held here: stock OTIO saw the trimmed cut including
the trailing gap and the untouched music track (8a), and the
single u2 trim preserved every authored field through
`metadata.p`, including across a stock round-trip (8b). No routine
edit in this demo required duplicate manual maintenance, a second
embedded document, or OTIO-specific client logic: the view is the
one authored document, the profile is derived from it, and the
hand edit and the client edit are the same edit. The external-edit
hazards (8ci/8cii) are real but they are checker requirements for
the future profile reader — recompute-and-refuse on native
mismatch, refuse on missing `metadata.p` — not evidence that the
profile needs a parallel native model. Record the 7a lesson
separately: dependent cards that consume batch responses must
check scoped `changed_ids`/patch paths, because the client applies
a coherent wrong-target trim.

Release the dependent cards on that basis, with two conditions
stated plainly: the profile-reader card must implement the
Section 5.2 recompute-and-refuse checker (8ci/8cii are its
acceptance probes), and no card may treat stock-OTIO-openable as
profile-valid.

## Revised cost for the remaining standalone scope

Estimate basis: the demo-only mapper/checker/reader in
`run_demo.py` is about 1278 lines including orchestration and
rendering; the OTIO mapping plus diagnosis portion is roughly
470 lines written for three fixed documents, and it still lacks
resolution and Section 7/11 behaviour. Productising that into
`open_timeline/` is therefore not a copy-paste; it is a new module
with the contract's full error precedence. Person-day ranges,
including tests written to the same standard as the existing
suites (the full suite was 385 tests before this card):

| Remaining standalone work | Estimate |
| --- | --- |
| OTIO profile writer module (general Section 5 mapping, all selection scopes, missing references, bit-exact S5.3) | 3–5 days |
| OTIO profile reader + checker (reconstruct view, recompute-and-refuse, S7 precedence, S11 diagnostics, resolution join) | 4–7 days |
| Console entry point and packaging (Section 14 shape) | 1–2 days |
| Interchange loss reports for OTIO export; AAF/EDL/XML remain unclaimed until proven (S5.4) | 1–3 days, export-only |
| Conformance corpus extension for profile round-trips and external-edit refusals | 2–3 days |
| **Total standalone scope** | **11–20 person-days** |

Excluded, as the contract already defers them: producer execution
admission beyond the Section 9.2 boundary, publication snapshot
wire shapes (Section 2), browser/WASM and native bindings, and
any Astrid integration. If the profile-reader card proves the
checker needs OTIO-specific client logic for routine edits, that
is the D15 trigger to re-open the adapter comparison — this demo
found no such need for the trim/pin/default edits it exercised.
