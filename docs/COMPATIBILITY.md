# Compatibility and support policy (OCD-10)

This document records what version of each surface a reader may rely on,
who may change it, and what a reader must do with a feature it does not
understand. It is policy about the frozen contract, not a new contract:
the normative text is `spec/contract.md` (clarified, without
amending it, by `docs/CLARIFICATIONS.md`), merged changes follow
`GOVERNANCE.md`, and licences are in `LICENSE.md` and `LICENSES/`.
Versioning and deprecation rules are in `docs/VERSIONING.md`; the
release gate is in `docs/RELEASE-CHECKLIST.md`. Machine-checked
consistency between this document and the code is in
`tests/test_support_policy.py`.

## Frozen versions

These values are the exact wire values of `spec/contract.md` Section 1.
Reject any other `schema_version`, `profile_id`, or `otio_version` with
`INVALID_SCHEMA` (Section 11). No other version is defined by this
freeze, and nothing is inferred from a newer-looking value.

| Name | Frozen value |
| --- | --- |
| `schema_version` | `0` |
| `profile_id` | `provisional.open-timeline/otio-profile@0` |
| `otio_version` | `0.18.1` |
| Batch protocol version | `0` |

## Licences

| Material | Licence | Text |
| --- | --- | --- |
| Code | Apache-2.0 | `LICENSES/Apache-2.0.txt` |
| Prose and spec | CC BY 4.0 | `LICENSES/CC-BY-4.0.txt` |
| synthetic fixtures and synthetic sample media | CC0 1.0 | `LICENSES/CC0-1.0.txt` |

`LICENSE.md` is the controlling summary: Apache License 2.0 for code,
schemas, tests and build scripts; Creative Commons Attribution 4.0
International for specification prose and project documentation; CC0
1.0 Universal for synthetic fixtures and synthetic sample media. Link
`LICENSE.md` and the `LICENSES/` texts above from any redistributed
material. Third-party material retains its own terms (see `LICENSE.md`).

## Maintainers

Owner: banodoco (repository owner). Interim technical maintainer: the Plan 129 orchestrator, until the owner appoints a permanent maintainer (pending owner decision). The interim technical maintainer's authority is limited to `release/18/plan-129` per `GOVERNANCE.md`.

Stewardship and permanent maintainers are an owner decision. The owner
retains final authority over ownership, licensing, publication and
appointment of permanent maintainers, and a permanent steward and a
backup release contact must be recorded before public release
(`GOVERNANCE.md`). Merge rules are in `GOVERNANCE.md`: start from the
latest verified branch with a narrow, named scope; keep the contract,
examples and implementation consistent; verify the exact commit and
passing checks before merging; changes to `main`, publication and
releases require separate owner authorization.

## Versioned compatibility table

Stability vocabulary, used exactly: `frozen v0` (Section 1 profiles;
change only by a new freeze), `provisional` (named wire shape that may
still be amended before freeze), `implementation extension` (code
behaviour beyond the frozen wire; no wire claim), and `not claimed`
(no conformance claim at all). "Who may change it" follows
`GOVERNANCE.md`: frozen surfaces need an owner-approved new freeze;
everything else changes only by a merged, verified change by the
interim technical maintainer or a successor the owner appoints.

