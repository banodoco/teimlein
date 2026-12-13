// TypeScript-language client for the one Open Timeline implementation (OCD-9).
//
// Plain .mjs for Node: no build step, no npm dependencies.
// client.d.ts carries the types; this file carries no editing rule.
// It serialises one Section 12 batch request as strict JSON on the
// stdin of `python -m open_timeline.edit batch PATH`, parses the one
// JSON response on stdout, and does the same for one
// `python -m open_timeline.inspect PATH --json` query. Every decision
// about identity, time, clocks, diagnostics and the normalised result
// stays in the existing CLI, which is also what the Python client in
// clients/python drives, so both languages observe identical changes,
// errors, clocks and results. This file never builds OTIO objects or
// metadata.p patches and never computes a placement, window, duration
// or clock value.
//
// Callers must still check the response themselves: on an applied
// batch, each result's `changed_ids` and, for time-changing
// operations, its `windows` list ({id, before, after} per use whose
// film range changed, target and rippled uses alike, OCD-9d). A
// refused batch (exit 1) is returned, not raised, with `patch: null`
// and empty `changed_ids`.
//
// Decisions
// ---------
// - Subprocess CLI only, via node:child_process spawnSync. Naming
//   inspect options maps them verbatim onto CLI flags; combining
//   modes or passing a non-integer `at`/`limit` throws TypeError
//   locally before any subprocess starts, because the CLI would
//   otherwise exit 2 with usage text instead of one JSON diagnostic.
// - Exit codes mirror the Python client: batch exit 0 (applied) and
//   1 (refused) return the parsed Section 12.3 response; batch
//   exit 2 and any inspect failure throw ClientError carrying the
//   parsed diagnostic. Unparseable stdout also throws ClientError.
// - Strict JSON out: the request is walked before serialisation and
//   any non-finite number, undefined, function, symbol or bigint
//   throws TypeError, because JSON.stringify would otherwise turn
//   Infinity/NaN into null and undefined into a dropped key.
//   Duplicate keys cannot occur in a JS object. Responses are
//   decoded with JSON.parse; the CLI already emits strict JSON.
// - Repository root: two levels above this file, overridable with
//   options.repoRoot or OPEN_TIMELINE_REPO_ROOT. The Python
//   executable defaults to "python3", overridable with
//   options.python or OPEN_TIMELINE_PYTHON; the Python client
//   defaults to its own sys.executable, so point both at the same
//   interpreter to compare like with like.
// - Fresh process per batch and per inspect query (Section 14, v0):
//   there is no retained session, so batched queries mean many
//   operations in one batch request, not many requests in one
//   process. See clients/DECISION.md for measured costs.

import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

export class ClientError extends Error {
  constructor(message, { diagnostic = null, exitCode = null, stdout = "", stderr = "" } = {}) {
    super(message);
    this.name = "ClientError";
    this.diagnostic = diagnostic;
    this.exitCode = exitCode;
    this.stdout = stdout;
    this.stderr = stderr;
  }
}

function repoRootOf(options) {
  if (options.repoRoot != null) return String(options.repoRoot);
  if (process.env.OPEN_TIMELINE_REPO_ROOT) return process.env.OPEN_TIMELINE_REPO_ROOT;
  const here = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(here, "..", "..");
}

function pythonOf(options) {
  if (options.python != null) return String(options.python);
  return process.env.OPEN_TIMELINE_PYTHON || "python3";
}

function assertStrictJson(value, at = "request", seen = new Set()) {
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new TypeError(`${at} holds a non-finite number; supply strict JSON`);
    }
    return;
  }
  if (value === null || typeof value === "string" || typeof value === "boolean") return;
  if (Array.isArray(value)) {
    if (seen.has(value)) throw new TypeError(`${at} is circular; supply strict JSON`);
    seen.add(value);
    value.forEach((item, i) => assertStrictJson(item, `${at}[${i}]`, seen));
    seen.delete(value);
    return;
  }
  if (typeof value === "object") {
    if (seen.has(value)) throw new TypeError(`${at} is circular; supply strict JSON`);
    seen.add(value);
    for (const [key, item] of Object.entries(value)) {
      assertStrictJson(item, `${at}/${key}`, seen);
    }
    seen.delete(value);
    return;
  }
  throw new TypeError(`${at} holds a ${typeof value}; supply strict JSON`);
}

