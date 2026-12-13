// Sample: the Café trim through the TypeScript client (OCD-9).
//
// Run against a *copy* of a café basis document (an applied batch
// rewrites it):
//
//     node clients/typescript/example.mjs /tmp/cafe-copy.json
//
// Prints the batch response, then the inspect result at frame 72.
// The request below is the Section 12.1 wire shape with the values
// from corpus/cafe/ops/trim.json; the client sends it verbatim and
// makes no editing decision of its own. No build step, no npm
// dependencies: plain Node .mjs.

import { batch, inspect } from "./client.mjs";

const REQUEST = {
  schema_version: 0,
  profile_id: "provisional.open-timeline/otio-profile@0",
  basis: { document_id: "doc/cafe-twice", basis_id: "C0" },
  clock_policy: {
    fps: { num: "24", den: "1", unit: "frames_per_second" },
  },
  operations: [
    {
      id: "op1",
      op: "trim_use",
      target: "C0/picture/u2",
      expected_duration: { num: "72", den: "1", unit: "frames" },
      duration: { num: "60", den: "1", unit: "frames" },
    },
  ],
  expected_reads: [
    {
      path: "film/tracks[0]/items[1]/duration",
      value: { num: "72", den: "1", unit: "frames" },
    },
  ],
};

const documentPath = process.argv[2];
if (!documentPath) {
  console.error("usage: node example.mjs COPY-OF-CAFE-BASIS.json");
  process.exit(2);
}
console.log(JSON.stringify(batch(documentPath, REQUEST), null, 2));
console.log(JSON.stringify(inspect(documentPath, { at: 72 }), null, 2));