| Surface | Version or status | Stability | Who may change it |
| --- | --- | --- | --- |
| Editable view (`.json`, `spec/contract.md` Sections 3-4, 6-8) | `schema_version` `0`, `profile_id` `provisional.open-timeline/otio-profile@0`, `otio_version` `0.18.1` | frozen v0 | Owner only, by a new freeze stating a migration rule |
| Section 12 batch wire | Batch protocol `0`; operations in the wire table below | frozen v0 | Owner only, by a new freeze stating a migration rule |
| Per-result `windows` on Section 12 results | Added per-result field on time-changing results (`id`, `before`, `after`) | provisional | Interim maintainer by merged change, until promoted by a Section 12.3 addendum (see Known limitations) |
| OTIO profile (`open_timeline/otio_profile.py`, Section 5) | `SerializableCollection.1`, `Clip.2`, `metadata.p` reversible mapping, OTIO `0.18.1` | frozen v0 (provisional identifier) | Owner only, by a new freeze |
| CLI (Section 14, `open-timeline`; shipped as `python -m open_timeline.*`) | Frozen subcommand names in Section 14; module invocation is the current implementation, including `open_timeline.otio_profile write`, `open_timeline.otio_profile check`, `open_timeline.otio_profile read` and `open_timeline.otio_profile export-flattened` (exit 0 ok, 1 refused, 2 unreadable) | provisional | Interim maintainer by merged change under `GOVERNANCE.md` |
| Python client (`clients/python/client.py`) | Subprocess CLI wrapper; no editing rules of its own | implementation extension | Interim maintainer by merged change under `GOVERNANCE.md` |
| TypeScript client (`clients/typescript/client.mjs`, `clients/typescript/client.d.ts`) | Subprocess CLI wrapper for Node; no editing rules of its own | implementation extension | Interim maintainer by merged change under `GOVERNANCE.md` |
| Producers (`open_timeline/producers.py`) | Declaration schema `0`; Section 9.2 boundary frozen, invocation refused with `EXECUTION_DENIED` | provisional | Interim maintainer by merged change; a new admitted kind needs a new freeze |
| Adapters (`open_timeline/adapters.py`) | Explicit admitted execution path beside `producers.invoke_producer`, which still always refuses | implementation extension | Interim maintainer by merged change under `GOVERNANCE.md` |
| `teimlein.compose` extension (`open_timeline/compose.py`) | One namespaced `extensions` envelope, `teimlein.compose` | implementation extension | Interim maintainer by merged change; promotion needs a new freeze (see `docs/VERSIONING.md`) |
| Locate and managed IDs (`open_timeline/locate.py`) | Section 3.4 locator grammar frozen; registry and manifest shapes at `schema_version` `0` | provisional | Interim maintainer by merged change under `GOVERNANCE.md` |
| Interchange beyond OTIO JSON (AAF, EDL, XML) | Section 5.4: unclaimed, loss reported or export refused | not claimed | Owner only, by a new freeze with proof |
| Packages, browser or WASM, native bindings | Section 13: unclaimed and deferred | not claimed | Owner only, by a new freeze with a conformance proof |

Accepted conditions that bound every claim above: the profile reader
must recompute the native projection from `metadata.p` facts and refuse
native-only edits and stripped metadata (`INVALID_SCHEMA` or
`PRESERVATION_REQUIRED` as ruled in Section 5.2); "stock OTIO opens it"
is never the same as "profile-valid"; callers must check the scoped
`changed_ids` (and `windows` where present) because a coherent
wrong-target batch applies; layer order is that later film tracks draw
above earlier ones (Section 5.1 stack order, `open_timeline/compose.py`).

## Module inventory

Every production module is listed here, and every row exists. The
policy test compares this inventory with the files in `open_timeline/`.

| Module | File | Stability | Who may change it |
| --- | --- | --- | --- |
| adapters | `open_timeline/adapters.py` | implementation extension | Interim maintainer, merged change (`GOVERNANCE.md`) |
| clock | `open_timeline/clock.py` | frozen v0 (Sections 3.1, 6) | Owner, new freeze |
| compose | `open_timeline/compose.py` | implementation extension | Interim maintainer, merged change |
| corpus | `open_timeline/corpus.py` | provisional (Section 14.1 runner) | Interim maintainer, merged change |
| edit | `open_timeline/edit.py` | frozen v0 (Sections 12, 14) plus provisional `windows` | Owner, new freeze (wire); interim maintainer (extension) |
| identity | `open_timeline/identity.py` | frozen v0 (Sections 3, 4, 7, 8) | Owner, new freeze |
| inspect | `open_timeline/inspect.py` | provisional (Section 14 query surface) | Interim maintainer, merged change |
| locate | `open_timeline/locate.py` | provisional (Section 3.4 locators) | Interim maintainer, merged change |
| otio_profile | `open_timeline/otio_profile.py` | frozen v0 (Section 5) | Owner, new freeze |
| producers | `open_timeline/producers.py` | provisional (Section 9.2) | Interim maintainer, merged change |
| render | `open_timeline/render.py` | provisional (Section 13 renderer boundary) | Interim maintainer, merged change |
| resolve | `open_timeline/resolve.py` | provisional (Sections 8, 13) | Interim maintainer, merged change |
| text | `open_timeline/text.py` | frozen v0 (Section 4 strict reader) | Owner, new freeze |

## Documented wire operations

The Section 12 wire catalogue, compared by the policy test with
`WIRE_OPERATIONS` in `open_timeline/edit.py`. An operation not listed
here is not a wire operation: the callable-only `move_use` in
`open_timeline/edit.py` is an implementation extension and a wire batch
naming it is refused with `INVALID_SCHEMA`.

| `op` | Effect (Section 12.2) |
| --- | --- |
| `trim_use` | Set the use duration on its own track; `expected_duration` mismatch is `STALE_BASIS` |
| `set_pin` | Add or replace the local pin for that family on that placement only |
| `clear_pin` | Remove the local pin for that family from that placement only |
| `set_default` | Move the movable default for that `(definition, family)` only (`target` is `null`) |
| `annotate` | Set or remove the use annotation (`note` string or `null`) |

## Minimum reader

