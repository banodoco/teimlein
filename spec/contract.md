# Open Timeline — constrained OTIO profile contract (OCD-7 freeze)

Status: frozen for OCD-7. Branding is provisional: "Open Timeline", the
program name `open-timeline`, and the profile identifier below may be
renamed only by a new freeze; until then they are the exact wire values.
Conformance is claimed per capability (Section 13), never as one label.
This contract is self-contained. The normative example is
`examples/tiny.json`; the executable checks are `tests/test_contract.py`.
All example data is synthetic. Where this contract and older notes differ,
this contract wins.

## 1. Frozen names and versions

| Name | Frozen value |
| --- | --- |
| Schema version (`schema_version`) | `0` (JSON integer) |
| Profile identifier (`profile_id`) | `provisional.open-timeline/otio-profile@0` |
| OpenTimelineIO pin (`otio_version`) | `0.18.1` (exact string) |
| Python distribution / import (provisional, local only) | `open-timeline` / `open_timeline` |
| Editable view file | one JSON document, extension `.json` (example `tiny.json`) |
| OTIO profile document file | one JSON document, extension `.otio` (example `tiny.otio`) |
| Console program (intended, Section 14) | `open-timeline` |
| Batch protocol version | `0` (same integer as `schema_version`) |

These provisional names imply no registry availability or publication.
Both example filenames identify the same document `doc/cafe-twice`,
title `Café twice`, film `C0`. Only the editable example ships here.

Reject any other `schema_version`, `profile_id`, or `otio_version` with
`INVALID_SCHEMA` (Section 11). No other version is defined by this freeze.
A future version must state its migration rule; nothing is inferred from a
newer-looking value.

## 2. One document, two tracks, two serialisations

There is exactly one authored document per file, with two serialisations
of the same facts:

- **Profile document** (`.otio`): a constrained OpenTimelineIO (OTIO)
  `SerializableCollection` (Section 5). Stock OTIO 0.18.1 opens it; only
  the profile reader resolves pins, defaults, members, and conflicts.
- **Editable view** (`.json`): one compact JSON text view of that profile.
  It carries the same selectors and facts once. It is the hand-editing
  surface, not a parallel authoring document: no fact may exist only in
  the view, and no fact may exist only in the profile document.

The film has independent tracks. The frozen example has a `picture` track
(family `picture`, sequential, the sole picture layer) holding two uses
of definition `cafe`, and a `music` track (family `audio`) holding one
independent score placement. Tracks never mirror each other: an edit, pin,
default, selection, gap, status, note, or effect on one track creates,
moves, and concludes nothing on another track unless an operation
explicitly targets that track (Section 12). In particular, trimming a
picture use never trims, shifts, mutes, or gaps the score; advancing a
picture default never advances a music default; and a score placement
starts at its own `in` (zero for score S in the example), never at a
picture use's offset. A gap belongs to the affected track only.

Separately from each other:

- A **locator** (document-relative file path or opaque managed ID) finds
  candidate bytes. It supplies no bytes by itself.
