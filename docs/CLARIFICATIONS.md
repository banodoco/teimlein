# Normative clarifications of v0 (OCD-11b)

This document clarifies `spec/contract.md` v0 where the frozen text
leaves a shape to the reference behaviour. It does not edit the spec:
promotion of any clarification here into the frozen wire needs a new
freeze under `docs/VERSIONING.md`. Where this document and the spec
disagree, the spec wins. Support policy and known limitations live in
`docs/COMPATIBILITY.md`; the release gate is in
`docs/RELEASE-CHECKLIST.md`.

## 1. Required producer shape (UF-4)

Sections 9 and 10 of `spec/contract.md` say producer requirements are
declarative extension data and that an unadmittable claim is
`UNSUPPORTED_PRODUCER` at the capability stage. The exact recognition
shape, as implemented in `open_timeline/producers.py`, is:

- A claim is **required** exactly when it sits at the extension key
  `vendor.producer` (`PRODUCER_EXTENSION_KEY` in
  `open_timeline/producers.py`) on a film, track, definition, use or
  body clip node (the renderer in `open_timeline/render.py` also
  checks the document node), **and** its value is an object whose
  top-level `required` field is the JSON boolean `true`.
  `is_required_claim` in `open_timeline/producers.py` is exactly
  `isinstance(claim, dict) and claim.get("required") is True`, and
  `claim_diagnostics` / `node_diagnostics` there are the one check
  validation and rendering both use.

Everything else is **inert** — preserved verbatim as Section 10.2
extension data, with no capability diagnostic and no render refusal
on that account:

- any other extension key, for example `vendor.extra` carrying
  `{"required": true}`;
- `vendor.producer` with `required` absent, `false`, `1`, `"true"`,
  `null`, or any other non-boolean value;
- a non-object `vendor.producer` value;
- a `required` field nested anywhere inside the claim object rather
  than at its top level.

A required claim is unsupported in v0 (no producer kind is admitted):
it reports `UNSUPPORTED_PRODUCER` at the capability stage, except a
sequence-only claim meeting a direct access request, which reports
`UNSUPPORTED_SEEK`. Inspection and resolution still succeed, the
declaration stays in the document, a renderer claim for the affected
placement is refused, and nothing is executed, probed, fetched or
installed (Section 9.2). A malformed facet inside a required claim
collapses to the same capability diagnostic in
`open_timeline/producers.py`; it is never a structure fault and never
an execution. Diagnostics named here are catalogued in Section 11.2
of `spec/contract.md`.

## 2. Per-result `windows`: Section 12.3 addendum (UF-5)

The exact Section 12.3 response shape in `spec/contract.md` does not
list a per-result `windows` field. As the additive addendum for that
section (open item (j) in `docs/COMPATIBILITY.md`), a reader must
tolerate and may use the following field, emitted by
`open_timeline/edit.py`:

- `windows` is present on an `applied` or `previewed` result only
  when at least one use changed film window under a time-changing
  operation (`trim_use` on the wire; the callable-only `move_use`
  behaves the same). It is absent for non-time-changing operations,
  for results where no window changed, and on every refused result.
- Its shape is a list of entries
  `{"id", "before", "after"}`, where `id` is a placement path and
  `before` / `after` are `{"start", "end"}` film windows in exact
  Section 3.1 wire rationals in the track native unit (`frames` for
  a picture track, `samples` for an audio track). Example, for the
  Section 12.1 trim of `C0/picture/u2` from 72 to 60 frames:

```json
{"id": "C0/picture/u2",
 "before": {"start": {"num": "72", "den": "1", "unit": "frames"},
            "end": {"num": "144", "den": "1", "unit": "frames"}},
 "after": {"start": {"num": "72", "den": "1", "unit": "frames"},
           "end": {"num": "132", "den": "1", "unit": "frames"}}}
```

