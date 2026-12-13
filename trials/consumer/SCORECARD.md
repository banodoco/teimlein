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
 "compose_unlabelled_extras_uf7": [],
 "compose_transition_contributors_uf7": [
  {
   "frame": 191,
   "placement": "W/picture/arrival",
   "role": "transition_contributor",
   "transition_id": "arrive",
   "handle_local": "191",
   "in_placement_window": true,
   "source_index": 191,
   "window": [
    0,
    192
   ]
  },
  {
   "frame": 191,
   "placement": "W/picture/interior",
   "role": "transition_contributor",
   "transition_id": "arrive",
   "handle_local": "23",
   "in_placement_window": false,
   "source_index": 94,
   "window": [
    192,
    480
   ]
  },
  {
   "frame": 192,
   "placement": "W/picture/arrival",
   "role": "transition_contributor",
   "transition_id": "arrive",
   "handle_local": "192",
   "in_placement_window": false,
   "source_index": 192,
   "window": [
    0,
    192
   ]
  },
  {
   "frame": 192,
   "placement": "W/picture/interior",
   "role": "transition_contributor",
   "transition_id": "arrive",
   "handle_local": "24",
   "in_placement_window": true,
   "source_index": 96,
   "window": [
    192,
    480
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
 "cafe_renderable_example": {
  "frames_checked": 144,
  "mismatches": [],
  "frame_0": [
   25,
   0,
   0
  ],
  "frame_131": [
   84,
   0,
   0
  ]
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
  "renderer_loss_notices": [
   "loss: film/extensions/teimlein.compose teimlein.compose ignored by renderer (fields: effects, transitions); ignored by the reference renderer; extension values are not interpreted (Section 10.2)",
   "loss: film/tracks[2]/items[1]/extensions/teimlein.compose teimlein.compose ignored by renderer (fields: opacity, transform); ignored by the reference renderer; extension values are not interpreted (Section 10.2)",
   "loss: film/tracks[3]/items[0]/extensions/teimlein.compose teimlein.compose ignored by renderer (fields: opacity); ignored by the reference renderer; extension values are not interpreted (Section 10.2)",
   "loss: film/tracks[4]/items[1]/extensions/teimlein.compose teimlein.compose ignored by renderer (fields: opacity); ignored by the reference renderer; extension values are not interpreted (Section 10.2)"
  ],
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
 "otio_cli_write_exit": 0,
 "otio_cli_check_exit": 0,
 "otio_profile_module_no_args_exit": 2,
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
  "python_inspect_ms": 57.7,
  "python_batch_ms": 71.3,
  "typescript_inspect_ms": 87.3,
  "typescript_batch_ms": 97.9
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
- Winter as-is rendering still refuses on its JSON
  plate descriptors; the checked-in renderable example
  supplies real bytes instead (UF-2, fixed). The
  `teimlein.compose` grade/dissolve/opacity facts do not
  reach rendered pixels, and the renderer now reports
  them as loss notices instead of dropping them
  silently (UF-3, fixed).

## Benchmark (step 6, medians)

- Runs per measurement: 7
- Python: 3.13.18; Node: v22.23.5
- python_inspect_ms: 57.7 ms
- python_batch_ms: 71.3 ms
- typescript_inspect_ms: 87.3 ms
- typescript_batch_ms: 97.9 ms
- The pytest benchmark test emits these medians with
  `capsys.disabled()` under the `OCD11-BENCH` marker,
  so they reach the hosted CI log even without `-s`.
- Hosted (different environment): GitHub-hosted ubuntu-24.04, Python 3.12.16, Node v22.23.5, [run 49061950064](https://github.com/banodoco/teimlein/actions/runs/49061950064/job/150915368245) on `15a63aff`, medians of 7 runs: Python inspect 75.4 ms, Python batch 112.3 ms, TypeScript inspect 103.7 ms, TypeScript batch 142.5 ms (recorded by the orchestrator from the `OCD11-BENCH` log line).

## Findings disposition (8)

- **UF-1** (fixed): OTIO profile CLI added: `open_timeline.otio_profile write|check|read|export-flattened` with exit 0/1/2 (docs/COMPATIBILITY.md CLI row, docs/CLARIFICATIONS.md Section 5). Step 4 now writes winter.otio through the CLI, byte-identical to the checked-in example.
- **UF-2** (fixed): Renderable media added at examples/renderable/: cafe.json members point at real binary PPM sequences and a PCM WAV with correct sha256 digests, generated deterministically by generate_media.py (corpus unchanged). Step 3 renders the checked-in example.
- **UF-3** (fixed): The reference renderer reports teimlein.compose facts in the rendered range as loss notices (loss_notices on the summary, stderr lines from the CLI) without interpreting them or failing the render. Step 3 records the Winter notices; Cafe controls report none.
- **UF-4** (fixed): docs/CLARIFICATIONS.md Section 1 states the exact required shape (vendor.producer object with boolean required: true) and what is inert, citing open_timeline/producers.py behaviour.
- **UF-5** (fixed): docs/CLARIFICATIONS.md Section 2 specifies the additive per-result windows field (shape and semantics) as the Section 12.3 addendum for open item (j).
- **UF-6** (disclosed): Approved limitation recorded in docs/COMPATIBILITY.md Known limitations (UF-6) and the release gate: Winter foreground snow occludes the 2x interior and glass reflection in a composite render; the 2x mapping is verified via compose and resolve (step 1 probes), not rendered pixels.
- **UF-7** (fixed): compose --at follows half-open contributor semantics for ordinary layers; dissolve inputs inside the transition region are labelled transition contributors with handle-local time and in_placement_window. Step 1 records zero unlabelled extras and the labelled contributors at frames 191/192.
- **UF-8** (fixed): docs/CLARIFICATIONS.md Section 3 states changed_ids is a set (emitted sorted lexicographically, including derived gaps) while windows lists uses only, in placement order.

All findings are dispositioned by OCD-11b above. No
reference code was changed by this trial itself.
