# OCD-11 independent consumer trial scorecard

Consumer: `trials/consumer/consumer.py`, written only from
`spec/contract.md` and the published docs; it imports no
reference code. Reference tools are driven only through
their CLIs (`python3 -m open_timeline.<module> ...`) and
`clients/`, as a user would. No Astrid/provider host is
involved anywhere. Reproduce with:

```sh
python3 trials/consumer/run_trial.py --scorecard trials/consumer/SCORECARD.md
python3 -m pytest -q tests/test_consumer_trial.py
```

## Steps

| Step | Result |
| --- | --- |
| `1-open-validate-outline` | PASS |
| `2-scoped-edit` | PASS |
| `3-render` | PASS |
| `4-interchange-otio` | PASS |
| `5-required-producer` | PASS |
| `6-benchmark` | PASS |

### 1-open-validate-outline: pass

- No failures recorded.

```json
{
 "consumer_windows": {
  "W/background/landscape": [
   0,
   720
  ],
  "W/picture/arrival": [
   0,
   192
  ],
  "W/picture/interior": [
   192,
   480
  ],
  "W/picture/departure": [
   480,
   720
  ],
  "W/reflection/lead": [
   0,
   192
  ],
  "W/reflection/glass": [
   192,
   576
  ],
  "W/reflection/gap/trailing": [
   576,
   720
  ],
  "W/foreground/snow": [
   0,
   720
  ],
  "W/titles/lead": [
   0,
   48
  ],
  "W/titles/title": [
   48,
   192
  ],
  "W/titles/gap/trailing": [
   192,
   720
  ],
  "W/music/score": [
   0,
   1440000
  ]
 },
 "layer_order": [
  "background",
  "picture",
  "reflection",
  "foreground",
  "titles",
  "music"
 ],
 "derived_gaps": [
  "W/reflection/gap/trailing",
  "W/titles/gap/trailing"
 ],
 "interior_probes": {
  "192": 96,
  "240": 192,
  "264": null,
  "288": 0,
  "479": 191
 },
 "compose_extra_layers_uf7": [
  {
   "frame": 191,
   "placement": "W/picture/interior",
   "local": "23",
   "source_index": 94,
   "window": [
    192,
    480
   ]
  },
  {
   "frame": 192,
   "placement": "W/picture/arrival",
   "local": "192",
   "source_index": 192,
   "window": [
    0,
    192
   ]
  }
 ]
}
```

### 2-scoped-edit: pass

- No failures recorded.

```json
{
 "changed_ids_reference_order": [
  "W/picture/departure",
  "W/picture/gap/trailing",
  "W/picture/interior"
 ],
 "changed_ids_predicted_sorted": [
  "W/picture/departure",
  "W/picture/gap/trailing",
  "W/picture/interior"
 ],
 "windows": [
  {
   "id": "W/picture/interior",
   "before": {
    "start": {
     "num": "192",
     "den": "1",
     "unit": "frames"
    },
    "end": {
     "num": "480",
     "den": "1",
     "unit": "frames"
    }
   },
   "after": {
    "start": {
     "num": "192",
     "den": "1",
     "unit": "frames"
    },
    "end": {
     "num": "456",
     "den": "1",
     "unit": "frames"
    }
   }
  },
  {
   "id": "W/picture/departure",
   "before": {
    "start": {
     "num": "480",
     "den": "1",
     "unit": "frames"
    },
    "end": {
     "num": "720",
     "den": "1",
     "unit": "frames"
    }
   },
   "after": {
    "start": {
     "num": "456",
     "den": "1",
     "unit": "frames"
    },
    "end": {
     "num": "696",
     "den": "1",
     "unit": "frames"
    }
   }
  }
 ],
 "patch": [
  {
   "path": "film/tracks[1]/items[1]/duration",
   "before": {
    "num": "288",
    "den": "1",
    "unit": "frames"
   },
   "after": {
    "num": "264",
    "den": "1",
    "unit": "frames"
   }
  }
 ],
 "edited_interior_source_at_455": 167
}
```

### 3-render: pass

- No failures recorded.

```json
{
 "winter_as_is": {
  "exit_code": 1,
  "stderr": "INVALID_MEDIA: picture member is not binary PPM (P6)",
  "stdout": ""
 },
 "cafe_as_is": {
  "exit_code": 1,
  "stderr": "MISSING_MEDIA: C0/picture/u1: no file for locator 'media/cafe-a.mov'"
 },
 "cafe": {
  "frames_checked": 144,
  "mismatches": [],
  "audio_samples_per_channel": 288000
 },
 "cafe_trimmed": {
  "range": "120..144",
  "frames_checked": 24,
  "mismatches": [],
  "frame_131": {
   "expected": [
    84,
    0,
    0
   ],
   "got": [
    84,
    0,
    0
   ]
  },
  "frame_132": {
   "expected": [
    0,
    0,
    0
   ],
   "got": [
    0,
    0,
    0
   ]
  }
 },
 "winter_renderable": {
  "frames_checked": 720,
  "mismatches": [],
  "tags": {
   "title": 0,
   "snow": 1,
   "glass": 2,
   "street-a": 3,
   "cafe-v7": 4,
   "bus-a": 5,
   "world": 6
  },
  "frame_65_winner": "W/titles/title",
  "frame_192_winner": "W/foreground/snow"
 }
}
```

