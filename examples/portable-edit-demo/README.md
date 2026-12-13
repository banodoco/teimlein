# OCD-9c — portable edit demonstration (no Astrid)

Card OCD-9c of Plan 129 (route N) in `banodoco/teimlein`. This is a
demonstration milestone. It is distinct from OCD-12: it proves that
one small edit can be made by hand, repeated through the client,
reopened with a second reader, and rendered — without Astrid
installed. It does not claim conformance, and it adds no OTIO writer
or profile reader to `open_timeline/`; the Section 5 profile mapping
used here is built by hand inside `run_demo.py` only.

## Run it

From the repository root, core demo (no OTIO, standard library only):

```text
python3 examples/portable-edit-demo/run_demo.py --skip-otio
```

With the stock OTIO comparisons (step 8). Install
`opentimelineio` 0.18.1 only into a throwaway virtualenv:

```text
python3 -m venv /tmp/ocd9c-demo-venv
/tmp/ocd9c-demo-venv/bin/python -m pip install opentimelineio==0.18.1
/tmp/ocd9c-demo-venv/bin/python examples/portable-edit-demo/run_demo.py
```

Without `--skip-otio` and without `opentimelineio`, step 8 is
recorded as skipped and the core demo still runs. Keep the fresh
temporary workdir for inspection:

```text
python3 examples/portable-edit-demo/run_demo.py --workdir /tmp/my-demo
```

Tests (hosted CI installs only pytest, so OTIO tests skip there):

```text
python3 -m pytest -q tests/test_portable_edit_demo.py
/tmp/ocd9c-demo-venv/bin/python -m pytest -q tests/test_portable_edit_demo.py
```

## What the demo does

All steps run from a fresh temporary directory (step 0 records that
no `astrid`/`Astrid` is on `PATH`; tool subprocesses run with their
working directory in that temporary directory and only
`PYTHONPATH` pointing at this repository).

1. Copy `corpus/cafe/inputs/basis.json`.
2. Hand-edit: change `C0/picture/u2` duration 72 → 60 frames by one
   plain-text substitution scoped at the `u2` marker. Validate with
   `python3 -m open_timeline.text validate … --json` and inspect
   frames 71, 72, 131, 132, 143 with `open_timeline.inspect`.
3. Repeat through the client:
   `python3 -m open_timeline.edit … --ops corpus/cafe/ops/trim.json`.
4. Show the hand diff, client diff, and client `patch` are the same
   single entry at `film/tracks[0]/items[1]/duration`, and that the
   client changed only `u2` plus the derived trailing gap — one
   differing source line, no broad rewrite.
5. Reopen with a second reader (`json` module plus documented
   Section 4 fields, no `open_timeline` import) and check `u2`
   `[72, 132)` and the derived 12-frame trailing gap `[132, 144)`.
6. Render with `open_timeline.render`. The corpus media files are
   JSON descriptors, not renderable bytes, so the demo generates
   the Section 6.1 synthetic plate/score bytes in the temporary
   directory and rewrites only member `locator`/`digest` fields.
   Frames 132–143 must be black and the rendered score (PCM hash)
   must equal the basis render.
7. Planted wrong target: a coherent trim of `C0/picture/u1`
   (7a), a stale `expected_duration` (7b), and a replay of the trim
   (7c). See `RESULTS.md` for what the client itself does and does
   not catch.
8. OTIO, kept separate from the view steps:
   - 8a stock readback of hand-built Section 5 profiles for the
     basis, the result, and `examples/tiny.json` (pinned variant);
   - 8b preserved intent: rebuild the view from `metadata.p`,
     directly and after a stock OTIO round-trip;
   - 8ci native-only trim: clip range changed to 48 frames while
     `metadata.p` still says 60 — diagnosed, original preserved;
   - 8cii stripped pin: `metadata.p` removed from the pinned `u1`
     clip of `tiny.json` — stock opens it, the pin is unrecoverable.
9. Strict reader: a duplicate key and a `NaN` in an otherwise basis
   document are refused by `open_timeline.text`.

`RESULTS.md` records the observed run, the failures, the limits,
the D2/D15 disposition recommendation, and a revised cost estimate
for the remaining standalone scope. Nothing in this directory is
imported by `open_timeline/` or by any other test.
