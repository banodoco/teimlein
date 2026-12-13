# Producer adapters — two independent producer examples (OCD-10c)

Route N, card OCD-10c of Plan 129. One plain Python producer and one
JavaScript producer, both run only through the explicit adapter path
in `open_timeline/adapters.py`. Parsing, formatting, validation,
inspection, and the reference renderer still never execute them:
`producers.invoke_producer` still always refuses with
`EXECUTION_DENIED`, and a required claim in
`producer-document.json` still blocks validation and rendering at the
capability stage. Execution happens only when a caller deliberately
calls `open_timeline.adapters.execute_producer` with an `Admission`.

## Files

- `plain_producer.py` — one plain Python file, standard library only,
  run as `python3 plain_producer.py`.
- `js_producer.mjs` — one JavaScript ES module, no dependencies, run
  as `node js_producer.mjs`. Both implement the identical integer
  algorithm (see their headers), so equivalent requests produce
  equivalent pixels and samples.
- `producer-document.json` — fixture document: placement
  `C0/picture/u1` declares `example.plain`, `C0/picture/u2` declares
  `example.js` (same facets, defaults, and sequence-only output).
- `overlay.json` — hand-made independently supplied overlay fixture
  (4x3, two frames), not produced by the adapters.
- `prerendered-plate.json` — hand-made pre-rendered plate fixture
  (4x3, two frames) used for the flattening comparison.

## Node availability and CI

Locally this example was developed with `node --version` reporting
v22.23.5. The hosted focused-proof workflow
(`.github/workflows/focused-proof.yml`) installs only Python (no
`setup-node` step), so node there is whatever the runner image
provides rather than a pinned install. The adapter tests therefore
feature-detect node with `shutil.which("node")` and skip the JS cases
cleanly when it is absent; they never pass vacuously.

## The explicit path

```text
python3 -m pytest -q tests/test_producer_adapters.py
```

From Python (the only supported entry point; there is no CLI):

```python
from open_timeline.adapters import Admission, execute_producer

result = execute_producer(
    document,                      # validated decoded document
    "C0/picture/u1",               # placement carrying the declaration
    Admission.allow("example.plain", "examples/producer-adapters/plain_producer.py"),
    "out",                         # absent or empty output directory
    controls={"tint": [10, 20, 30]},       # named overrides over defaults
    slot_inputs={"plate": {"family": "picture", "width": 4, "height": 3,
                           "frames": [[[0, 0, 0]] * 12]}},
    local_times=[0, 1], geometry={"width": 4, "height": 3},
    alpha=False, audio=True,       # default from the declaration
)
```

Without an admission naming that producer ID and path, the call
refuses with the exact `EXECUTION_DENIED` diagnostic of
`producers.invoke_producer` and writes nothing. With admission, the
producer runs as a subprocess (`python3` for `.py`, `node` for
`.mjs`) with an environment containing only `PATH`, a timeout, and a
staging working directory; it receives one strict JSON request on
stdin (slot inputs, effective controls, exact rational local times,
geometry, alpha or opaque, audio) and returns one strict JSON
response (numbered frames and/or PCM segments). Duplicate keys and
non-finite numbers are rejected in both directions. Adapters write
`frame_000000.ppm` (opaque) or `frame_000000.pam` (alpha) files and
`audio.wav` only after the whole response validates; wrong geometry,
a missing implementation file, and malformed output fail with
Section 11 diagnostics and write nothing.

## What the tests prove

No controls, declaration defaults, named overrides, and multiple
inputs (picture plate + wash and audio score together); transparent
and opaque output; an independently supplied overlay composited over
transparent output at stated frames; audio samples landing at their
exact local times (2000 samples per frame at 24 fps / 48000 Hz);
sequence-only coverage (one in-order sequence call, direct and
backwards access refused as `UNSUPPORTED_SEEK`); missing
implementation and wrong geometry failing visibly; pre-rendered
versus generated comparison at the same local times with the
controls lost by flattening reported; and Python/JS equivalence.
All expectations in the tests are hand-derived from the documented
algorithm, never produced by calling the adapters.