An independent author can decide from this section alone what a v0
reader must implement. A reader claiming v0 reading implements the
whole Section 15 checklist of `spec/contract.md`, on the primitives it
depends on:

1. The example is a valid versioned view (Sections 1, 3, 4): strict
   JSON (duplicate keys and non-finite numbers rejected), exact
   `schema_version` `0`, `profile_id`
   `provisional.open-timeline/otio-profile@0` and `otio_version`
   `0.18.1`, wire rationals (Section 3.1), identifier and locator
   grammars (Sections 3.3-3.4), and the full Section 4 catalogue.
2. Both identical and conflicting duplicate `(definition, revision)`
   pairs are rejected before resolution, with a deterministic
   diagnostic distinguishing the two kinds (Section 7).
3. The Section 8.5 basis, Step T (picture trim only, black picture gap,
   music and full PCM unchanged) and Step P (picture pin and picture
   default only) identities, film ranges, source ranges, frame probes,
   plate pixels, and sample counts (Sections 6, 8).
4. Resolver precedence (Section 8.1: local-pin, then local-selection,
   then composition-selection, then document-selection, then
   family-default), no fall-through on failure, no clamping,
   digest-claim conflicts, and picture and audio asset separation.
5. Every diagnostic code in Section 11.2 is catalogued, with the exact
   Section 11.1 shape, and the error precedence of Section 7 holds on
   mixed-fault documents (deterministic `(path, code)` ordering).
6. Unknown extension data and notes survive verbatim, and unsupported
   effects surface at the capability stage only (Sections 9, 10).
7. The OTIO 0.18.1 `Clip.2` mapping of Section 5.2 is reversible for
   every view field, including display name, optional-versus-absent
   values, speed, status, track identity, note, and extensions; the
   reader recomputes the native projection and refuses a mismatch, and
   refuses stripped `metadata.p`.
8. Deliberately shifted, shortened, or muted score placements fail the
   full-PCM comparison even when total sample count is preserved.

In working terms: exact rational time with one rounding per shared
boundary (Section 6.1), per-track gaps with one derived trailing gap
(Section 6.3), one nested definition level (Section 6.4), effective
status (Section 6.5), and no execution, import, probe, fetch or media
resolution while opening, parsing, inspecting, formatting, editing or
validating (Section 9.2). A reader without a producer still inspects
and formats; it reports inability to render completely rather than
omitting placements (Section 13). Claiming the editor additionally
requires the Section 12 batch wire above, atomic refusal of the whole
batch on the first failing operation, and scoped `changed_ids` (plus
`windows` where present) in every applied or previewed result.

## Unknown required feature and unknown optional data

Unknown required data is refused and preserved; it is never executed,
dropped, or silently downgraded:

- An unknown `schema_version`, `profile_id` or `otio_version`, a field
  outside the Section 4 catalogue, or a batch operation outside the
  wire table above is `INVALID_SCHEMA` (Sections 1, 4, 11.2). Nothing
  is inferred from a newer-looking value.
- An effect kind outside Section 9.1 (`gain` only) is
  `UNSUPPORTED_EFFECT` at the capability stage, and a producer claim
  this profile cannot admit is `UNSUPPORTED_PRODUCER` there (Sections
  9, 10.2, 11.2). Inspection and resolution still succeed, the
  declaration stays in the document, and a renderer claim for the
  affected placement is refused. Admission denial launches nothing and
  writes nothing (`EXECUTION_DENIED`, Section 9.2). Invoking a producer
  through `open_timeline.producers.invoke_producer` without the
  explicit `open_timeline.adapters` path likewise always refuses with
  `EXECUTION_DENIED`.
- A rewrite that would discard unknown optional data is refused before
  rewriting with `PRESERVATION_REQUIRED` (Sections 10.2, 11.2): the
  editor keeps the data verbatim or refuses the edit. The batch and
  render refusals that follow from stale or missing targets keep their
  Section 11.2 codes (`STALE_BASIS`, `INVALID_RANGE`, `MISSING_MEDIA`,
  `AMBIGUOUS_TARGET`); a name used as a write target is always
  `AMBIGUOUS_TARGET`, even for zero or one match (Section 8.4).

Unknown optional data stays inert. In the editable view it lives only
inside an `extensions` object under a namespaced key (Section 10.2):
the reader never interprets its values, preserves them verbatim
including the distinction between `0`, `false`, `null`, `""` and `[]`,
and an extension key colliding with a catalogued field of the same
object is `INVALID_SCHEMA`. In the OTIO profile the same data rides in
typed `metadata.p` and survives condition (7) above. Interchange
exports classify every fact they cannot carry natively (`exact`,
`requires-convention`, `export-only`, `refused`, Section 10.3) and are
never labelled editable or lossless unless every fact is `exact`.
The authored profile itself may be labelled `editable` (its
`metadata.p` round trip is exact and checker-verified) while
exports never are: a flattened or other interchange export always
reports `editable` false (see `docs/CLARIFICATIONS.md` Section 4).