- An **asset digest pin** (`sha256:` over one member's bytes) verifies
  candidate bytes. Fixing a revision does not freeze floating bytes.
- A **definition revision** selects recorded structure and references.
- A **publication snapshot** freezes per-placement definition revision,
  family, member, digest, and selection source at publication. Reopening
  a publication uses its snapshot and ignores working defaults and pins;
  absent bytes are `UNRESOLVED`, mismatched bytes are `DIGEST_MISMATCH`,
  with no fall-forward. Publication snapshot wire shapes are outside this
  freeze except for the resolver result that records them (Section 8).

A placement (use) refers to a definition; it never copies it. Serialisation
duplicates media-reference objects in OTIO, so shared identity is always
the indexed `(definition, revision)` key (Section 7), never object
identity. A display name never selects: resolving the name `Café` returns
both picture uses (`C0/picture/u1`, `C0/picture/u2`) with ranges, and a
name-only write is `AMBIGUOUS_TARGET` (Section 8.4).

Scope frozen here: one nested level (Section 6.4), precise rational clocks
(Section 6), ordered picture and PCM audio tracks, per-track gaps
(Section 6.3), local references only, inspection, guarded edits
(Section 12). Producer execution, media rendering, and interchange export
are bounded in Sections 9, 13, and 14; none is implemented by this freeze.

## 3. Wire primitives

### 3.1 Rational values

Each authored time, fps, speed and gain is a rational object with exactly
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
  arithmetic. Only native OTIO
  duplicates use binary floating point (Section 5.3). The PCM sample rate
  is a positive integer in hertz (Section 4.2).

Zero, absent, `null`, `false`, and empty string/list/object are distinct
values everywhere. An optional field that is present must have its
catalogued type; `null` for a catalogued field is `INVALID_SCHEMA`, with
the single exception of a claimed digest pin (Sections 7–8: `"digest":
null` on a pin record is `MISSING_DIGEST` at resolution, not a schema
error).

### 3.2 Times and intervals

All intervals are zero-based and half-open: `[start, end)`. The frame at
integer position `t` belongs to the interval with `start <= t < end`.
Authored length, output length, and padded length are separate quantities
and are never conflated: only output contributors render (Section 6.5),
and padded length (for example silence or black fill) never extends
output. Each item time is expressed in its track's native unit family
(Section 6.1): picture items in `frames` or `seconds`; music items in
`frames`, `seconds`, or `samples`.

### 3.3 Identifiers

| Identifier | Grammar | Uniqueness scope |
| --- | --- | --- |
| `document_id` | `doc/` followed by `[a-z0-9]+(-[a-z0-9]+)*` | the document |
| film `id` | `[A-Za-z][A-Za-z0-9_-]*` | the document (example: `C0`) |
| definition `id` | `[a-z][a-z0-9-]*` | per document, across revisions |
| member `id` | `[A-Za-z0-9][A-Za-z0-9_-]*` | within one `(definition, revision)` |
| `item_id` (use, gap, clip) | `[a-z][a-z0-9_-]*` | within its parent item list |
| track `id` | `[a-z][a-z0-9_-]*` | within the film |
| effect `id` | `[a-z][a-z0-9_-]*` | within its owning item |
| operation `id` | `[a-z][a-z0-9_-]*` | within one batch request |
| basis `id` | `[A-Za-z][A-Za-z0-9_-]*` | issued by the editor that took the basis |

The placement path of a use is `<film-id>/<track-id>/<item_id>`:
`C0/picture/u1`, `C0/picture/u2`, `C0/music/score`. Every segment must
satisfy its grammar above; a path with an invalid segment is
`INVALID_SCHEMA` in a document and `MISSING_MEDIA` as an operation target.
Paths, never display names, address writes.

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
| `frames` | rational, `frames` | exactly one of `frames`/`samples` | picture extent; must be positive |
| `samples` | rational, `samples` | exactly one of `frames`/`samples` | audio extent per channel; must be positive |
| `sample_rate` | integer | iff `samples` present | must equal the document clock `sample_rate`; absent with `frames` |

A member supplies exactly one family: a picture member carries `frames`
and no `sample_rate`; an audio member carries `samples` and
`sample_rate`. Plate A and score S are therefore distinct assets, not two
views of one member. A placement of the other family can never resolve to
this member (Section 8.3). The member digest is the expected digest that
selection records may claim (Section 8).

### 4.4 Definition revision

Each element of `definitions` is one definition revision. The pair
`(id, revision)` is its unique key (Section 7); the same `id` recurs
across revisions (`cafe` at 7 and 8) because the id names the stable
definition and the revision names one recorded body.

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

At most one distinct default may exist per `(definition, family)`; two differing
defaults for one `(definition, family)` are `CONFLICTING_SELECTION`
refused whole (Section 8). A definition and family with no default, no
selection, and no pin resolves as `UNRESOLVED` (Section 8.3), never by
guessing. Moving the `cafe` picture default moves picture followers only;
the `score` audio default is a separate record (Section 8.5).

### 4.6 Film and tracks

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `id` | string | yes | Section 3.3 grammar (example: `C0`) |
| `duration` | rational, `frames` or `seconds` | yes | declared length bounding every track; Section 6.3 |
| `selections` | array | no | document selections; Section 8.2 |
| `extensions` | object | no | Section 10.2 |
| `tracks` | array | yes | at least one; Section 4.6.1 |

#### 4.6.1 Track

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `id` | string | yes | Section 3.3 grammar |
| `family` | string | yes | `picture` or `audio` |
| `items` | array | yes | ordered uses and gaps; Section 4.8 |
| `status` | string | no | `output` (default when absent), `draft`, or `guide`; Section 6.5 |
| `extensions` | object | no | Section 10.2 |

The example film `C0` projects to exactly two tracks, in this order:
`picture` (family `picture`) then `music` (family `audio`). Track order
is resolver output order. There is no shared item list: picture items
live only on the picture track and the single score placement lives only
on the music track.

### 4.7 Definition body

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `items` | array | yes | ordered clips and gaps; Section 4.8 |

A body is one implicit sequential track in the family's native clock
(picture bodies in frames, audio bodies in samples in the example). Its
length is the sum of its item durations in parent time (Section 6.1).
Speed changes the source consumed, never this sum. The first member sets
the implicit track family. Body clips refer to members of that family
within this revision. Keep the complete ordered catalogue, even members
unused by any clip or selection.

### 4.8 Items: clips, uses, gaps

Items in a track `items` are `use` or `gap`. Items in a body `items` are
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
the enclosing definition revision), `in`, `duration`, `speed`
(Section 4.9), and `effects` (optional; Section 9.1).

`gap` fields: `duration` (rational, required; Section 6.3). A gap carries
no member, no selection, and no effects in this profile.

`use` fields:

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `name` | string | no | display name only; never selects |
| `definition` | string | yes | definition `id` this use refers to |
| `in` | rational | yes | in-point in the selected definition body; Section 4.9 |
| `duration` | rational | yes | authored length in parent (track) time; Section 4.9 |
| `speed` | rational `multiplier` | yes | must be positive (Section 6.2) |
| `pins` | array | no | local pins; Section 8.2 |
| `selections` | array | no | local selections; Section 8.2 |
| `note` | string | no | annotation text; Section 10.1 |
| `effects` | array | no | Section 9.1 |

