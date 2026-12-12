# Open Timeline — constrained OTIO profile contract (OCD-7 freeze)

Status: frozen for OCD-7. Branding is provisional: the name "Open Timeline",
the program name `open-timeline`, and the profile identifier below may be
renamed only by a new freeze; until then they are the exact wire values.
Conformance is claimed per capability (Section 13), never as one label.

Authority: OCD-7 in `plans/129-open-creative-documents/tasks.md` (astrid-dev,
main) under the OCD-6 record
`evidence/ocd-6.md`. Where this contract and older notes differ, this
contract wins. The normative example is `examples/tiny.json`; the executable
checks are `tests/test_contract.py`. All example data is synthetic.

## 1. Frozen names and versions

| Name | Frozen value |
| --- | --- |
| Schema version (`schema_version`) | `0` (JSON integer) |
| Profile identifier (`profile_id`) | `provisional.open-timeline/otio-profile@0` |
| OpenTimelineIO pin (`otio_version`) | `0.18.1` (exact string) |
| Editable view file | one JSON document, extension `.json` |
| OTIO profile document file | one JSON document, extension `.otio` |
| Console program (intended, Section 14) | `open-timeline` |
| Batch protocol version | `0` (same integer as `schema_version`) |

A reader must reject any other `schema_version`, `profile_id`, or
`otio_version` with `INVALID_SCHEMA` (Section 11). No other version is
defined by this freeze. A future version must state its migration rule;
nothing is inferred from a newer-looking value.

## 2. One document, two serialisations, one editable view

There is exactly one authored document per file. It has two serialisations
of the same facts:

- **Profile document** (`.otio`): a constrained OpenTimelineIO (OTIO)
  `SerializableCollection` (Section 5). Stock OTIO 0.18.1 opens it; only
  the profile reader resolves pins, defaults, members, and conflicts.
- **Editable view** (`.json`): one compact JSON text view of that profile.
  It carries the same selectors and facts once. It is the hand-editing
  surface. It is not a parallel authoring document: no fact may exist only
  in the view, and no fact may exist only in the profile document.

The profile writer constructs every OTIO range and rate (Section 5.3); the
profile checker verifies them. A hand edit of the view and the equivalent
guarded batch (Section 12) must produce the same normalised diff on
reopening. A view edit that cannot round-trip without inventing or
discarding facts is refused before rewriting (Section 10).

Definitions, locators, digests, and publication snapshots are separate:

- A **locator** (document-relative file path or opaque managed ID) finds
  candidate bytes. It supplies no bytes by itself.