- Semantics: one entry per use whose film window changed — the
  target and every rippled use after it on the same track, whether
  or not its authored record changed — in placement order (track
  order, then item order). `before` is relative to the document the
  operation was given and `after` to the result document.
- A reader must still check scoped `changed_ids` (Section 3 below):
  `windows` never replaces it, and the absence of `windows` is not
  an error.

## 3. `changed_ids` and `windows` ordering (UF-8)

For every applied or previewed batch result in `open_timeline/edit.py`:

- `changed_ids` is a **set** of scoped IDs. Compare it unordered.
  The reference edit CLI emits it sorted lexicographically. It
  includes derived gaps: a trailing derived gap participates as
  `<film-id>/<track-id>/gap/trailing` when its derived window
  appears, disappears or changes, alongside placement paths whose
  records changed, uses whose window rippled, and
  `defaults/<definition>/<family>` IDs for `set_default`.
- `windows` (Section 2 above) lists **uses only**, in placement
  order. A derived gap gets no `windows` entry, and a `set_default`
  result carries no `windows` at all.

## 4. Editable authored profile, never editable exports (item D)

Under Section 10.3, the authored OTIO profile — the Section 5
document carrying the `metadata.p` convention — may be labelled
`editable` (and `lossless` only when every reported fact is
`exact`), because its round trip is exact. An interchange export is
never labelled editable: a flattened export always reports
`editable` as false, and no export is labelled editable or lossless
unless every fact it carries is `exact`. The loss classifications
(`exact`, `requires-convention`, `export-only`, `refused`) for each
fact are recorded per export; see `examples/interchange/MATRIX.md`.

## 5. OTIO profile command line (UF-1)

The profile module is usable end to end as
`python3 -m open_timeline.otio_profile`:

- `python3 -m open_timeline.otio_profile write VIEW.json [-o OUT.otio] [--overwrite]`
- `python3 -m open_timeline.otio_profile check FILE.otio`
- `python3 -m open_timeline.otio_profile read FILE.otio [-o VIEW.json] [--overwrite]`
- `python3 -m open_timeline.otio_profile export-flattened VIEW.json [-o OUT.otio] [--overwrite]`

Without `-o`, JSON text goes to stdout; `check` prints `valid` on
success. Exit codes follow the other CLIs: `0` ok, `1` refused with
Section 11 diagnostics as JSON on stderr and nothing written, `2`
unreadable input or output path. An existing `-o` target is refused
unchanged with `PRESERVATION_REQUIRED` (exit `1`) unless
`--overwrite` is given, matching the render CLI's refusal to write
over existing output. A flattened export produced this way is never
an editable document (Section 4 above).

## 6. Dissolve contributor label is advisory (UF-7)

Compose evaluation in `open_timeline/compose.py` lists a dissolve
input inside its transition region with the label
`role` set to `transition_contributor`, together with
`transition_id`, `handle_local` and `in_placement_window`. The
`role` label is advisory only. A reader that ignores `role` still
sees the outgoing placement at the cut frame: for the Winter
dissolve, `arrival` (window [0, 192)) is listed at frame 192 with
`handle_local` `192`, `in_placement_window` false and weight
`1/2`, even though it is not an ordinary half-open contributor at
that frame. Readers that need the window fact use
`in_placement_window` and `handle_local`; ignoring `role` changes
no placement, weight or source index.

## 7. An applied edit rewrites the document canonically

`python3 -m open_timeline.edit` writes the canonical text over the
whole document after an accepted batch
(`edit._write_atomic(path, result.text)` in
`open_timeline/edit.py`). An applied edit rewrites the whole
document in canonical form: a hand-laid-out document
is rewritten canonically on an applied edit, while its semantics
are kept — the rewrite changes layout only (key order,
indentation and spacing),
never the document's meaning, and a refused batch leaves the file
byte for byte unchanged. Run
`python3 -m open_timeline.text format --check` (the `format`
subcommand's `--check` mode) before editing, and keep a copy of the
file if its layout matters to you, because that layout is not
preserved across an applied edit.
