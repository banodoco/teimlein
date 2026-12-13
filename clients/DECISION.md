# OCD-9 decision: CLI, native bindings, or browser integration

Recommendation: **keep the subprocess CLI for both clients**
(`python -m open_timeline.edit batch` for Section 12 batches,
`python -m open_timeline.inspect --json` for queries), with
multi-operation batches as the unit of work. Do not build native
bindings and do not port the editing rules to browser JavaScript
at this time. Revisit only on the triggers at the end.

Both shipped clients are thin serialise-spawn-parse wrappers:

- `clients/python/client.py` — `batch()` and `inspect_doc()`.
- `clients/typescript/client.mjs` (+ `client.d.ts`) — `batch()`
  and `inspect()`. Plain Node ESM, no build step, no npm
  dependencies.

Neither client imports timeline logic, computes a placement,
window, duration or clock, or builds any OTIO object or
`metadata.p` patch. Against the same café basis both clients
return byte-identical responses and byte-identical result files
for the café trim, a stale basis and an ambiguous (display-name)
target, and identical inspect results including the outline
clock (24/1 frames_per_second, 48000 Hz). That parity is proved
by `tests/test_two_clients.py`, which also checks the hard-coded
contract values (changed IDs, windows, patch, diagnostics)
independently of either client.

## Measured numbers

One host, medians of 7 runs, Python 3.13.18, Node v22.23.5,
café basis. Subprocess figures include process startup.

| Measurement | Median |
| --- | --- |
| Bare `python3 -c pass` | 10.4 ms |
| Bare `node -e ""` | 18.6 ms |
| Direct CLI inspect `--outline` | 53.4 ms |
| Python client inspect outline | 53.8 ms |
| JS client inspect, fresh `node` driver per call | 85.6 ms |
| JS client inspect, long-lived Node host | 52.0 ms |
| Python client single trim batch | 76.4 ms |
| JS client single trim, fresh driver per call | 94.7 ms |
| JS client single trim, long-lived Node host | 73.5 ms |
| Python client 3-operation batched batch | 62.6 ms |
| Python client same 3 operations as 3 singles | 209.1 ms |
| JS client 3-operation batched batch (fresh driver) | 93.1 ms |
| JS client same 3 as 3 singles (fresh driver) | 289.1 ms |
| In-process `inspect.outline()` work alone | 0.39 ms |
| In-process `edit.apply()` trim work alone | 3.48 ms |

Read-outs:

- The timeline work itself is 0.4–3.5 ms. Almost all CLI cost
  is interpreter startup plus imports, paid once per process.
  The client wrappers add no measurable cost over the direct
  CLI (53.8 ms vs 53.4 ms).
- A long-lived JS host pays the same ~52–74 ms as Python: the
  extra ~30 ms in the fresh-driver rows is Node startup, paid
  once per driver process, not per call. Neither client needs
  a retained *timeline* session; Section 14 v0 is fresh process
  per batch by design.
- Batching is the lever that matters: putting three operations
  in one batch costs about one single-operation batch and
  roughly a third of three sequential singles (209 ms, or
  289 ms through JS), and the batched result file is
  byte-identical to the sequential one.
- A native binding ceiling is therefore bounded: it could save
  at most the per-call process cost (~50 ms inspect, ~70 ms
  batch on this host), approaching the 0.4–3.5 ms in-process
  floor. That saving is real but small in absolute terms, and
  batching already removes it per operation.

## Comparison

| Axis | Subprocess CLI (chosen) | Native bindings | Browser integration |
| --- | --- | --- | --- |
| Same results both languages | By construction: one implementation, one wire | Two binding surfaces to keep exact | Needs a port; drift risk |
| Per-call cost here | 52–76 ms per process | → 0.4–3.5 ms work floor | Unmeasured (WASM startup) |
| Browser needs | None met: needs OS processes + Python + filesystem paths | None met: needs a native host binary | The only option that runs in a page |
| Build/maintenance cost | None: JSON in/out, stdlib only | Per-platform embeds (CPython in Node), GC/exception mapping, packaging | Package the Python implementation as WASM, or rewrite it in JS |
| Exact rational / strict JSON | Unchanged: wire rationals, CLI strict scan | Still crosses as wire strings | A JS rewrite must re-prove exact arithmetic and Section 11 diagnostics |

Browser notes: a browser page cannot spawn `python3`, so the CLI
client as shipped targets Node and Python hosts. A browser
product would have to package the *same Python implementation*
(WASM) rather than reimplement editing rules in JavaScript —
this card forbids client reimplementation, and a JS
reimplementation would need its own conformance proof for exact
rationals, identity precedence and diagnostics before it could
claim the same results. WASM startup and size are unmeasured
here and are the first thing to measure if a browser surface
becomes a requirement.

Native-binding notes: Python-hosted callers already have the
in-process callable API (`open_timeline.edit.apply`,
`open_timeline.inspect.*`) at the 0.4–3.5 ms floor; the Python
*client* here deliberately uses the CLI so the comparison with
TypeScript is like-for-like. A Node native binding means
embedding CPython per platform plus keeping two error and
lifetime surfaces identical — the measured prize is at most
~50–70 ms per process, which multi-operation batches already
amortise to a few ms per operation.

## Triggers to revisit

1. An interactive latency budget that a ~55–75 ms fresh-process
   call (or ~1–4 ms per operation inside a batch) breaks.
2. A browser-first product requirement — then measure WASM
   packaging of the existing implementation first, not a JS
   rewrite.
3. Call rates where three-process sequences (209–289 ms for
   three operations) dominate and callers cannot batch — the
   fix is a retained-process protocol version, still JSON,
   before it is a native binding.

Until a trigger fires, the CLI is the one implementation both
languages share.
