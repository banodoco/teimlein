# Interchange round-trip matrix (OCD-11a)

Classes (Section 10.3): `exact` means the target represents the fact
natively and a stock reader recovers it; `requires-convention` means
only the Section 5.2 `metadata.p` convention carries it, invisible
to stock readers; `export-only` means the fact is present (or
derivable) in the export but does not round-trip; `refused` means
the export or import is refused whole. AAF, EDL and XML are
unclaimed (Section 5.4): no claim is made, and nothing in those
formats is labelled editable or lossless.

| Feature | OTIO JSON profile | Flattened OTIO JSON | AAF / EDL / XML |
| --- | --- | --- | --- |
| `track-order` (film tracks in order; later tracks draw above) | exact | exact | refused (unclaimed) |
| `item-order` (sequential clips and gaps per track) | exact | exact | refused (unclaimed) |
| `title` | requires-convention | export-only | refused (unclaimed) |
| `display-name` (native name duplicates; never selects) | requires-convention | export-only | refused (unclaimed) |
| `clock` (exact fps and sample_rate rationals) | requires-convention | export-only | refused (unclaimed) |
| `member` identity, locator, digest and extent | requires-convention | export-only | refused (unclaimed) |
| `default` (family defaults) | requires-convention | export-only | refused (unclaimed) |
| `selection` (local, composition, document) | requires-convention | export-only | refused (unclaimed) |
| `pin` (pin-versus-follow, digest claims) | requires-convention | export-only | refused (unclaimed) |
| `speed` (time warp multiplier) | requires-convention | export-only | refused (unclaimed) |
| `placed-duration` at speed other than 1 | requires-convention | export-only | refused (unclaimed) |
| `source-range` (composed envelope; binary64 duplicate) | requires-convention | export-only | refused (unclaimed) |
| `internal-cuts` (cuts/gaps inside one placed window) | requires-convention | export-only | refused (unclaimed) |
| `handles` (material outside the placed window, transition handles) | requires-convention | export-only | refused (unclaimed) |
| `gap-duration` (authored gap, frame-exact) | exact | exact | refused (unclaimed) |
| `gap-duration` (authored gap, non-frame-exact rational) | requires-convention | export-only | refused (unclaimed) |
| `derived-gap` (trailing gap to the declared film duration) | requires-convention | export-only | refused (unclaimed) |
| `note` | requires-convention | export-only | refused (unclaimed) |
| `extensions` (opaque namespaced data, verbatim) | requires-convention | export-only | refused (unclaimed) |
| `effect` declarations (native effects stay empty) | requires-convention | export-only | refused (unclaimed) |
| `status` (output, draft, guide; presence versus absence) | requires-convention | export-only | refused (unclaimed) |
| Duplicated `(definition, revision)` stacks, even identical copies | refused | refused | refused |
| Nesting deeper than one definition level | refused | refused | refused |
| Import with missing or stripped `metadata.p` | refused | refused | refused |
| Import whose native fields disagree with `metadata.p` | refused | refused | refused |
| Render claim with an unknown effect kind or required producer claim | refused | refused | refused |
| Editable or lossless labelling | editable round trip only | never labelled editable | never labelled editable |

Notes:

- In the profile column, "requires-convention" still round-trips
  exactly through the profile reader (`metadata.p` is verbatim);
  it is only invisible to stock readers. A flattened export keeps
  the readable cut (names, kinds, order, approximate ranges,
  locators) and loses every convention-only fact above.
- `speed-2x.json` / `speed-2x.otio`: placed duration 96 frames at
  speed 2 consumes 192 source frames. The native clip duration is
  192.0 while the placed duration stays 96 in `metadata.p`.
- `cafe.otio` is the profile of `corpus/cafe/inputs/basis.json`;
  `winter.otio` is the profile of `corpus/winter/winter.json`
  (multi-track, body gap, body clip at speed 2, composition
  extensions). `cafe-flattened.otio` is the flattened café cut; it
  opens in stock tools but the profile reader refuses it.
- Winter's `interior` use crosses a body gap and a speed-2 clip:
  its native envelope is frames 0..240, which cannot describe the
  internal cut at body position 120 (`internal-cuts` row).
- "Stock OTIO opens it" is never "profile-valid": a native-only
  range edit and a stripped pin both open in stock OTIO and both
  fail `check_profile` with `INVALID_SCHEMA`.
- `winter-pinned.json` / `winter-pinned.otio` is the Winter variant
  whose `interior` use carries a pin to `cafe-v7`; stripping that
  clip's `metadata.p` is refused the same way.
- Flattened rows pinned by test: `item-order` and frame-exact
  `gap-duration` stay `exact` when flattened; `handles` is
  `requires-convention` in the profile and `export-only` flattened;
  a non-frame-exact authored gap is `requires-convention` in the
  profile and `export-only` flattened.
