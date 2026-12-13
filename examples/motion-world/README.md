# Motion and world adapters — Mink trajectory/cues + camera world (OCD-10d)

Route N, card OCD-10d of Plan 129. Two self-contained producer
examples run only through the explicit adapter path in
`open_timeline/adapters.py`: a Mink performer with a shared
trajectory and cues, and a small two-camera world with its own
local (world) time. No three.js, no network, Python standard
library only. Parsing, formatting, validation, inspection,
composition, resolution, and the reference renderer never execute
them: required claims in `motion-world.json` block validation and
rendering at the capability stage (`UNSUPPORTED_PRODUCER`), and
execution happens only on an explicit `adapters.execute_producer`
call with an `Admission`.

## Files

- `motion-world.json` — fixture document (384 frames, 24 fps).
  Picture track (bottom layer): `approach` (world 0s..8s, camera
  `street-approach`) then `window` (film 8s..16s, world-time
  4s..12s via `in` 96, camera `cafe-window`). Foreground track
  (draws above, later track wins): gap 0s..2s, then `performer`
  (film 2s..14s) declaring `example.mink` with the canvas-normalized
  ease-in-out trajectory (0s [-9%,78%], 2s [44%,78%], 5s [85%,60%];
  ends hold), cues `wave` at 2s for 1s and `jump` at 5s for 0.5s,
  size 25%, and one registered picture input slot `sprites`.
  Music track: the score use. The two world placements declare
  `example.world` (sequence-only, opaque, no input slots); the
  performer declares a seekable alpha output.
- `mink_producer.py` — `example.mink`. Pure function of exact
  local time: smoothstep-eased trajectory interpolation, half-open
  cue intervals (`jump` lifts one sprite-height and beats `wave`),
  sprite box rasterisation, optional `sprites` sheet frames per
  pose. Full pixel formulas are in its header.
- `world_producer.py` — `example.world`. Procedural 16x12-testable
  views: sky/road/tram for `street-approach`, wall/window/
  reflection/mullions for `cafe-window`, keyed by floored world
  frame. Requested times are world times in frames (body time).
  Full pixel formulas are in its header.
- `prerendered-mink.json` — pre-rendered equivalent frames at
  local frames 0, 48, 120, 132 (16x12 RGBA, with labels).
- `prerendered-world.json` — pre-rendered equivalent frames for
  (`street-approach`, world 0), (`street-approach`, world 96),
  (`cafe-window`, world 96) (16x12 RGB, with labels).

The pre-rendered fixtures were computed from the formulas
documented in the producer headers, not captured from adapter
runs; the tests additionally pin hand-derived literal anchor
pixels so a shared formula mistake cannot pass silently.

## Adapters freeze (OCD-10c conditions, in `open_timeline/adapters.py`)

- On timeout (or output overflow) the whole producer process
  group is killed (`start_new_session=True` plus `os.killpg`), so
  a grandchild does not survive; the motion-world tests prove it
  with a spawning stub.
- Admission requires an absolute path or an explicit per-entry
  `root`, refuses a symlink-followed target escaping that root,
  and verifies an optional pinned `sha256` before execution
  (`Admission.allow(..., root=..., sha256=...)` or an entry object).
- Stdout and stderr are streamed in bounded chunks counted
  against the byte limit as they arrive, instead of buffering the
  whole response first.

## The explicit path

```text
python3 -m pytest -q tests/test_motion_world.py
```

From Python (the only supported entry point; there is no CLI):

```python
from open_timeline.adapters import Admission, execute_producer

result = execute_producer(
    document, "C0/foreground/performer",
    Admission.allow("example.mink", "examples/motion-world/mink_producer.py",
                    sha256="<64 hex of the file bytes>"),
    "out", local_times=[48], geometry={"width": 16, "height": 12},
)
```

## Decisions (smallest consistent behaviour, spec-silent points)

- Trajectory/cue data live in the producer declaration defaults
  (opaque control JSON): the timeline format carries the creative
  data and its coordinate space/interpolation, while pose/action
  semantics stay owned by the producer, per the design excerpt.
  Percentages are rational wires with unit `percent`; cue times
  are frames. Ease-in-out is the exact smoothstep `3u^2 - 2u^3`;
  ends hold; cue intervals are half-open; jump beats wave.
- `size: 25%` means a sprite box of `floor(edge * 25 / 100)`
  pixels per axis (minimum 1), centred by rounding the exact
  centre to the nearest pixel, ties toward the later pixel.
- Seek agreement: the mink is seekable (pure function of local
  time, `access: direct`); the world is sequence-only, so a direct
  or backwards request is `UNSUPPORTED_SEEK` and in-order replay
  is the agreed access. World requested times are world frames
  (body time), so the window occurrence's `in` of 96 is the
  4s world-time offset — no second offset is stored in controls.
- The `sprites` slot is optional (cardinality chosen here): when
  supplied, pose frames sample the sheet at the canvas pixel;
  when absent, the documented procedural pattern is used. Unknown
  slot names are refused by adapters before launch.
- Layer order follows the profile: later picture tracks draw
  above earlier ones, so the flat mink overlay composites over
  the world plate; it is not depth-sorted inside the world.