function runCli(argv, root, python, inputText) {
  const existing = process.env.PYTHONPATH || "";
  const env = {
    ...process.env,
    PYTHONPATH: existing ? `${root}${path.delimiter}${existing}` : root,
    PYTHONDONTWRITEBYTECODE: "1",
  };
  const proc = spawnSync(python, ["-m", ...argv], {
    cwd: root,
    env,
    input: inputText,
    encoding: "utf-8",
    timeout: 180000,
    maxBuffer: 64 * 1024 * 1024,
  });
  if (proc.error) {
    throw new ClientError(`could not run ${python} -m ${argv[0]}: ${proc.error.message}`, {
      stderr: String(proc.stderr ?? ""),
    });
  }
  return proc;
}

function parseStdout(proc, what) {
  try {
    return JSON.parse(proc.stdout);
  } catch {
    throw new ClientError(`${what} did not emit one JSON object (exit ${proc.status})`, {
      exitCode: proc.status,
      stdout: proc.stdout ?? "",
      stderr: proc.stderr ?? "",
    });
  }
}

export function batch(documentPath, request, options = {}) {
  assertStrictJson(request);
  const payload = JSON.stringify(request);
  const root = repoRootOf(options);
  const proc = runCli(
    ["open_timeline.edit", "batch", String(documentPath)],
    root,
    pythonOf(options),
    payload,
  );
  const parsed = parseStdout(proc, "batch CLI");
  if ((proc.status === 0 || proc.status === 1) && parsed !== null
      && typeof parsed === "object" && "status" in parsed && "results" in parsed) {
    return parsed;
  }
  throw new ClientError(`batch CLI failed (exit ${proc.status})`, {
    diagnostic: parsed !== null && typeof parsed === "object" ? parsed : null,
    exitCode: proc.status,
    stdout: proc.stdout ?? "",
    stderr: proc.stderr ?? "",
  });
}

const INSPECT_MODES = [
  "at", "outline", "uses", "selectPlacement", "selectName",
  "impactPlacement", "impactDefinition", "impactDefault",
];

export function inspect(documentPath, options = {}) {
  const {
    at = null, outline = false, uses = false,
    name = null, definition = null, placement = null, track = null,
    selectPlacement = null, selectName = null,
    impactPlacement = null, impactDefinition = null, impactDefault = null,
    limit = null,
  } = options;
  const given = {
    at, outline, uses, selectPlacement, selectName,
    impactPlacement, impactDefinition, impactDefault,
  };
  const active = INSPECT_MODES.filter((key) => given[key] != null && given[key] !== false);
  if (active.length > 1) {
    throw new TypeError(`choose one inspection mode, got ${active.join(", ")}`);
  }
  for (const [label, value] of [["at", at], ["limit", limit]]) {
    if (value != null && !Number.isInteger(value)) {
      throw new TypeError(`${label} must be an integer`);
    }
  }
  const argv = ["open_timeline.inspect", String(documentPath), "--json"];
  if (at != null) argv.push("--at", String(at));
  else if (outline) argv.push("--outline");
  else if (uses) {
    argv.push("--uses");
    for (const [flag, value] of [["--name", name], ["--definition", definition],
                                 ["--placement", placement], ["--track", track]]) {
      if (value != null) argv.push(flag, String(value));
    }
  } else if (selectPlacement != null) argv.push("--select-placement", String(selectPlacement));
  else if (selectName != null) argv.push("--select-name", String(selectName));
  else if (impactPlacement != null) argv.push("--impact-placement", String(impactPlacement));
  else if (impactDefinition != null) argv.push("--impact-definition", String(impactDefinition));
  else if (impactDefault != null) argv.push("--impact-default", String(impactDefault));
  if (limit != null) argv.push("--limit", String(limit));
  const root = repoRootOf(options);
  const proc = runCli(argv, root, pythonOf(options));
  if (proc.status === 0) return parseStdout(proc, "inspect CLI");
  let parsed = null;
  try { parsed = JSON.parse(proc.stdout); } catch { parsed = null; }
  throw new ClientError(`inspect CLI failed (exit ${proc.status})`, {
    diagnostic: parsed !== null && typeof parsed === "object" ? parsed : null,
    exitCode: proc.status,
    stdout: proc.stdout ?? "",
    stderr: proc.stderr ?? "",
  });
}
