# Relocatable example (OCD-10e)

A portable folder that resolves the same result wherever it is moved.
Nothing in it names an absolute host path, and the working directory
is never consulted.

## Layout

- `document.json` — the editable view (Section 4). Placement
  `R0/picture/u1` follows the `plate` picture default to member `A`;
  `R0/picture/u2` is pinned to member `M`. Both read source
  `[24, 96)` of a 96-frame member.
- `media/plate-a.bin`, `media/plate-managed.bin` — the member bytes.
  Their `sha256:` digests are recorded in the document, the manifest
  and (for the managed member) the registry.
- `manifest.json` — the dependency manifest: the document and
  registry names plus every media locator with its content digest.
  All paths are relative to the manifest folder.
- `registry.json` — the independent managed-ID registry. It maps
  `managed:relocatable-plate` to `media/plate-managed.bin` (relative
  to the registry folder) and records `managed:relocatable-revoked`
  as revoked. A revoked or unknown managed ID yields no bytes; there
  is no path fallback.
- `missing-media.json` — a controlled missing-media example: member
  `A` names `media/plate-absent.bin`, which is not in the folder.
  Verification reports `UNRESOLVED` for that member and nothing
  falls forward to the managed member.

## Bases and identities

- A document-relative locator resolves against the folder holding
  the declaring document, never the working directory.
- A managed ID resolves only through the registry: the registry
  entry locator resolves against the registry folder (the managed
  authorized root), and a symlink that leaves that root is refused.
- Content identity is the `sha256:` digest over the exact bytes.
  The document member digest is the expected digest; the registry
  digest, when present, must agree with the bytes first.

## Check it

From the repository root:

```text
python3 -m open_timeline.locate examples/relocatable/document.json \
    --registry examples/relocatable/registry.json --json
python3 -m open_timeline.locate examples/relocatable/manifest.json --manifest --json
python3 -m pytest tests/test_relocatable.py -q
```

Copying the whole folder elsewhere and running the same commands
there gives the same result. The missing-media document exits
nonzero with an `UNRESOLVED` diagnostic.