- An **asset digest pin** (`sha256:` over one member's bytes) verifies
  candidate bytes. Fixing a revision does not freeze floating bytes.
- A **definition revision** selects recorded structure and references.
- A **publication snapshot** freezes per-placement definition revision,
  family, member, digest, and selection source at publication. Reopening
  a publication uses its snapshot and ignores working defaults and pins;
  absent bytes are `UNRESOLVED`, mismatched bytes are `DIGEST_MISMATCH`,
  with no fall-forward. Publication snapshots are outside this freeze's
  wire shapes except for the resolver result that records them (Section 8).

A placement (use) refers to a definition; it never copies it. Serialisation
duplicates media-reference objects in OTIO, so shared identity is always
the indexed `(definition, revision)` key (Section 7), never object
identity. A display name never selects: resolving the name `Café` returns
both uses (`picture/u1`, `picture/u2`) with ranges, and a name-only write
is `AMBIGUOUS_TARGET` (Section 8.4).

Scope frozen here: one nested level (Section 6.4), precise rational clocks
(Section 6), ordered picture and PCM audio families, gaps (Section 6.3),
local references only, inspection, guarded edits (Section 12). Producer
execution, media rendering, and interchange export are bounded in
Sections 9, 13, and 14; none of them is implemented by this freeze.

## 3. Wire primitives

### 3.1 Rational values

Every time, rate, speed, and gain value is a rational object with exactly
three fields:

```json
{"num": "72", "den": "1", "unit": "frames"}
```

- `num` and `den` are JSON strings matching `^-?(0|[1-9][0-9]*)$`
  (integer-string; no leading zeros except `0` itself; `-0` is invalid).
- `den` must not be `"0"`. A negative denominator is invalid wire shape
  (`INVALID_SCHEMA`); the sign, if any, lives in `num`.
- `unit` is one of `frames`, `seconds`, `frames_per_second`, `samples`,
  `hertz`, `multiplier`, `linear`. A unit mismatch for the field is
  `INVALID_SCHEMA`.
- Values are not required to be reduced. Comparisons use exact rational
  arithmetic. Readers must not convert through binary floating point.

Zero, absent, `null`, `false`, and empty string/list/object are distinct
values everywhere in this contract. An optional field that is present must
have its catalogued type; `null` for a catalogued field is
`INVALID_SCHEMA`, with the single exception of a claimed digest pin
(Sections 7–8: `"digest": null` on a pin record is `MISSING_DIGEST` at the
resolution stage, not a schema error).

### 3.2 Times and intervals

All intervals are zero-based and half-open: `[start, end)`. The frame at
integer position `t` belongs to the interval with `start <= t < end`. A
clock expresses positions either in `frames` at the document frame rate or
in `seconds`; both are rationals (Section 3.1). Authored length, output
length, and padded length are separate quantities and are never conflated:
only output contributors render (Section 6.5), and padded length (for
example silence or black fill) never extends output.

### 3.3 Identifiers

| Identifier | Grammar | Uniqueness scope |
| --- | --- | --- |
| `document_id` | `doc/` followed by `[a-z0-9]+(-[a-z0-9]+)*` | the document |
| definition `id` | `[a-z][a-z0-9-]*` | per document, across revisions |
| member `id` | `[A-Za-z0-9][A-Za-z0-9_-]*` | within one `(definition, revision)` |
| `item_id` (use, gap, clip) | `[a-z][a-z0-9_-]*` | within its parent item list |
| track `id` (profile) | `[a-z][a-z0-9_-]*` | within its parent |
| effect `id` | `[a-z][a-z0-9_-]*` | within its owning item |
| operation `id` | `[a-z][a-z0-9_-]*` | within one batch request |
| basis `id` | `[a-z][a-z0-9_-]*` | issued by the editor that took the basis |

The placement path of a use is `<track-id>/<item_id>` in the film:
`picture/u1`, `picture/u2`, `sound/u2`, and so on. Paths, never display
names, address writes.

### 3.4 Locators

A member `locator` is either:

- a document-relative path: non-empty, no leading `/`, no URL scheme, no
  backslash, and no `..` segment. It resolves against the document base,
  never the working directory. Absolute paths are invalid in the portable
  profile (`INVALID_SCHEMA`); resolving a `..` escape is refused at
  admission (Section 9).
- a managed ID: `managed:` followed by `[A-Za-z0-9][A-Za-z0-9._-]*`. A
  managed ID resolves only through its named resolver, with no path
  fallback.

Exactly one locator form is present per member. A locator finds candidate
bytes; it grants no execution, filesystem, or network rights by itself.

## 4. Editable view: field catalogue

Field order in JSON objects is not significant. Every object must contain
exactly the fields catalogued for it, except that catalogued optional
fields may be absent and extension data must use the envelope of
Section 10.2. Any other field is `INVALID_SCHEMA`.

### 4.1 Document

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | exactly `0` |
| `profile_id` | string | yes | exactly the Section 1 value |
| `otio_version` | string | yes | exactly `0.18.1` |
| `document_id` | string | yes | Section 3.3 grammar |
| `title` | string | no | display only; never selects |
| `clock` | object | yes | Section 4.2 |
| `definitions` | array | yes | at least one; Section 4.4 |
| `defaults` | array | yes | movable default per definition and family; Section 4.5 |
| `film` | object | yes | Section 4.6 |

### 4.2 Clock

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `fps` | rational, `frames_per_second` | yes | must be positive |
| `sample_rate` | integer | yes | PCM samples per second per channel; must be positive |

The tiny example clock is 24 fps and 48000 Hz, so one frame is exactly
2000 samples per channel (48000 / 24).

### 4.3 Member

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `id` | string | yes | Section 3.3 grammar |
| `locator` | string | yes | Section 3.4 |
| `digest` | string | yes | `sha256:` + 64 lowercase hex digits, over this member's bytes |
| `frames` | rational, `frames` | yes | available picture length; must be positive |
| `sample_rate` | integer | yes | must equal the document clock `sample_rate` |

A member supplies both families (picture frames and PCM audio of the same
source range) in this profile. Its digest is the expected digest that
selection records may claim (Section 8).

### 4.4 Definition revision

Each element of `definitions` is one definition revision. The pair
`(id, revision)` is its unique key (Section 7).

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `id` | string | yes | definition identifier |
| `revision` | integer | yes | positive; selects recorded structure |
| `members` | array | yes | at least one; Section 4.3 |
| `body` | object | yes | Section 4.7 |
| `selections` | array | no | composition selections; Section 8.2 |
| `extensions` | object | no | Section 10.2 |

### 4.5 Defaults

Each element of `defaults` is one movable default:

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `definition` | string | yes | a definition `id` |
| `family` | string | yes | `picture` or `audio` |
| `revision` | integer | yes | a recorded revision of that definition |
| `member` | string | yes | a member of that revision |

At most one default may exist per `(definition, family)`; two differing
defaults for one `(definition, family)` are `CONFLICTING_SELECTION`
refused whole (Section 8). A definition and family with no default, no
selection, and no pin resolves as `UNRESOLVED` (Section 8.3), never by
guessing.

### 4.6 Film

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `id` | string | yes | `film` in this profile |
| `duration` | rational, `frames` or `seconds` | yes | declared track length; Section 6.3 |
| `selections` | array | no | document selections; Section 8.2 |
| `extensions` | object | no | Section 10.2 |
| `items` | array | yes | ordered uses and gaps; Section 4.8 |

The film projects to exactly two tracks, in this order: `picture`
(picture family, sequential, the sole picture layer) and `sound` (audio
family, PCM). Both tracks carry the same items at the same positions.

### 4.7 Definition body

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `items` | array | yes | ordered clips and gaps; Section 4.8 |

A body is one implicit sequential track. Its length is the sum of its item
durations composed with speeds (Section 6.1); there is no separate declared
body length to contradict it.

### 4.8 Items: clips, uses, gaps

Items in the film `items` are `use` or `gap`. Items in a body `items` are
`clip` or `gap`. Any other `kind`, or a `use` inside a body, is
`NESTING_TOO_DEEP` or `INVALID_SCHEMA` as ruled in Section 6.4.

Common fields:

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `item_id` | string | yes | Section 3.3 grammar; unique within the parent list |
| `kind` | string | yes | `use`, `clip`, or `gap` |
| `status` | string | no | `output` (default when absent), `draft`, or `guide`; Section 6.5 |
| `extensions` | object | no | Section 10.2 |

`clip` fields (body items only): `member` (string, required; a member of
the enclosing definition revision), `in`, `duration`, `speed` (Section 4.9),
and `effects` (optional; Section 9.1).

`gap` fields: `duration` (rational, required; Section 6.3). A gap carries
no member, no selection, and no effects in this profile.

`use` fields:

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `name` | string | no | display name only; never selects |
| `definition` | string | yes | definition `id` this use refers to |
| `in` | rational | yes | in-point in the selected definition body; Section 4.9 |
| `duration` | rational | yes | authored length in parent time; Section 4.9 |
| `speed` | rational `multiplier` | yes | must be positive (Section 6.2) |
| `pins` | array | no | local pins; Section 8.2 |
| `selections` | array | no | local selections; Section 8.2 |
| `note` | string | no | annotation text; Section 10.1 |
| `effects` | array | no | Section 9.1 |

### 4.9 Time fields on items

| Field | Unit | Rule |
| --- | --- | --- |
| `in` | `frames` or `seconds` | start offset inside the referenced body (clip: inside its member) |
| `duration` | `frames` or `seconds` | length in parent (placing) time, before speed composition |
| `speed` | `multiplier` | positive rational; `1` means real time |

Reversed or invalid time is `INVALID_TIME` before any division or
rounding, in all cases (Section 6.2). In particular a negative `duration`,
a nonpositive `speed`, or an `in` plus composed duration that runs before
its start is invalid; no `hold` field exists in this profile to rescue it.

### 4.10 Selection records

Selection records share `family` (`picture` or `audio`, required) and are
shaped by where they live (Section 8.2):

| Record | Lives on | Fields |
| --- | --- | --- |
| pin | use `pins` | `family`, `definition`, `revision`, `member`; optional `digest` |
| local selection | use `selections` | `family`, `member` |
| composition selection | definition revision `selections` | `family`, `member` |
| document selection | film `selections` | `family`, `definition`, `revision`, `member` |
| family default | document `defaults` | `definition`, `family`, `revision`, `member` |

A pin `digest`, when present and non-`null`, must match
`^sha256:[0-9a-f]{64}$`. A pin `digest` present with value `null` is a
claimed digest pin without a digest: `MISSING_DIGEST` (Section 8.3). An
absent pin `digest` claims nothing; the member's own recorded digest
(Section 4.3) is still reported by the resolver.

## 5. OTIO profile document

### 5.1 Shape

The profile document is one OTIO 0.18.1 `SerializableCollection.1` whose
children are exactly:

1. one `Timeline.1` (the film), and
2. one `Stack.1` per definition revision (the body of that revision).

Mapping from the view (Section 4) to the profile document:

| View | OTIO 0.18.1 |
| --- | --- |
| document | `SerializableCollection.1` named by `title` (or `document_id` if no title) |
| film | `Timeline.1`: track `picture` (kind `Video`), then track `sound` (kind `Audio`); each track holds the film items in order |
| use | `Clip.1` on both film tracks, sharing `item_id` as `name`, with `source_range` and profile data in `metadata.p` (Section 5.2) |
| authored gap | `Gap.1` with matching `source_range` |
| derived trailing gap | `Gap.1` appended to both tracks when Section 6.3 derives one |
| definition revision | one `Stack.1` named `<definition>@<revision>` (for example `cafe@7`) with one track (`kind` `Video`) holding its body items |
| clip | `Clip.1` whose media reference is an `ExternalReference.1` |
| member | the clip's `ExternalReference.1`: `target_url` is the locator (Section 3.4), `available_range` start 0 and duration `frames`, and the member digest in `metadata.p` |
| clock | `fps` in every `RationalTime` (Section 5.3); duration metadata in `Timeline` `global_start_time` is not used |

A definition body item `in`/`duration`/`speed` composes into the clip
`source_range` exactly as Section 6.1 composes the view; the writer, not
the editor, performs that construction. Stock readers see clips and gaps
but cannot infer pin-versus-follow, the selected body, black fill, or
conflict policy; those facts live in `metadata.p` and are profile claims,
with a loss report on interchange (Section 10.3).

### 5.2 `metadata.p`

Profile rules live in typed `metadata.p` objects (the key `p` inside the
OTIO `metadata` object of the relevant item). The catalogue is:

- `SerializableCollection.metadata.p`: `{schema_version, profile_id,
  otio_version, document_id, clock}` exactly as in the view.
- `Timeline.metadata.p`: `{defaults, selections}` (document selections;
  film `duration` and `id`).
- `Stack.metadata.p`: `{definition, revision, members}` where `members`
  is the Section 4.3 array for that revision.
- `Clip.metadata.p` (film use): `{item_id, kind: "use", definition, in,
  duration, speed, pins, selections, note, effects, extensions}` — the
  Section 4.8 use fields that stock OTIO cannot represent natively.
- `Clip.metadata.p` (body clip): `{item_id, kind: "clip", member}`.
- `Gap.metadata.p`: `{item_id, kind: "gap", derived}` where `derived` is
  `true` only for the Section 6.3 trailing gap.

Unknown optional data in a profile document is preserved under
`metadata.p.extensions` using the Section 10.2 envelope. Stock OTIO has
no shared-definition identity, digest pin, basis/stale guard, or
ambiguous-name refusal, so the profile checker must close those gaps
(Section 7): divergent bodies, duplicate IDs, and over-range trims load
silently without the profile and must not load with it.

### 5.3 Writer-constructed rates (`RationalTime`)

Serialisation repeats rate literals in many places. In this profile the
writer constructs, and the checker verifies, every one of these
`RationalTime` values from the document clock; a raw clock edit in the
profile document that leaves any of them inconsistent is invalid:

- each clip `source_range.start_time` and `source_range.duration`;
- each clip media-reference `available_range.start_time` and
  `available_range.duration`;
- each gap `source_range.start_time` and `source_range.duration`;
- the timeline track `global_start_time` when present.

Every such `rate` must equal the document `fps` exactly (same rational
value). The view never carries rates per item, so a view edit can never
desynchronise them; the writer regenerates them on every write.

### 5.4 Interchange beyond OTIO JSON

The sampled install offered `otio_json` only. AAF, EDL, and XML behaviour
is unclaimed by this freeze. An interchange export that cannot carry
profile facts reports each loss explicitly under Section 10.3 and is
never labelled editable or lossless. A flattened export is never an
editable document.

## 6. Time, composition, gaps, nesting, status

### 6.1 Composition and quantisation

Portable clocks use exact rational seconds and rates internally. To find
the source position inside a member at parent time `t`:

```text
body_position = use.in + (t - placement_start) * use.speed
member_position = clip.in + (body_position - clip_start) * clip.speed
```

applied through each ancestor in order (here at most one definition
level). Coverage is the intersection of every ancestor's interval with
the placement interval. Each shared absolute boundary is quantised once,
after composition, to the nearest frame, ties toward later time; PCM
sample boundaries likewise to the nearest sample. Numbered media take
the floor of the mapped source frame at each active frame start, anchored
to the quantised placement start. One hundred single-frame increments
equal one 100-frame move: rounding happens once per boundary, never per
step. Nothing is clamped (Section 8.3).

With the tiny example clock (24 fps, speeds 1), frame arithmetic is exact:
`u1` enter-at source 24 gives `source = 24 + (t - start)`.

### 6.2 Invalid time

Reversed or invalid time is `INVALID_TIME` before any division or
rounding, in all cases, with or without any legacy `hold` value. This
deliberately differs from pinned legacy behaviours (a Python mirror that
rejects reversed bounds only without `hold`, and a TypeScript reader that
returns a positive duration for reversed bounds). The portable profile
also rejects nonpositive `speed` and negative `hold` (a `hold` may only
appear as preserved extension data in this profile; its presence never
rescues a reversed bound) as `INVALID_TIME`. Legacy clocks are preserved
on import and changed endpoints are reported; a publication is never
silently reinterpreted.

### 6.3 Gaps

A film track is sequential. Placement starts are cumulative sums of item
durations (composed with speed) in item order, in parent time. An
authored `gap` item occupies its `duration` and requests no media.

If the authored items sum to less than the declared film `duration`, one
derived trailing gap fills `[sum, film.duration)`. Its `item_id` is
`gap/trailing` and it is marked derived (Section 5.2). If the items sum
to more than the declared duration, the document is `INVALID_TIME`. The
derived gap is not authored data: trimming the last use back up removes
it, and no edit may address it directly.

Black output for a picture gap holds only for the sole picture layer in
the profiled sequential track — exactly the Section 4.6 `picture` track.
An audio gap is silence. A gap is never filled by extending a neighbouring
clip.

### 6.4 One nested level

Nesting depth counts definition references from the film: film use →
definition body is depth 1; a body clip → member is media, not a further
definition level. A definition body must not contain a `use`, and a body
clip must not reference another definition. Depth greater than 1 is
`NESTING_TOO_DEEP`. A cycle in nested references is `REFERENCE_CYCLE`
(reachable in profile documents that violate the body rule; the checker
reports the cycle rather than recursing). No winner is chosen by position
in any conflict.

### 6.5 Effective status

Each item may carry `status`: `output`, `draft`, or `guide`. The effective
status is the first explicit value on the item itself, else on its parent
track or body, else `output`. Only `output` contributors render or count
toward a complete render; `draft` and `guide` content never extends
output length. Status selects no member and never insulates identity.

## 7. Identity indexing and error precedence

Definitions are indexed by `(definition, revision)` before any use
resolves. The key must be unique. Two bodies under one key are refused
before resolution, whatever their content:

- differing bodies are `DEFINITION_CONFLICT` with
  `"kind": "conflicting_duplicate"`;
- an exact repeat of the same body (deep JSON equality of the two
  definition objects) is still refused, with the same code and
  `"kind": "identical_duplicate"`, never silently deduplicated and never
  resolved by order.

Duplicate `item_id` values within one parent list, duplicate member `id`
values within one revision, and duplicate effect `id` values within one
item are `DUPLICATE_ID`. A cycle is `REFERENCE_CYCLE`.

Validation runs in this frozen precedence; an earlier stage's failure is
reported and later stages are not attempted for the affected document:

1. **Structure** — `INVALID_SCHEMA`: wire shape, rational grammar,
   identifier grammar, locator form, catalogue fields, and the exact
   `schema_version` / `profile_id` / `otio_version` values.
2. **Definition identity** — `DEFINITION_CONFLICT` for duplicated
   `(definition, revision)` keys, checked before any other identity rule
   and before any resolution.
3. **Local identity** — `DUPLICATE_ID` for duplicated `item_id`, member
   `id`, or effect `id` within their scope; `CONFLICTING_SELECTION` for
   two differing defaults of one `(definition, family)` (Section 4.5).
4. **References** — `REFERENCE_CYCLE`, then `NESTING_TOO_DEEP`.
5. **Time** — `INVALID_TIME` (Section 6.2), including item sums exceeding
   the declared film duration (Section 6.3).
6. **Capability** — `UNSUPPORTED_EFFECT`, `UNSUPPORTED_PRODUCER`
   (Section 9). These block rendering claims, not inspection or
   resolution, and are reported separately from stages 1–5 and 7.
7. **Resolution** — per placement and family, in track order then item
   order: `CONFLICTING_SELECTION` (two differing records at one scope),
   `MISSING_DIGEST`, `DIGEST_MISMATCH`, `UNRESOLVED`,
   `RANGE_EXCEEDS_MEMBER` (Section 8.3). Resolution never falls through
   on failure and never clamps.

Within a stage, diagnostics are sorted lexicographically by
`(path, code)` and then by the JSON serialisation of `actual`, so the
same document always yields byte-identical diagnostic lists. One
diagnostic is emitted per duplicated `(definition, revision)` key; its
`paths` list names every occurrence path, sorted.

## 8. Resolution

### 8.1 Selection precedence

Selection is per placement and per family. First present wins, and failure
never falls through to the next level:

```text
local-pin > local-selection > composition-selection
  > document-selection > family-default
```

Noise that selects nothing: trim, offset (`in`), position, speed, gain,
status, and `note` never insulate identity and never select a member.

### 8.2 Operational algorithm

For a use `U` of definition `D` and family `F`:

1. **Local pin.** If `U.pins` holds records for `F`: exactly one distinct
   `(definition, revision, member)` may be present, else
   `CONFLICTING_SELECTION`. That record wins; source `local-pin`; basis
   revision is the pin's revision.
2. **Local selection.** Else if `U.selections` holds a record for `F`
   (same uniqueness rule): definition `D`, member from the record,
   revision from the current family default for `(D, F)` if one exists,
   else `UNRESOLVED`. Source `local-selection`.
3. **Composition selection.** Else determine the candidate revision `R`:
   the document-selection revision for `(D, F)` if present, else the
   family-default revision for `(D, F)`. If definition revision `R`
   carries `selections` for `F`, that member wins within `R`; source
   `composition-selection`; basis revision `R`. A composition selection
   changes the member only, never the revision.
4. **Document selection.** Else if the film `selections` hold a record for
   `F` naming definition `D`: source `document-selection`; basis revision
   is the record's revision.
5. **Family default.** Else the document `defaults` record for `(D, F)`:
   source `family-default`. If none of steps 1–5 applies, the placement
   is `UNRESOLVED` with cause `no-selection`.

Steps 3–5 need a candidate revision; if neither a document selection nor
a family default supplies one and step 3 has not fired, the result is
`UNRESOLVED` with cause `no-selection`. Every admitted resolution reports
placement, family, member, digest or none, selection source, status, and
basis revision, so a reader can answer "why this asset?".

### 8.3 Failures: no fall-through, no clamping

- The selected `(definition, revision, member)` does not exist:
  `UNRESOLVED` (cause `missing-definition`, `missing-revision`, or
  `missing-member`). The next precedence level is not tried.
- A pin record claims a digest (`"digest"` present) with value `null`:
  `MISSING_DIGEST`. The placement stays `UNRESOLVED`; publication and
  complete render of that placement are refused; parse, inspect, and
  format still work.
- A pin `digest` differs from the selected member's recorded digest:
  `DIGEST_MISMATCH`, placement `UNRESOLVED`, no fall-forward.
- The composed source range is not within the selected member's available
  range `[0, member.frames)` (and the corresponding body range): the
  resolution fails `RANGE_EXCEEDS_MEMBER`. Nothing is clamped, trimmed
  silently, or padded.
- A required unresolved placement refuses a complete render rather than
  being omitted (`UNRESOLVED` with cause). Alternatives must match role
  and supply the requested source range or fail the same way.

Unresolved placements are reported, in resolver output, with `member:
null`, `digest: null`, `source_range: null`, a status of `unresolved`,
and the diagnostic code. They never borrow another member's range.

### 8.4 Resolver result shape (exact)

The resolver emits one result per placement per family, in track order
(`picture`, then `sound`), then item order. Each result is exactly:

```json
{
  "placement": "picture/u1",
  "family": "picture",
  "definition": "cafe",
  "revision": 7,
  "member": "A",
  "digest": "sha256:7e3a7400e6b4ad374e557d1e808dd69a8d3a25f48bf413f9fee353bd42c46b8f",
  "selection_source": "local-pin",
  "status": "resolved",
  "source_range": {
    "start": {"num": "24", "den": "1", "unit": "frames"},
    "duration": {"num": "72", "den": "1", "unit": "frames"},
    "unit": "frames"
  }
}
```

`source_range` is the composed range inside the selected member
(Section 6.1), quantised once per boundary. `status` is `resolved` or
`unresolved`; an unresolved result adds `"code"` with the Section 8.3
code and sets `revision`, `member`, `digest`, and `source_range` to
`null` (fields present, values `null`).

A name query is a read, not a selection: resolving display name `Café`
returns the results for every use whose `name` is `Café`, in placement
order — here `picture/u1` and `picture/u2` with their ranges. A write
addressed by name instead of placement path is `AMBIGUOUS_TARGET` when
the name matches more than one placement, and `UNRESOLVED` when it
matches none; a name matching exactly one placement is still not a path
and is refused as `AMBIGUOUS_TARGET` with the single matching path as the
remedy, because writes require paths (Section 12).

### 8.5 The Café twice trace (normative)

Definition `cafe`, plate A at revision 7, frames `[0,96)`. Both uses enter
at source 24 at speed 1 (`multiplier` 1). Hence every source position is
`24 + (parent time − placement start)`, and durations map 1:1.

**Before** (default is revision 7 member A; no pin; durations 72 and 72):

| Placement | Film range | Source range | Member | Selection source |
| --- | --- | --- | --- | --- |
| `picture/u1` | `[0,72)` | `[24,96)` | A (rev 7) | `family-default` |
| `picture/u2` | `[72,144)` | `[24,96)` | A (rev 7) | `family-default` |

No gap. Score `[0,144)` = 6 seconds at 24 fps = 288,000 samples per
channel (144 × 2000). Frames 71 and 72 read source 95 and 24.

**Batch 1** (Section 12): pin `u1` to revision 7 member A for both
families (`local-pin`), then advance the `cafe` default for both families
to revision 8 member B. **Batch 2**: trim `u2` only, duration 72 → 60.
`u2` alone carries `note: "two visits"` and opaque
`extensions: {"vendor.extra": {"k": [0, false, "é"]}}` throughout;
before and after, those facts are preserved verbatim.

**After** — this is `examples/tiny.json`:

| Placement | Film range | Source range | Member | Selection source |
| --- | --- | --- | --- | --- |
| `picture/u1` | `[0,72)` | `[24,96)` | A (rev 7) | `local-pin` |
| `picture/u2` | `[72,132)` | `[24,84)` | B (rev 8) | `family-default` |
| `picture/gap/trailing` | `[132,144)` | — | — (black) | derived (Section 6.3) |

The audio family (`sound/u1`, `sound/u2`, `sound/gap/trailing`) mirrors
the picture members, ranges, and sources; the audio gap is silence.
Frame probes after the trim: 71 → `u1` source 95; 72 → `u2` source 24;
131 → `u2` source 83; 132 → black. Samples per channel after: `u1`
144,000 + `u2` 120,000 + silence 24,000 = 288,000 over the declared
`[0,144)`; contributed (non-gap) samples are 264,000. Before, both uses
contributed 144,000 each. A reader needs only Sections 3–8 to derive
every identity and time in these tables; Section 8.5 is the worked
instance, not an extra rule.

## 9. Effects and producers

### 9.1 Effects boundary

Effects attach to a use, clip, or track item as a list of records:

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `id` | string | yes | unique within the owning item |
| `kind` | string | yes | admitted kinds below |
| `family` | string | yes | `picture` or `audio` |
| `value` | rational | yes | `linear` for `gain` |
| `enabled` | boolean | yes | `false` effects are inert but preserved |

Admitted effect kinds in this profile: `gain` (audio only, unit
`linear`). An effect never changes selection, identity, timing, or sample
counts; gain scales sample values when rendered and selects no member.
Any other `kind` is an unknown required feature: inspection and
resolution still succeed, the declaration stays in the document, and the
capability stage reports `UNSUPPORTED_EFFECT`, which blocks a renderer
claim for the affected placement. Removing or rewriting an unknown effect
without the Section 10 preservation rule is refused.

### 9.2 Producer safety (boundary only)

Opening, parsing, inspecting, searching, formatting, editing, and
validating never import, probe, install, fetch, or execute referenced
code and never resolve media. Resolution and invocation happen only in an
explicitly admitted context (a named resolve query, render, publish, or
export). Admission resolves document-relative paths from the declaring
document or an explicit base and managed IDs through their named
resolver with no path fallback, rejects escapes including symlinks
outside the authorised root, and verifies kind, grant, immutable
revision, and digest for code, dependencies, and inputs. A reference
grants no execution, filesystem, or network rights; denial launches
nothing and writes nothing (`EXECUTION_DENIED`). This freeze defines no
producer invocation wire shape beyond that boundary; producer
requirements remain declarative data inside extensions until a later
freeze admits a kind. Sequence-only sources report `UNSUPPORTED_SEEK` on
direct random access at the capability stage.

## 10. Unknown data, annotations, interchange losses

### 10.1 Annotations

`note` on a use is the frozen annotation field: a plain string, absent
when there is no annotation. Absent, empty string, and any present text
are three distinct states; an editor must not invent, drop, or move a
note between placements. Notes select nothing.

### 10.2 Extension envelope and preservation-or-refusal

Unknown optional data is preserved on rewrite or the edit is refused
before rewriting (`PRESERVATION_REQUIRED`). Inspection may succeed with
unknown data present. In the view, unknown data lives only inside an
`extensions` object:

- keys match `^[a-z][a-z0-9-]*\.[^.\s].*$` (a namespace prefix, a dot,
  then a non-empty name); `vendor.extra` is the tiny example key;
- values are arbitrary JSON and are preserved verbatim, including the
  distinction between `0`, `false`, `null`, `""`, and `[]`;
- profile field names must not appear as extension keys at the same
  object; a key colliding with a catalogued field of that object is
  `INVALID_SCHEMA`;
- the profile reader never interprets extension values.

An unknown *required* feature (an effect kind outside Section 9.1, or a
producer claim) permits inspection but blocks full validation and
rendering at the capability stage (`UNSUPPORTED_EFFECT` /
`UNSUPPORTED_PRODUCER`); the declaration stays in the document.

### 10.3 Interchange loss report

Every interchange export carries a loss report classifying each profile
fact the target cannot carry natively as exactly one of: `exact` (target
represents it natively), `requires-convention` (carried only by the
Section 5.2 `metadata.p` convention, invisible to stock readers),
`export-only` (present in the export, not round-trippable), or `refused`
(the export is refused). Examples in this profile: pin-versus-follow,
defaults, digests, notes, and `vendor.extra` are at best
`requires-convention` in OTIO JSON and `refused` or `export-only` in
AAF/EDL/XML until proven otherwise (Section 5.4). No export is labelled
editable or lossless unless every fact is `exact`.

## 11. Diagnostics

### 11.1 Diagnostic shape (exact)

Every diagnostic is one JSON object:

```json
{
  "stage": "identity",
  "code": "DEFINITION_CONFLICT",
  "path": "definitions/cafe@7",
  "paths": ["definitions[0]", "definitions[2]"],
  "kind": "identical_duplicate",
  "expected": "unique (definition, revision) key",
  "actual": {"definition": "cafe", "revision": 7, "count": 2},
  "remedy": "keep one body for (cafe, 7) and renumber or remove the other"
}
```

- `stage`: `structure`, `identity`, `references`, `time`, `capability`,
  `resolution`, or `operation` (Section 7 stage names 1–7 map in order;
  operation diagnostics arise only from batches, Section 12).
- `code`: one stable code from Section 11.2.
- `path`: the primary JSON path of the fault (`definitions[0]`,
  `film/items[1]/duration`, `film/items[0]/pins[0]/digest`).
- `paths`: present only when several locations share one fault (duplicate
  keys); sorted occurrence paths in document order.
- `kind`: present only for `DEFINITION_CONFLICT`; `identical_duplicate`
  when every body under the key is deep-equal, else
  `conflicting_duplicate`.
- `operation_index`: present only in batch responses (Section 12).
- `expected`, `actual`, `remedy`: always present; `expected` and `actual`
  carry the compared values (rationals in Section 3.1 wire form).

Diagnostics are deterministic: same input document, byte-identical list
(Section 7 ordering). A diagnostic never carries credentials, absolute
host paths, or file contents.

### 11.2 Code catalogue

| Code | Stage | Meaning | Remedy |
| --- | --- | --- | --- |
| `INVALID_SCHEMA` | structure | wire, grammar, catalogue, version, or locator violation | fix the named field |
| `DEFINITION_CONFLICT` | identity | duplicated `(definition, revision)` key, identical or conflicting | keep one body per key |
| `DUPLICATE_ID` | identity | duplicated local identifier in its scope | rename or remove the duplicate |
| `CONFLICTING_SELECTION` | identity, resolution | differing records at one scope or conflicting defaults | keep one record per scope and family |
| `REFERENCE_CYCLE` | references | cycle in nested references | break the cycle |
| `NESTING_TOO_DEEP` | references | more than one definition level | flatten to one level |
| `INVALID_TIME` | time | reversed/invalid bounds, nonpositive speed, negative hold, overlong sum | correct the named time field |
| `UNSUPPORTED_EFFECT` | capability | effect kind outside Section 9.1 | remove it or use a conforming renderer claim without it |
| `UNSUPPORTED_PRODUCER` | capability | producer claim this profile cannot admit | strip the claim for a render claim |
| `UNSUPPORTED_SEEK` | capability | direct access to a sequence-only source | use bounded replay or materialise |
| `MISSING_DIGEST` | resolution | claimed digest pin without a digest | supply the member digest or drop the claim |
| `DIGEST_MISMATCH` | resolution | claimed digest differs from the member digest | re-pin with the member digest |
| `UNRESOLVED` | resolution | no selection, or selected target missing | add a selection or the target |
| `RANGE_EXCEEDS_MEMBER` | resolution | composed range outside the member | trim the placement within the member |
| `STALE_BASIS` | operation | expected reads no longer match the basis | re-inspect and reissue the batch |
| `INVALID_RANGE` | operation | operation parameters geometrically invalid | correct the operation fields |
| `MISSING_MEDIA` | operation | operation target does not exist | retarget to an existing placement |
| `AMBIGUOUS_TARGET` | operation | write addressed by an ambiguous or non-path name | address the placement path |
| `PRESERVATION_REQUIRED` | operation | rewrite would discard unknown data | keep the data or refuse the edit |
| `EXECUTION_DENIED` | operation | admission refused (Section 9.2) | admit explicitly or do not invoke |

## 12. Guarded batch operations

Edits run as one versioned batch against an immutable basis. A preview
issues no receipt and leaves the input untouched. Checks run against the
inspected basis: a stale target is `STALE_BASIS` preserving the newer
value; an invalid later operation (`INVALID_RANGE` or `MISSING_MEDIA`)
refuses the whole batch with no partial write. The batch response echoes
the basis and each request ID and returns outcome, scoped changed IDs,
the proposed patch or normalised result, diagnostics, and omissions.
Transport size alone never proves the right edit: responses must name
scoped IDs, starts, and windows, because a wrong-target trim can produce
identical OTIO report bytes with the wrong placement moved.

### 12.1 Batch request shape (exact)

```json
{
  "schema_version": 0,
  "profile_id": "provisional.open-timeline/otio-profile@0",
  "basis": {"document_id": "doc/cafe-twice", "basis_id": "b1"},
  "clock_policy": {"fps": {"num": "24", "den": "1", "unit": "frames_per_second"}},
  "operations": [
    {"id": "op1", "op": "set_pin", "target": "picture/u1",
     "family": "picture", "definition": "cafe", "revision": 7,
     "member": "A", "digest": "sha256:…"}
  ],
  "expected_reads": [
    {"path": "film/items[1]/duration",
     "value": {"num": "60", "den": "1", "unit": "frames"}}
  ]
}
```

- `operations` is ordered; each entry has a stable unique `id`.
- `expected_reads` lists `{path, value}` pairs read at the basis. Any
  mismatch before applying operations is `STALE_BASIS` for that path and
  the batch is refused whole.
- `target` is always a placement path (Section 3.3), never a display name.

### 12.2 Operation catalogue

| `op` | Fields besides `id`, `op`, `target` | Effect |
| --- | --- | --- |
| `trim_use` | `duration` (rational), `expected_duration` (rational) | set the use duration; mismatch of `expected_duration` is `STALE_BASIS` |
| `set_pin` | `family`, `definition`, `revision`, `member`, optional `digest` | add or replace the local pin for that family |
| `clear_pin` | `family` | remove the local pin for that family |
| `set_default` | `definition`, `family`, `revision`, `member` | move the movable default (no `target`; `target` is `null`) |
| `annotate` | `note` (string or `null` to remove) | set or remove the use annotation |

An operation targeting a missing placement is `MISSING_MEDIA`; parameters
that are geometrically invalid (for example a negative trim duration) are
`INVALID_RANGE`; a name used as `target` is `AMBIGUOUS_TARGET`
(Section 8.4). The first failing operation, in request order, refuses the
whole batch; diagnostics carry its `operation_index`.

The Café trace batches (Section 8.5) in wire form: batch 1 is two
`set_pin` operations on `picture/u1` (picture, then audio; revision 7,
member A, digest of A) followed by two `set_default` operations for
`cafe` (picture, then audio; revision 8, member B). Batch 2 is one
`trim_use` on `picture/u2` with `duration` 60 frames and
`expected_duration` 72 frames (`sound/u2` follows by construction — both
tracks carry the same item). Applying batch 1 then batch 2 to the
"before" document yields exactly `examples/tiny.json` after normalisation.

### 12.3 Batch response shape (exact)

```json
{
  "schema_version": 0,
  "profile_id": "provisional.open-timeline/otio-profile@0",
  "basis": {"document_id": "doc/cafe-twice", "basis_id": "b1"},
  "status": "refused",
  "results": [
    {"id": "op1", "status": "refused", "changed_ids": [],
     "diagnostics": [
       {"stage": "operation", "code": "STALE_BASIS", "operation_index": 0,
        "path": "film/items[1]/duration",
        "expected": {"num": "72", "den": "1", "unit": "frames"},
        "actual": {"num": "60", "den": "1", "unit": "frames"},
        "remedy": "re-inspect and reissue the batch"}
     ]}
  ],
  "patch": null,
  "omissions": []
}
```

- `status` is `applied`, `previewed`, or `refused`. A refusal applies
  nothing: `patch` is `null` and every `changed_ids` list is empty, even
  when an earlier operation in the batch was valid.
- On `applied` or `previewed`, each result lists its scoped
  `changed_ids` (placement paths, plus `defaults/cafe/picture`-style IDs
  for `set_default`), and `patch` is the normalised view diff (paths and
  before/after values) sufficient to reopen the edit. `previewed`
  (dry-run) issues no receipt and leaves the input untouched.
- `omissions` lists facts the response could not carry (Section 10.3
  classes), each as `{path, class}`; it is empty when nothing is omitted.

## 13. Capability table

Claims are per capability. Statuses: `supported` (this freeze defines the
wire shape and the checker rule), `export-only`, `refused`, `unclaimed`.

| Capability | Claim |
| --- | --- |
| **Reader**: parse view `.json` without execution | supported |
| **Reader**: parse OTIO 0.18.1 profile `.otio` without execution | supported (stock opens it; profile reader resolves) |
| **Reader**: inspect placements, ranges, samples | supported |
| **Reader**: format (re-emit normalised view) | supported, preserve-or-refuse (Section 10.2) |
| **Editor**: guarded atomic batches (Section 12) | supported (shape frozen; implementation later) |
| **Editor**: hand edit ≡ batch diff on reopening | supported as a rule |
| **Validator**: structure and identity stages | supported |
| **Validator**: time stage (rational clocks, gaps) | supported |
| **Validator**: capability stage reported separately | supported |
| **Validator**: resolution per placement and family | supported |
| **Renderer**: declared subset = `gain` effect only, one nested level, local references | supported as a claim boundary; implementation later |
| **Renderer**: complete render with any unresolved required placement | refused |
| **Renderer**: unknown effect or producer claim present | refused for that placement (`UNSUPPORTED_EFFECT` / `UNSUPPORTED_PRODUCER`) |
| Interchange: OTIO JSON export with loss report | export-only / requires-convention per fact (Section 10.3) |
| Interchange: AAF, EDL, XML | unclaimed until proven (Section 5.4) |
| Producers: Python and JavaScript producers | unclaimed by this freeze (Section 9.2 boundary only) |
| Packages, retained process, browser/WASM, native bindings | unclaimed; deferred |

A reader without a producer still inspects and formats; it reports
inability to render completely rather than omitting placements.

## 14. Intended CLI shape (frozen names, no implementation yet)

One Python reference implementation will expose one console entry point,
`open-timeline`. Subcommand shape is fixed by this record; no invocation
below exists at this freeze, and `batch` is the Section 12 contract (one
JSON request on stdin, one JSON response on stdout, fresh process per
batch in version 0):

```text
open-timeline validate examples/tiny.json --json
open-timeline format examples/tiny.json --check
open-timeline inspect examples/tiny.json --at 72 --json
open-timeline edit examples/tiny.json --ops ops.json --dry-run --json
open-timeline render examples/tiny.json --range 0..144 --out out/
open-timeline capabilities --json
open-timeline batch examples/tiny.json
```

## 15. Conformance checklist for this freeze

`tests/test_contract.py` must show, from `examples/tiny.json` and this
contract alone:

1. the example is a valid versioned view (Sections 1, 3, 4);
2. both identical and conflicting duplicate `(definition, revision)`
   pairs are rejected before resolution, with a deterministic diagnostic
   distinguishing the two kinds (Section 7);
3. the Section 8.5 before/after identities, film ranges, source ranges,
   frame probes, and sample counts (Sections 6, 8);
4. resolver precedence, no fall-through, and no clamping (Section 8);
5. every diagnostic code in Section 11.2 is catalogued here and the
   error precedence of Section 7 holds on mixed-fault documents;
6. unknown extension data and notes survive verbatim, and unsupported
   effects surface at the capability stage only (Sections 9, 10).

Any freeze change that needs a parallel authoring document, silently
drops unknown data, or accepts invalid data merely because stock OTIO can
open it contradicts OCD-6 and must return to the orchestrator before
implementation.