`name`, `status`, `note`, `pins`, `selections`, `effects`, and
`extensions` are independently optional: absent means absent, and no
default is invented on reading (Sections 5.2, 10).

### 4.9 Time fields on items

| Field | Unit | Rule |
| --- | --- | --- |
| `in` | picture: `frames` or `seconds`; audio: `frames`, `seconds`, or `samples` | start offset inside the referenced body (clip: inside its member) |
| `duration` | same set as `in` for the owning track/body | length in parent (placing) time, before speed composition |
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

A pin or selection `family` must equal its owning track's family
(`INVALID_SCHEMA` otherwise): a picture use carries picture pins only, and
the score placement carries audio pins only. A pin `digest`, when present
and non-`null`, must match `^sha256:[0-9a-f]{64}$`. A pin `digest` present
with value `null` is a claimed digest pin without a digest:
`MISSING_DIGEST` (Section 8.3). An absent pin `digest` claims nothing; the
member's own recorded digest (Section 4.3) is still reported by the
resolver.

## 5. OTIO profile document

### 5.1 Shape

The profile document is one OTIO 0.18.1 `SerializableCollection.1` whose
children are exactly: one `Timeline.1` (the film) and one `Stack.1` per
definition revision (the body of that revision). The writer emits
`Clip.2` clips — the default OTIO 0.18.1 clip schema, with
`media_references` and `active_media_reference_key` (there is no singular
`media_reference` field in this profile) — and `ExternalReference.1` or `MissingReference.1`
media references, `Gap.1` gaps, `Track.1` tracks, `Stack.1` stacks, and
`Timeline.1`. Stock OTIO opens all of these; only the profile reader
resolves pins, defaults, members, and conflicts. Opening a file does
not guarantee playback or full interoperability. Put the film first,
then stacks in definition order. Timeline `tracks` is a `Stack.1` named
`tracks`, with film tracks in order. Each definition stack contains one
unnamed track. Preserve item order. Leave unmapped native fields at
0.18.1 defaults, including null `global_start_time` and empty effects.

### 5.2 Reversible mapping (`metadata.p`)

Native OTIO fields carry what stock readers need (`name`, `source_range`,
track kind, media locator and available range). Every other view fact,
and the presence or absence of every optional view field, lives in typed
`metadata.p` objects (key `p` inside OTIO `metadata`). The mapping is
reversible: view → profile → view reproduces the view exactly, and the
checker cross-verifies every native duplication. Recover the view from
metadata and child order, stripping the gap flags and omitting derived
gaps. Apply Section 7 before using any selected reference. Recompute the
native projection from those facts alone and refuse a mismatch as
`INVALID_SCHEMA` before returning the view. Never use a native reference
to break an identity conflict. If OTIO cannot preserve a metadata value
verbatim, refuse the rewrite with `PRESERVATION_REQUIRED` (Section 10.2).

| View | OTIO 0.18.1 native | `metadata.p` (verbatim view fields) |
| --- | --- | --- |
| document | `SerializableCollection.1`, `name` = `title` if present else `document_id` | collection: `{schema_version, profile_id, otio_version, document_id, title?, clock}` |
| film | `Timeline.1`, `name` = film `id` (`C0`) | timeline: `{film_id, duration, defaults, selections?, extensions?}` (including `film.extensions` iff present) |
| track | `Track.1`, `name` = track `id`, `kind` = `Video` (picture) or `Audio` (audio) | track: `{track_id, family, status?, extensions?}` |
| definition revision | `Stack.1`, `name` = `<definition>@<revision>` (for example `cafe@7`, `cafe@8`, `score@1`), holding one `Track.1` (`kind` by member family) | stack: `{definition, revision, members, selections?, extensions?}` (`members` is the Section 4.3 array verbatim) |
| use | `Clip.2` on its own track only (never mirrored to another track): `name` = display `name` if present else `item_id`; `source_range` = composed range in timeline frames at rate `fps` (Section 5.3); `media_references` = exactly one entry (below); `active_media_reference_key` = resolved member `id` or missing key below | clip: `{item_id, kind: "use", name?, definition, in, duration, speed, pins?, selections?, note?, effects?, status?, extensions?}` — each optional key present iff present in the view |
| clip (body) | `Clip.2` in the stack track: `name` = `item_id`; `source_range` composed as Section 6.1 in timeline frames; one media reference for `member` | clip: `{item_id, kind: "clip", member, in, duration, speed, effects?, status?, extensions?}` |
| member | `ExternalReference.1` at `media_references[<member-id>]`: `target_url` = locator; `available_range` start 0, duration = member extent converted to frames (picture: `frames`; audio: `samples` ÷ samples-per-frame) at rate `fps` | external reference: `{definition, revision, member_id, digest, frames?, samples?, sample_rate?}` mirroring Section 4.3 fields present in the view |
| authored gap | `Gap.1`: `name` = `item_id`; `source_range` duration converted to frames at rate `fps` | gap: `{item_id, kind: "gap", derived: false, duration, status?, extensions?}` |
| derived trailing gap | `Gap.1` appended to the affected track only (Section 6.3) | gap: `{item_id: "gap/trailing", kind: "gap", derived: true}` |

Presence rules (these make optional versus absent reversible):