## Change and deprecation

How a surface changes, how an extension is promoted to wire, and the
notice period are defined once in `docs/VERSIONING.md` and apply across
core and adapters alike. In short: frozen v0 never changes in place; a
provisional or implementation-extension surface is deprecated only by a
merged, announced change that keeps it working for the notice period
there, and is promoted to wire only by an owner-approved new freeze
with a stated migration rule. No surface is silently dropped.

## Known limitations / required before freeze

These are open items unless marked fixed. A release or freeze claim must not be made while
an item that blocks it is open; `docs/RELEASE-CHECKLIST.md` carries the
same list as its gate. Sources name the code that exhibits the limit.

- (a) adapter pin swap between hash and exec — fixed in R1.5
  (`open_timeline/adapters.py`: `_verify_pin` hashes the admitted path,
  then the command launches that path again). A pinned producer now
  runs a verified staged copy from a private temporary directory, so
  swapping the original after hashing cannot change what runs.
- (b) a detached grandchild survives a successful run — fixed in R1.5
  (`open_timeline/adapters.py`: `_run_bounded` formerly killed the process
  group only on timeout or overflow). The whole process
  group is now also killed after a normal exit, so a detached
  grandchild does not outlive a successful run.
- (c) a relative admission root resolves against cwd
  (`open_timeline/adapters.py`: `_resolve_admitted` joins a relative
  root to `Path.cwd()`).
- (d) a setsid child escapes and admission is not a sandbox
  (`open_timeline/adapters.py`: producers run with
  `start_new_session=True`; admission is a pin check, as its docstring
  states, not confinement).
- (e) stronger overlay and flattening proofs (OCD-10c condition 4)
  (`open_timeline/adapters.py`: `composite_over`, `compare_frames_at_times`,
  `flattening_report`).
- (f) borrowed diagnostic codes INVALID_MEDIA, OUTPUT_EXISTS and INVALID_RANGE-for-timeout must be reconciled with §11.2 (OCD-10c condition 5)
  (`open_timeline/render.py`, `open_timeline/adapters.py`
  use codes absent from the Section 11.2
  catalogue in `spec/contract.md`; timeouts report `INVALID_RANGE`).
- (g) the Python client does not wrap timeout or missing-interpreter errors in ClientError and has no output cap
  (`clients/python/client.py`: `_run` lets `TimeoutExpired` and
  missing-interpreter errors escape unwrapped and sets no output bound;
  the TypeScript client caps output at 64 MiB).
- (h) clients do not guard '-'-prefixed arguments
  (`clients/python/client.py`, `clients/typescript/client.mjs`: paths
  and option values are passed to the CLI verbatim).
- (i) expected_reads do not bind to the operation target
  (`open_timeline/edit.py`: `expected_reads` are checked against the
  basis as a whole, so two equal-duration uses are indistinguishable
  by that check alone; callers must check scoped `changed_ids`).
- (j) a §12.3 addendum for `windows`
  (`open_timeline/edit.py` emits the per-result `windows` field that
  the exact Section 12.3 shape in `spec/contract.md` does not yet list;
  the addendum shape and semantics are specified in
  `docs/CLARIFICATIONS.md` Section 2 pending promotion by a new freeze).
- (k) compose validation reports in object order rather than §7 stage order
  (`open_timeline/compose.py`).
- (l) teimlein.compose is an implementation extension, not a v0 wire claim
  (`open_timeline/compose.py`: `NAMESPACE = "teimlein.compose"` lives in
  the Section 10.2 `extensions` envelope).
- UF-6 (approved limitation, disclosed): Winter's `foreground` snow
  track covers the full film above the `picture` and `reflection`
  tracks, so in a composite render it occludes the nested 2x
  `interior` shot and the `glass` reflection. The 2x interior
  mapping is verified via compose and resolve, not via rendered
  pixels (`open_timeline/compose.py`).
- (m) Winter as shipped refuses to render because its
  `corpus/winter/media/*.json` members are descriptors, not bytes
  (`open_timeline/render.py` needs media bytes for the members the
  Winter film references).
- (n) the independent consumer's Winter render ran on
  media synthesized by the trial, not on shipped bytes, so it is
  not evidence that the shipped Winter corpus renders as shipped.
- (o) the `teimlein.compose` grade, dissolve, opacity and transform
  facts never reach pixels in the reference renderer; they appear
  only as loss notices (`open_timeline/render.py` records loss
  notices for `teimlein.compose` extension facts and does not
  interpret their values).