### 4-interchange-otio: pass

- No failures recorded.

```json
{
 "byte_identical_to_checked_in_winter_otio": true,
 "otio_profile_module_no_args_exit": 0,
 "otio_profile_module_no_args_stdout": "",
 "stock_timeline_name": "W",
 "stock_track_order": [
  "background",
  "picture",
  "reflection",
  "foreground",
  "titles",
  "music"
 ],
 "stock_music_native_duration": 720.0,
 "stock_interior_native_range": {
  "start": 0.0,
  "duration": 240.0
 },
 "stock_titles_clip_name": "Winter",
 "definition_stacks_stock_sees": [
  "title-card@1",
  "snowfall@1",
  "window-reflections@3",
  "street@1",
  "cafe@7",
  "bus@1",
  "winter-landscape@2",
  "score@1"
 ]
}
```

### 5-required-producer: pass

- No failures recorded.

```json
{
 "consumer_code": "UNSUPPORTED_PRODUCER",
 "consumer_path": "film/tracks[0]/items[0]/extensions/vendor.producer",
 "validate_exit": 1,
 "render_stderr": "UNSUPPORTED_PRODUCER: C0/picture/u1: producer claim 'vendor.producer' is unsupported"
}
```

### 6-benchmark: pass

- No failures recorded.

```json
{
 "runs_per_measurement": 7,
 "python": "3.13.18",
 "node": "v22.23.5",
 "medians_ms": {
  "python_inspect_ms": 63.1,
  "python_batch_ms": 75.5,
  "typescript_inspect_ms": 85.2,
  "typescript_batch_ms": 99.5
 },
 "parity": {
  "python_batch_changed_ids": [
   "C0/picture/gap/trailing",
   "C0/picture/u2"
  ],
  "python_batch_windows_match_consumer": true,
  "python_inspect_film_id": "W",
  "typescript_inspect_identical_to_python": true,
  "typescript_batch_identical_to_python": true
 }
}
```

## Output comparisons

- Consumer outline, windows and resolution results for
  Winter match `inspect --outline` and `resolve --json`
  exactly on every shared field (step 1).
- Interior local time at frames 192/240/264/288/479 matches
  hand-derived Section 6.1 values and `compose --at`
  (96 at 192 via the 2x clip, body gap at 264, warm clip
  source 0 at 288, 191 at 479).
- Trim batch: `changed_ids` and `windows` match the
  consumer recomputation (step 2).
- Rendered Cafe frames 0..143 and trimmed frames 120..143,
  plus full Winter composite frames 0..719 on synthesized
  media, match consumer predictions with zero mismatches
  (step 3).
- Generated `winter.otio` is byte-identical to
  `examples/interchange/winter.otio` (step 4).

## Profile reader vs stock reader

- Steps 1, 2, 5 and the consumer side of 3 and 6 need
  only the editable view: a stock JSON reader plus the
  Section 8 resolver. No OTIO profile reader is needed.
- Step 4 recovery of authored facts (exact rational
  durations, speeds, pins/defaults/digests, notes,
  extensions, status presence, derived-gap flag, member
  identity) requires the profile reader over
  `metadata.p` (Section 5.2). A stock reader alone
  recovers only the losses below.
- Stock-reader provenance (step 4): the JSON details
  above were produced by the consumer's own stdlib JSON
  walker (`consumer.stock_otio_outline`, step 4 here).
  Each recovered fact was also checked against real
  stock OTIO 0.18.1 run locally in a venv
  (`test_step4_stock_otio_library_when_installed`):
  - Timeline name `W`: walker and real OTIO 0.18.1.
  - Track order background, picture, reflection,
    foreground, titles, music: walker and real OTIO 0.18.1.
  - Music native duration 720.0: walker and real OTIO
    0.18.1 (track found by iterating `timeline.tracks`
    and matching `.name`; string indexing fails there).
  - Interior native range 0..240 (duration 240.0):
    walker and real OTIO 0.18.1 (picture durations
    192/240/240).
  - Titles clip native name `Winter`: walker and real
    OTIO 0.18.1.
  - Definition stack names seen natively: walker
    (`definition_stacks_stock_sees`); real OTIO 0.18.1
    collection children carry the same stack names.

## Losses (stock OTIO reader, step 4)

Re-checked against real stock OTIO 0.18.1 (run locally
in a venv): every native-field claim below holds under
the real library as well as under the walker
(`consumer.stock_otio_outline`); the metadata-only facts
sit under `metadata.p` in both readers. The last bullet
is step 3 renderer behaviour, not a stock-reader fact.