- `name`: `metadata.p` carries `name` iff the view item carries it. When
  absent, native `Clip.name` is the `item_id` fallback for stock readers;
  when present, native `name` must equal it. Display name never selects
  (Sections 2, 8.4) in either serialisation.
- `status`, `note`, `pins`, `selections`, `effects`, `extensions`,
  `title`: key present in `metadata.p` iff present in the view, value
  verbatim — including empty string, empty list, `0`, `false`, and `null`
  inside extension values (Section 10.2). Stock OTIO silently defaults
  some of these; the profile checker must not.
- `speed`: OTIO has no speed field. It lives only in `metadata.p.speed`;
  the writer folds it into the consumed range (Section 5.3). Stock
  duration and later placement starts can therefore differ at non-unit
  speed. Only the profile retains the authored parent duration.
- Track identity (speaker/track): native track `name` is the view track
  `id` (`picture`, `music`) and `kind` duplicates `family`
  (`Video`/`Audio`); `metadata.p` `{track_id, family}` is authoritative
  and both native fields must agree with it.

Require each stack name to match its metadata key. Reject duplicate
`(definition, revision)` pairs before resolution, including identical
copies (Section 7). A body clip uses its enclosing pair and its own
`member`. A resolved use takes all three IDs from Section 8. Look up
exactly that member within that pair. Check the external reference
against that record, including locator, digest and extent. Reusing a
member ID in another revision is legal.

An unresolved use (including no selection, missing target or failed
digest claim) retains all authored metadata. Use a single
`MissingReference.1` with key and active key `DEFAULT_MEDIA`, empty name
and metadata, null available range and image bounds, no locator. Its
clip range starts at zero and spans the authored parent duration as a
placeholder only. A missing body member uses the same placeholder and
makes an overlapping use unresolved. Never guess a member or infer
source coverage from a placeholder. Inspection and formatting remain
possible. A complete render requiring that media is refused. An external
reference asserts recorded identity only, never that bytes were checked.

### 5.3 Native time projection

Rational metadata is the sole clock authority. Compose exactly before
quantisation. For a body clip use its `in` and `duration × speed`. For a
resolved use intersect its body window with each clip as in Section 6.1,
mapping each intersection to the selected member with that clip's
offset and speed. Use the minimum mapped start and maximum mapped end
as the source envelope. This duplicate cannot describe internal gaps
or cuts. No intersecting clip means `RANGE_EXCEEDS_MEMBER`. Derive the
resolver's rounded boundaries separately (Section 8.4). Member available
ranges and gap source ranges start at zero and span the full extent or
gap duration, including derived gaps named `gap/trailing`.

Convert start and duration separately to exact timeline frames (seconds
× fps, samples × fps / sample_rate). For every `source_range` and non-null
`available_range` emit this shape (first Café use):

```json
{"OTIO_SCHEMA":"TimeRange.1",
 "start_time":{"OTIO_SCHEMA":"RationalTime.1","rate":24.0,"value":24.0},
 "duration":{"OTIO_SCHEMA":"RationalTime.1","rate":24.0,"value":72.0}}
```

Only at this boundary round the exact fps for each `rate` and exact frame
amount for each `value` independently to nearest IEEE 754 binary64, ties
to even. Emit JSON numbers that round-trip to those bits. Zero maps to
positive zero. Refuse overflow, non-finite results and a nonzero value
rounding to zero with `INVALID_TIME` on projection. Reject nonpositive
fps before arithmetic. On read, require finite native numbers, recompute
the identical projection and require bit equality after binary64 parsing
(`INVALID_SCHEMA` on mismatch). Never reconstruct authored time from a
double, use an epsilon, or feed projected fps into frame calculations.

For example, exact 24000/1001 fps projects to `23.976023976023978`.
As an exact decimal this exceeds the rate by 989/500500000000000000.
At 24 fps one sample at 48000 Hz is exactly 1/2000 frame. Its native
`0.0005` is also inexact in binary64. Preserve all original rational
strings and units in both cases.

### 5.4 Interchange beyond OTIO JSON

This freeze claims OTIO JSON only. AAF, EDL, and XML behaviour is
unclaimed. An interchange export that cannot carry profile facts reports
each loss explicitly under Section 10.3 and is never labelled editable or
lossless. A flattened export is never an editable document.

## 6. Time, composition, gaps, nesting, status

### 6.1 Composition and quantisation

Portable clocks use exact rational seconds and rates internally. Each
track and body works in its native unit: picture in frames, audio in
samples per channel. Convert any item time to native units exactly:
`frames` as-is (picture) or × `sample_rate`/`fps` (audio); `seconds` ×
`fps` (picture) or × `sample_rate` (audio); `samples` as-is (audio).
Convert the declared film duration to each track's native unit the same
way. To find the source position inside a member at parent time `t`
(in native units):

```text
body_position = use.in + (t - placement_start) * use.speed
member_position = clip.in + (body_position - clip_start) * clip.speed
```

