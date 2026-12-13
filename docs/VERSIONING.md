# Versioning, change and deprecation policy (OCD-10)

This document defines what the version numbers mean, who may change
each surface, how an extension becomes wire, and how long a deprecated
surface keeps working. The surface-by-surface table and the frozen
values are in `docs/COMPATIBILITY.md`; the normative wire text is
`spec/contract.md`; merge authority is in `GOVERNANCE.md`. A format
version describes the semantics. Package versions identify
implementations. Declare the supported format versions and
capabilities before making a compatibility claim (`GOVERNANCE.md`).

## Maintainers

Owner: banodoco (repository owner). Interim technical maintainer: the Plan 129 orchestrator, until the owner appoints a permanent maintainer (pending owner decision). The interim technical maintainer's authority is limited to `release/18/plan-129` per `GOVERNANCE.md`.

Stewardship and permanent maintainers are an owner decision. Until the
owner appoints a permanent maintainer, the interim technical maintainer
runs the process below under the merge rules in `GOVERNANCE.md`; the
owner retains final authority over ownership, licensing, publication
and appointments, and changes to `main`, publication and releases
require separate owner authorization.

## Version meanings

| Name | Value | Meaning |
| --- | --- | --- |
| `schema_version` | `0` | Editable view and batch envelope version (Section 1). The only defined version. |
| `profile_id` | `provisional.open-timeline/otio-profile@0` | OTIO profile identifier (Section 1). Provisional branding; renamable only by a new freeze. |
| `otio_version` | `0.18.1` | Exact OpenTimelineIO pin for the profile document. Reject any other value. |
| Batch protocol version | `0` | Same integer as `schema_version` (Section 1). |
| Producer declaration schema | `0` | `DECLARATION_SCHEMA_VERSION` in `open_timeline/producers.py`. Implementation shape, not frozen wire. |
| Managed-ID registry schema | `0` | Registry and manifest shapes in `open_timeline/locate.py`. Provisional implementation shape. |
| Python distribution and import | `open-timeline` / `open_timeline` | Provisional, local only (Section 1). Implies no registry availability or publication. |
| Console program | `open-timeline` | Intended name in Section 14; the shipped invocation is `python -m open_timeline.*`. |

Reject any other `schema_version`, `profile_id`, or `otio_version`
with `INVALID_SCHEMA` (Sections 1, 11.2). No other version is defined
by this freeze. A future version must state its migration rule;
nothing is inferred from a newer-looking value (Section 1).

## Who may change what

- Frozen v0 surfaces (the editable view, the Section 12 wire including
  its operation catalogue, and the OTIO profile): the owner only, by a
  new freeze. A new freeze states the new values, the migration rule
  for existing documents, the reader behaviour for old and new
  versions, and updates `spec/contract.md`, `docs/COMPATIBILITY.md`
  and corpus expectations together. Provisional branding (the profile
  identifier, program and distribution names) may be renamed only by
  such a new freeze (Section 1).
- Provisional surfaces (the per-result `windows` addition, the CLI
  module invocation, producer declarations, locate registries and
  manifests, `open_timeline/inspect.py`, `open_timeline/resolve.py`,
  `open_timeline/render.py`, `open_timeline/corpus.py`): the interim
  technical maintainer (or a permanent maintainer the owner appoints),
  by a merged change under `GOVERNANCE.md` that updates the
  compatibility table and the policy test in the same change.
- Implementation extensions (`teimlein.compose`, `open_timeline/adapters.py`,
  `clients/python/client.py`, `clients/typescript/client.mjs`, the
  callable-only `move_use`): the interim technical maintainer by a
  merged change, provided no wire claim is made for them. An extension
  lives in the Section 10.2 `extensions` envelope or in callable API;
  it is never required for a v0 reader to honour.

Every behaviour change, whatever the surface, identifies affected
clients, compatibility implications, expected diagnostics and any
interchange loss before merging (`GOVERNANCE.md`).

## Deprecation and notice period

Deprecation applies across core and adapters alike.

1. Announce: the change that deprecates a provisional or
   implementation-extension surface records the deprecation, the
   replacement (if any) and the removal version in
   `docs/COMPATIBILITY.md` in the same merged change. The surface
   keeps working, with its diagnostics unchanged, for the whole notice
   period.
2. Notice period: at least 90 days and at least one published release
   after the announcement, whichever is longer. Before any first
   publication, "one published release" means the surface must survive
   through the first published release that follows the announcement.
3. Removal: only after the notice period, by a further merged change
   that updates the compatibility table, the policy test and the
   release checklist together. A removed extension must fail
   recognisably in old readers: inert optional data is preserved, and
   data a reader cannot honour as required is refused with its
   Section 11.2 code (see `docs/COMPATIBILITY.md`).
4. Frozen v0 is never deprecated in place. It ends only by a new
   freeze that states the successor version and migration rule; the
   old version's readers then report the unknown required version with
   `INVALID_SCHEMA` rather than guessing (Section 1).

## Promoting an extension to wire

An implementation extension becomes wire only as a new freeze, in
this order:

1. Specify the wire shape in `spec/contract.md`: fields, types,
   presence rules, diagnostics (new Section 11.2 codes if needed, or
   an explicit mapping to existing ones), error precedence, and the
   exact response or document shape.
2. Assign the version: bump the relevant integer (`schema_version` or
   batch protocol) and, where the profile changes, the profile
   identifier; state the migration rule for documents and requests
   written at the old version, and what an old-version reader does
   with the new wire (refuse as unknown required, or preserve as
   inert optional, per Sections 10.2 and 11.2).
3. Prove it: conformance cases computed independently from the spec
   text (corpus for the view and batch wire, profile round-trip and
   recompute-and-refuse cases for OTIO), both clients where they drive
   the surface, and the Section 15 checklist extended or explicitly
   re-affirmed.
4. Record it: move the surface in `docs/COMPATIBILITY.md` from
   `implementation extension` or `provisional` to `frozen v0` (under
   its new version), close the corresponding known-limitation item,
   and update `docs/RELEASE-CHECKLIST.md` evidence.

Worked pending example: the per-result `windows` field
(`open_timeline/edit.py`) is provisional until a Section 12.3 addendum
in `spec/contract.md` lists it in the exact response shape (the
addendum is specified in `docs/CLARIFICATIONS.md` Section 2); until then
readers must treat it as the additive field `docs/COMPATIBILITY.md`
describes, and must check scoped `changed_ids` regardless. Likewise
`teimlein.compose` (`open_timeline/compose.py`) remains an
implementation extension, not a v0 wire claim, until a freeze adopts
its envelope.

## Licences

Apache-2.0 for code, CC BY 4.0 for prose and spec, and CC0 for fixtures
and corpus, as recorded in `LICENSE.md` and `LICENSES/` and summarised
in `docs/COMPATIBILITY.md`. A new freeze or a deprecation does not
relicense existing material; licence changes are an owner decision
under `GOVERNANCE.md`.