- Music placed duration: stock recovers native 720.0
  frames; the authored 1440000 samples exist only in
  `metadata.p`.
- Interior placed duration 288 frames: stock recovers
  only the source envelope 0..240; the body gap and
  2x internal cut are invisible natively.
- Speeds are invisible natively (no OTIO speed field).
- The titles clip's native name is the display name
  `Winter`; its item_id `title` exists only in metadata.
- Derived trailing gaps appear as ordinary `Gap.1`
  items named `gap/trailing`; derived-ness is metadata-only.
- Defaults, selections, pins, digests, notes, effects,
  status presence and extension data are metadata-only.
- Winter as-is rendering refuses (UF-2); the
  `teimlein.compose` grade/dissolve/opacity facts do not
  reach rendered pixels (UF-3).

## Benchmark (step 6, medians)

- Runs per measurement: 7
- Python: 3.13.18; Node: v22.23.5
- python_inspect_ms: 63.1 ms
- python_batch_ms: 75.5 ms
- typescript_inspect_ms: 85.2 ms
- typescript_batch_ms: 99.5 ms
- The pytest benchmark test emits these medians with
  `capsys.disabled()` under the `OCD11-BENCH` marker,
  so they reach the hosted CI log even without `-s`.
Hosted (different environment): GitHub-hosted ubuntu-24.04, Python 3.12.16, Node v22.23.5, [run 49061950064](https://github.com/banodoco/teimlein/actions/runs/49061950064/job/150915368245) on `15a63aff`, medians of 7 runs: Python inspect 75.4 ms, Python batch 112.3 ms, TypeScript inspect 103.7 ms, TypeScript batch 142.5 ms (recorded by the orchestrator from the `OCD11-BENCH` log line). The ordering matches the local run; absolute times are about 1.4x higher on the hosted runner.

## Unresolved findings (8)

- **UF-1**: No CLI exists for the OTIO profile writer/reader. `python3 -m open_timeline.otio_profile` takes no arguments and exits 0 silently; writing `winter.otio` requires calling `open_timeline.otio_profile.write_profile`/`dumps_profile` from Python (as tests and the portable-edit demo do). A user following only the documented CLI shapes (contract Section 14) cannot produce or check a profile document.
- **UF-2**: Checked-in Winter and Cafe media are not renderable bytes. Winter media are JSON plate descriptors and its render dies with `INVALID_MEDIA: picture member is not binary PPM (P6)`; Cafe locators name absent `.mov` files. Rendering either example requires synthesizing PPM/WAV media and rewriting every locator and digest, a format documented only in the render module docstring, not in spec/docs.
- **UF-3**: The reference renderer silently ignores the `teimlein.compose` extension facts on Winter (track grade, dissolve transition, and the compose plan's per-layer opacity/position). Rendered frames are a hard topmost overwrite with no loss warning on stderr or stdout. A v0 reader must not interpret extension values (Section 10.2), so this is consistent for the profile subset, but a user rendering Winter gets different pictures from the compose plan with no signal that facts were dropped.
- **UF-4**: The required-producer recognition shape is not named in `spec/contract.md`. Sections 9-10 say producer requirements are declarative extension data and an unadmittable claim is `UNSUPPORTED_PRODUCER`, but only code/tests define the exact `vendor.producer` key with boolean `required: true`. An independent reader cannot derive from the spec alone whether `vendor.extra: {required: true}` (inert in the reference) or `vendor.producer: {required: 1}` (also inert) must refuse a render.
- **UF-5**: Per-result `windows` on batch results is provisional and absent from the exact Section 12.3 response shape (known limitation (j) in docs/COMPATIBILITY.md). A spec-only reader must treat it as additive and still check scoped `changed_ids`.
- **UF-6**: Winter's `foreground` snow track covers the full film above the `picture` and `reflection` tracks, so in a composite render the nested 2x `interior` shot and the `glass` reflection are never visible. Pixel comparison therefore cannot verify the interior 2x mapping; this trial verifies it through compose/resolve instead. Whether the example intends total occlusion is unclear from the docs.
- **UF-7**: `open_timeline.compose --at` layer listing diverges from the half-open contributor semantics of Sections 3.2/6.1 (which `inspect --at` and the renderer follow): it lists `arrival` at its end-boundary frame 192 with local time 192, and lists `interior` at frame 191 (source 94) before its window starts, inside the dissolve transition handles. A spec-only reader predicts neither layer. Inside the body gap (frames 264-287) both tools agree the placement carries no media.
- **UF-8**: The edit CLI emits `changed_ids` sorted lexicographically including the derived trailing gap, while `windows` lists only uses whose film range changed, in placement order. The contract (Section 12.3) names scoped IDs but fixes neither order, so a consumer must compare as sets and must not expect a window entry for a derived gap.

Findings feed OCD-11b. No reference code was changed by
this trial.