applied through each ancestor in order (here at most one definition
level). Coverage is the intersection of every ancestor's interval with
the placement interval. Each shared absolute boundary is quantised once,
after composition, to the nearest native unit (frame for picture, sample
for audio), ties toward later time. Numbered media take the floor of the
mapped source frame at each active frame start, anchored to the quantised
placement start. One hundred single-frame increments equal one 100-frame
move: rounding happens once per boundary, never per step. Nothing is
clamped (Section 8.3).

With the tiny example clock (24 fps, speeds 1), picture arithmetic is
exact: enter-at source 24 gives `source = 24 + (t - start)`. The score
placement is independent arithmetic: `in` 0 samples gives
`source_sample = t` for `t` in `[0, 288000)`.

Normative probe media (synthetic; expected-value tests generate exactly
this content, claiming no rendering or decoding):

- Plate A: 96 frames labelled 0 through 95. Label `n` is the distinct
  nonblack solid RGB `(n + 1, 0, 0)`. Black is `(0, 0, 0)`.
- Score S: unity-gain stereo signed 16-bit PCM at 48 kHz, 288000 samples
  per channel. For sample index `n` from zero, left = `(n mod 257) - 128`
  and right = `-left`.

### 6.2 Invalid time

Reject negative in-points or durations and nonpositive fps, speed or
member extents with `INVALID_TIME` before conversion or rounding. Opaque
extension data, including a legacy hold, cannot repair invalid time.
Preserve legacy clocks on import and report changed endpoints.

### 6.3 Gaps (per track)

Each track is sequential. Placement starts are cumulative sums of item
durations (converted to native units without applying speed) in item order.
An authored `gap` item occupies its `duration` on its own track only and
requests no media.

If one track's authored items sum to less than the declared film
duration, one derived trailing gap fills `[sum, film.duration)` on that
track alone. Its `item_id` is `gap/trailing` within that track (placement
for example `C0/picture/gap/trailing`) and it is marked derived
(Section 5.2). If a track's items sum to more than the declared duration,
the document is `INVALID_TIME`. The derived gap is not authored data:
trimming the last use back up removes it, no edit may address it directly,
and deriving it on one track derives nothing on any other track.

Black output for a picture gap holds only for the sole picture layer in
the profiled sequential track — exactly the Section 4.6 `picture` track.
An audio (music) gap is silence. A gap is never filled by extending a
neighbouring clip.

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

Each item and track may carry `status`: `output`, `draft`, or `guide`.
The effective status is the first explicit value on the item itself, else
on its parent track or body, else `output`. Only `output` contributors
render or count toward a complete render; `draft` and `guide` content
never extends output length. Status selects no member and never insulates
identity.

## 7. Identity indexing and error precedence

Definitions are indexed by `(definition, revision)` before any use
resolves. The key must be unique, while the definition `id` alone recurs
across revisions. Two bodies under one key are refused before resolution,
whatever their content:

- differing bodies are `DEFINITION_CONFLICT` with
  `"kind": "conflicting_duplicate"`;
- an exact repeat of the same body (deep JSON equality of the two
  definition objects) is still refused, with the same code and
  `"kind": "identical_duplicate"`, never silently deduplicated and never
  resolved by order.

Duplicate `item_id` values within one parent list (one track's items or
one body's items), duplicate track `id` values within the film, duplicate
member `id` values within one revision, and duplicate effect `id` values
within one item are `DUPLICATE_ID`. A cycle is `REFERENCE_CYCLE`.

Validation runs in this frozen precedence; an earlier stage's failure is
reported and later stages are not attempted for the affected document:

1. **Structure** — `INVALID_SCHEMA`: wire shape, rational grammar,
   identifier grammar, locator form, catalogue fields, member extent
   (exactly one of `frames`/`samples`), pin/selection family matching its
   track, and the exact `schema_version` / `profile_id` / `otio_version`
   values.
2. **Definition identity** — `DEFINITION_CONFLICT` for duplicated
   `(definition, revision)` keys, checked before any other identity rule
   and before any resolution.
3. **Local identity** — `DUPLICATE_ID` for duplicated `item_id`, track
   `id`, member `id`, or effect `id` within their scope;
   `CONFLICTING_SELECTION` for two differing defaults of one
   `(definition, family)` (Section 4.5).
4. **References** — `REFERENCE_CYCLE`, then `NESTING_TOO_DEEP`.
5. **Time** — `INVALID_TIME` (Section 6.2), including any track's item
   sum exceeding the declared film duration (Section 6.3).
6. **Capability** — `UNSUPPORTED_EFFECT`, `UNSUPPORTED_PRODUCER`
   (Section 9). These block rendering claims, not inspection or
   resolution, and are reported separately from stages 1–5 and 7.
7. **Resolution** — per placement, in track order then item order:
   `CONFLICTING_SELECTION` (two differing records at one scope),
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

Selection is per placement. The placement's track fixes its family
(picture track → `picture`, music track → `audio`), so each placement
resolves once, for its own family only. First present wins, and failure
never falls through to the next level:

```text
local-pin > local-selection > composition-selection
  > document-selection > family-default
```

Noise that selects nothing: trim, offset (`in`), position, speed, gain,
status, and `note` never insulate identity and never select a member.

### 8.2 Operational algorithm

For a use `U` of definition `D` on a track of family `F`:

1. **Local pin.** If `U.pins` holds records for `F`: exactly one distinct
   `(definition, revision, member, digest-claim)` may be present, else
   `CONFLICTING_SELECTION`. The digest-claim is the pin's `digest` field
   state: absent, `null`, or its string value are three distinct claims.
   Two pins naming the same member with different digest claims therefore
   conflict instead of silently agreeing on whichever record is read
   first. That record wins; source `local-pin`; basis revision is the
   pin's revision.
2. **Local selection.** Else if `U.selections` holds a record for `F`
   (same uniqueness rule on `member`): definition `D`, member from the
   record, revision from the current family default for `(D, F)` if one
   exists, else `UNRESOLVED`. Source `local-selection`.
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

At each consulted scope, identical records agree. Differing records for
one selector conflict (`CONFLICTING_SELECTION`), including competing
document selections when determining the candidate revision. Never
choose by array order. An absent or empty selection list contributes no
record. A local selection missing its required default is unresolved.

Steps 3–5 need a candidate revision; if neither a document selection nor
a family default supplies one and step 3 has not fired, the result is
`UNRESOLVED` with cause `no-selection`. Every admitted resolution reports
placement, family, member, digest or none, selection source, status, and
basis revision, so a reader can answer "why this asset?".

### 8.3 Failures: no fall-through, no clamping

- The selected `(definition, revision, member)` does not exist, or the
  member supplies the other family's extent (a `frames` member for an
  audio placement, a `samples` member for a picture placement):
  `UNRESOLVED` (cause `missing-definition`, `missing-revision`,
  `missing-member`, or `wrong-family-member`). The next precedence level
  is not tried.
