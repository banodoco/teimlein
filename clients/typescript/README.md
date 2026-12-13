# TypeScript client sample (OCD-9)

One implementation, driven from TypeScript/JavaScript through the
existing CLI. `client.mjs` is plain Node ESM: no build step, no
npm dependencies. `client.d.ts` carries the types. The client
imports no timeline logic: it sends one Section 12 batch request
as JSON to `python -m open_timeline.edit batch PATH` and parses
the JSON response, and runs inspect queries the same way. It
reimplements no editing rule and builds no OTIO object or
metadata patch. A browser without Node needs a different host
(see `../DECISION.md`); this sample targets Node.

```js
import { batch, inspect } from "./client.mjs";

const response = batch("copy-of-cafe.json", REQUEST); // REQUEST: Section 12.1 object
if (response.status !== "applied") throw new Error(JSON.stringify(response.results));
const result = response.results[0];
// Check both, per OCD-9d: scoped ids and the per-result windows.
console.log(result.changed_ids, result.windows);

const at72 = inspect("copy-of-cafe.json", { at: 72 });
```

Run the sample against a copy of the café basis (an applied batch
rewrites its argument):

    cp corpus/cafe/inputs/basis.json /tmp/cafe.json
    node clients/typescript/example.mjs /tmp/cafe.json

See `../DECISION.md` for the CLI-versus-bindings-versus-browser
decision and the measured costs.
