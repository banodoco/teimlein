# Renderable Café example (UF-2)

`cafe.json` is a copy of the Café basis document (`corpus/cafe/inputs/basis.json`)
whose members point at real media bytes in `media/` instead of the
absent `.mov` locators:

- `media/cafe-a.ppm` and `media/cafe-b.ppm`: binary PPM sequences
  (one `P6` header per frame, solid 4x3 colour, 96 frames each;
  frame `n` of A is red `n+1`, of B is green `n+1`);
- `media/score-s.wav`: stereo signed 16-bit PCM WAV at 48000 Hz,
  288000 samples per channel.

Every member `digest` (and the pin digest claim on the first picture
use) is the `sha256:` of the exact file bytes. The corpus is unchanged.

## Render it

```sh
python3 -m open_timeline.render examples/renderable/cafe.json --range 0..144 --out /tmp/cafe-renderable-out
```

The output directory must not exist or must be empty. The render writes
`frame_000000.ppm` … `frame_000143.ppm` and `audio.wav` there.

## Regenerate the media

```sh
python3 examples/renderable/generate_media.py
```

The generator is deterministic: re-running it reproduces byte-identical
`cafe.json` and media files. Picture frame `n` of the first picture
member is solid red `n+1` and of the second solid green `n+1`; audio
sample `n` is `(n % 257) - 128` on the left and its negation on the
right.

The document is a copy of the Café fixture with rewritten locators and
digests only; all other facts are the basis facts. Media here are
synthetic sample media (see `LICENSE.md`).