- A pin record claims a digest (`"digest"` present) with value `null`:
  `MISSING_DIGEST`. The placement stays `UNRESOLVED`; publication and
  complete render of that placement are refused; parse, inspect, and
  format still work.
- A pin `digest` differs from the selected member's recorded digest:
  `DIGEST_MISMATCH`, placement `UNRESOLVED`, no fall-forward.
- The composed source range is not within the selected member's available
  range (`[0, member.frames)` for picture, `[0, member.samples)` per
  channel for audio, and the corresponding body range): the resolution
  fails `RANGE_EXCEEDS_MEMBER`. Nothing is clamped, trimmed silently, or
  padded.
- A required unresolved placement refuses a complete render rather than
  being omitted (`UNRESOLVED` with cause). Alternatives must match role
  and supply the requested source range or fail the same way.

Unresolved placements are reported, in resolver output, with `member:
null`, `digest: null`, `source_range: null`, a status of `unresolved`,
and the diagnostic code. They never borrow another member's range.

### 8.4 Resolver result shape (exact)

The resolver emits one result per placement, in track order, then item
order. Each result is exactly:

```json
{
  "placement": "C0/picture/u1",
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

`source_range` is the composed envelope inside the selected member
(Sections 5.3, 6.1), quantised once per boundary, in the track's native unit
(`frames` for picture, `samples` per channel for music). `status` is
`resolved` or `unresolved`; an unresolved result adds `"code"` with the
Section 8.3 code and sets `revision`, `member`, `digest`, and
`source_range` to `null` (fields present, values `null`).
`selection_source` records the precedence stage reached, or `null` when
no stage could be entered (conflict at the pin/selection stage, or
`no-selection`).

A name query is a read, not a selection: resolving display name `Café`
returns the results for every use whose `name` is `Café`, in placement
order — here `C0/picture/u1` and `C0/picture/u2` with their ranges. A
write addressed by name is always `AMBIGUOUS_TARGET`, even for zero or
one match. A missing or malformed placement path is `MISSING_MEDIA`.

### 8.5 The Café twice traces (normative)

Basis `C0` spans `[0,144)` at 24 fps. Definition `cafe`, plate A at
revision 7, frames `[0,96)`. Both picture uses are named `Café`, enter at
source 24 at speed 1, and follow `cafe` revision 7 in the basis. Hence
every picture source position is `24 + (parent time − placement start)`,
and durations map 1:1. The score placement `C0/music/score` is
independent: definition `score`, member S, `in` 0 samples, duration
288000 samples, speed 1, unity-gain effect. `C0/picture/u2` alone carries
`note: "two visits"` and `extensions: {"vendor.extra": {"k": [0, false,
"é"]}}`. All three uses resolve to `output`.

**Basis (before).** Picture default is revision 7 member A; no pins;
picture durations 72 and 72; score follows its own default.

| Placement | Film range | Source range | Member | Selection source |
| --- | --- | --- | --- | --- |
| `C0/picture/u1` | `[0,72)` | A `[24,96)` | A (rev 7) | `family-default` |
| `C0/picture/u2` | `[72,144)` | A `[24,96)` | A (rev 7) | `family-default` |
| `C0/music/score` | `[0,144)` | S `[0,288000)` per channel | S (rev 1) | `family-default` |

No gap on either track. Score `[0,144)` = 6 seconds = 288,000 samples per
channel (144 × 2000). Frames 71 and 72 read source 95 and 24.

**Step T — picture trim only.** On `C0/picture/u2`: expect end 144, set
end 132 (duration 72 → 60), leave black gap. Accepted preview
(Section 12). Only `u2` changes: no ripple, hold-last, source change, or
new definition revision. `u1`, the score placement, both starts, both
picture offsets (24), both statuses, the note, the opaque value, and the
film end (144) are kept.

| Placement | Film before → after | Source before → after |
| --- | --- | --- |
| `C0/picture/u1` | `[0,72)` → `[0,72)` | A `[24,96)` → `[24,96)` |
| `C0/picture/u2` | `[72,144)` → `[72,132)` | A `[24,96)` → `[24,84)` |
| `C0/picture/gap/trailing` | none → `[132,144)` | no source, opaque black |
| `C0/music/score` | `[0,144)` → `[0,144)` | S `[0,288000)` per channel both times |

Frame probes after Step T: 71 → `u1` source 95; 72 → `u2` source 24;
131 → `u2` source 83 (RGB `(84, 0, 0)`); 132 → black. All 288,000 PCM
samples per channel are unchanged, including the final 24,000 stereo
samples (sample indices 264000–287999), which remain the non-silent tail
of S. The music track gains no gap, and no silence is substituted.

**Step P — pin and picture default (separate from Step T).** Pin
`C0/picture/u1` to A revision 7 for family `picture` (`local-pin`, digest
of A), then advance only the `cafe` picture default to revision 8 member
B. The `score` audio default, pin set, and placement are untouched.

| Placement | Film range | Source range | Member | Selection source |
| --- | --- | --- | --- | --- |
| `C0/picture/u1` | `[0,72)` | A `[24,96)` | A (rev 7) | `local-pin` |
| `C0/picture/u2` | `[72,132)` | B `[24,84)` | B (rev 8) | `family-default` |
| `C0/picture/gap/trailing` | `[132,144)` | — | — (black) | derived (Section 6.3) |
| `C0/music/score` | `[0,144)` | S `[0,288000)` per channel | S (rev 1) | `family-default` |

This final state is `examples/tiny.json`. PCM after Step P is still
bit-identical to the basis and to Step T. A reader needs only Sections
3–8 to derive every identity and time in these tables; Section 8.5 is
the worked instance, not an extra rule.

## 9. Effects and producers

### 9.1 Effects boundary

Effects attach to a use, clip, or track item as a list of records:

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| `id` | string | yes | unique within the owning item |
| `kind` | string | yes | admitted kinds below |
| `family` | string | yes | must equal the owning track/body family |
| `value` | rational | yes | `linear` for `gain` |
| `enabled` | boolean | yes | `false` effects are inert but preserved |

Admitted effect kinds in this profile: `gain` (audio only, unit
`linear`). The score placement carries the example unity gain
(`value` 1, `enabled` true). An effect never changes selection, identity,
timing, or sample counts; gain scales sample values when rendered and
selects no member. Any other `kind` is an unknown required feature:
inspection and resolution still succeed, the declaration stays in the
document, and the capability stage reports `UNSUPPORTED_EFFECT`, which
blocks a renderer claim for the affected placement. Removing or rewriting
an unknown effect without the Section 10 preservation rule is refused.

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
AAF/EDL/XML until proven otherwise (Section 5.4). An export is
never labelled editable or lossless unless every fact is `exact`.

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
  `film/tracks[0]/items[1]/duration`, `film/tracks[0]/items[0]/pins[0]/digest`).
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
| `INVALID_TIME` | time | reversed/invalid bounds, nonpositive speed, invalid rate or extent, overlong sum | correct the named time field |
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
identical OTIO report bytes with the wrong placement moved. An operation
changes only its named placement (or, for `set_default`, only its named
`(definition, family)` default); picture operations never change the
music track, and no operation mirrors a picture edit onto the score.

### 12.1 Batch request shape (exact)

This Step T request expects the basis duration. Replaying it after the
trim produces the refusal in Section 12.3.

```json
{
  "schema_version": 0,
  "profile_id": "provisional.open-timeline/otio-profile@0",
  "basis": {"document_id": "doc/cafe-twice", "basis_id": "C0"},
  "clock_policy": {"fps": {"num": "24", "den": "1", "unit": "frames_per_second"}},
  "operations": [
    {"id": "op1", "op": "trim_use", "target": "C0/picture/u2",
     "expected_duration": {"num": "72", "den": "1", "unit": "frames"},
     "duration": {"num": "60", "den": "1", "unit": "frames"}}
  ],
  "expected_reads": [
    {"path": "film/tracks[0]/items[1]/duration",
     "value": {"num": "72", "den": "1", "unit": "frames"}}
  ]
}
```

- `operations` is ordered; each entry has a stable unique `id`.
- `expected_reads` lists `{path, value}` pairs read at the basis. Any
  mismatch before applying operations is `STALE_BASIS` for that path and
  the batch is refused whole.
- `target` is a placement path (Section 3.3) except for `set_default`, which requires `null`.

### 12.2 Operation catalogue

| `op` | Fields besides `id`, `op`, `target` | Effect |
| --- | --- | --- |
| `trim_use` | `duration` (rational), `expected_duration` (rational) | set the use duration on its own track; mismatch of `expected_duration` is `STALE_BASIS`; end = start + duration is derived, never stored |
| `set_pin` | `family`, `definition`, `revision`, `member`, optional `digest` | add or replace the local pin for that family on that placement only |
| `clear_pin` | `family` | remove the local pin for that family from that placement only |
| `set_default` | `definition`, `family`, `revision`, `member` | move the movable default for that `(definition, family)` only (`target` is `null`) |
| `annotate` | `note` (string or `null` to remove) | set or remove the use annotation |

An operation targeting a missing placement is `MISSING_MEDIA`; parameters
that are geometrically invalid (for example a negative trim duration) are
`INVALID_RANGE`; a name used as `target` is `AMBIGUOUS_TARGET`
(Section 8.4). The first failing operation, in request order, refuses the
whole batch; diagnostics carry its `operation_index`.

The Café trace batches (Section 8.5) in wire form, kept separate: Step T
is one `trim_use` on `C0/picture/u2` with `duration` 60 frames and
`expected_duration` 72 frames (end 144 → 132; no operation targets
`C0/music/score`). Step P is one `set_pin` on `C0/picture/u1` (family
`picture`, revision 7, member A, digest of A) followed by one
`set_default` for `cafe` family `picture` (revision 8, member B); the
`score` audio default is not an operand. Applying Step T then Step P to
the basis document yields exactly `examples/tiny.json` after normalisation.

### 12.3 Batch response shape (exact)

```json
{
  "schema_version": 0,
  "profile_id": "provisional.open-timeline/otio-profile@0",
  "basis": {"document_id": "doc/cafe-twice", "basis_id": "C0"},
  "status": "refused",
  "results": [
    {"id": "op1", "status": "refused", "changed_ids": [],
     "diagnostics": [
       {"stage": "operation", "code": "STALE_BASIS", "operation_index": 0,
        "path": "film/tracks[0]/items[1]/duration",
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
  `changed_ids` (placement paths — a picture trim lists
  `C0/picture/u2` and the derived `C0/picture/gap/trailing`, never a music
  path — plus `defaults/cafe/picture`-style IDs for `set_default`), and
  `patch` is the normalised view diff (paths and before/after values)
  sufficient to reopen the edit. `previewed` (dry-run) issues no receipt
  and leaves the input untouched.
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
| **Validator**: time stage (rational clocks, per-track gaps) | supported |
| **Validator**: capability stage reported separately | supported |
| **Validator**: resolution per placement | supported |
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

### 14.1 Offline reference corpus (next card, interface only)

From the corpus root, run `python -m open_timeline.corpus manifest.json`
offline. The version-0 JSON manifest contains `schema_version: 0` and
an ordered `cases` array. Each case supplies a unique stable string `id`,
an `input` view path, an optional `operations` batch path, a `media`
array of `{path, digest}` and an `expected` JSON path. Paths are relative
to the manifest. Verify SHA-256 before comparison. Reference inputs and
expectations are immutable, derived independently from Sections 6–8
and 12. A check never updates them.

Expected JSON holds the normalized view, ordered resolution results,
frame labels, RGB and per-channel PCM hashes for successful cases, or
ordered diagnostics and unchanged input for expected refusals. Compare
JSON exactly including types, presence and array order, ignoring object
key order. Compare media hashes exactly. Include `cafe.basis`,
`cafe.trim`, `cafe.pin` and `duplicate.identical`. As negative controls,
changing frame 132 or trimming the first use against `cafe.trim` must fail.

Emit one JSON object on stdout, for example
`{"schema_version":0,"cases":[{"id":"cafe.trim","passed":false,"differences":["frames/132"]}]}`.
Report cases in manifest order, differences as sorted paths (empty on
pass). Exit zero only for a valid, nonempty run with every case passing.
Missing inputs, malformed manifests, digest errors or differences give
a nonzero exit. No runner or parser ships with this freeze.

## 15. Conformance checklist for this freeze

`tests/test_contract.py` must show, from `examples/tiny.json` and this
contract alone:

1. the example is a valid versioned view (Sections 1, 3, 4);
2. both identical and conflicting duplicate `(definition, revision)`
   pairs are rejected before resolution, with a deterministic diagnostic
   distinguishing the two kinds (Section 7);
3. the Section 8.5 basis, Step T (picture trim only, black picture gap,
   music and full PCM unchanged) and Step P (picture pin and picture
   default only) identities, film ranges, source ranges, frame probes,
   plate pixels, and sample counts (Sections 6, 8);
4. resolver precedence, no fall-through, no clamping, digest-claim
   conflicts, and picture/audio asset separation (Section 8);
5. every diagnostic code in Section 11.2 is catalogued here and the
   error precedence of Section 7 holds on mixed-fault documents;
6. unknown extension data and notes survive verbatim, and unsupported
   effects surface at the capability stage only (Sections 9, 10);
7. the OTIO 0.18.1 `Clip.2` mapping of Section 5.2 is reversible for
   every view field, including display name, optional-versus-absent
   values, speed, status, track identity, note, and extensions;
8. deliberately shifted, shortened, or muted score placements fail the
   full-PCM comparison even when total sample count is preserved.

Any freeze change that needs a parallel authoring document, mirrors one
track's edits onto another, silently drops unknown data, or accepts
invalid data merely because stock OTIO can open it contradicts this
contract and must not ship as this freeze.
