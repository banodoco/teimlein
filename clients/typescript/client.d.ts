// Types for client.mjs (OCD-9). Plain .mjs at runtime; these
// declarations are the only TypeScript-specific surface and need
// no build step. Shapes mirror the Section 12 batch protocol and
// the inspect CLI JSON, without reimplementing any editing rule.

export type JsonValue =
  | null
  | boolean
  | number
  | string
  | JsonValue[]
  | { [key: string]: JsonValue };

export interface RationalWire {
  num: string;
  den: string;
  unit: string;
}

/** One Section 12.1 batch request, as decoded JSON. */
export interface BatchRequest {
  schema_version: number;
  profile_id: string;
  basis: { document_id: string; basis_id?: string };
  clock_policy?: { fps: RationalWire };
  operations: Array<Record<string, JsonValue>>;
  expected_reads?: Array<{ path: string; value: JsonValue }>;
  [key: string]: JsonValue | undefined;
}

export interface Diagnostic {
  stage: string;
  code: string;
  path: string;
  expected: JsonValue;
  actual: JsonValue;
  remedy: string;
  operation_index?: number;
  paths?: string[];
  kind?: string;
  [key: string]: JsonValue | undefined;
}

export interface WindowChange {
  id: string;
  before: {
    start: RationalWire;
    end: RationalWire;
  };
  after: {
    start: RationalWire;
    end: RationalWire;
  };
}

export interface BatchResultEntry {
  id: string | null;
  status: string;
  changed_ids: string[];
  windows?: WindowChange[];
  diagnostics: Diagnostic[];
}

export interface PatchEntry {
  path: string;
  before?: JsonValue;
  after?: JsonValue;
}

/** One Section 12.3 batch response, as decoded JSON. */
export interface BatchResponse {
  schema_version: number;
  profile_id: string;
  basis: { document_id: string | null; basis_id: string | null };
  status: "applied" | "previewed" | "refused" | string;
  results: BatchResultEntry[];
  patch: PatchEntry[] | null;
  omissions: Array<Record<string, JsonValue>>;
}

export interface ClientOptions {
  /** Repository root holding open_timeline/ (default: two levels above client.mjs). */
  repoRoot?: string;
  /** Python executable for the CLI (default: OPEN_TIMELINE_PYTHON or "python3"). */
  python?: string;
}

export interface InspectOptions extends ClientOptions {
  at?: number;
  outline?: boolean;
  uses?: boolean;
  name?: string;
  definition?: string;
  placement?: string;
  track?: string;
  selectPlacement?: string;
  selectName?: string;
  impactPlacement?: string;
  impactDefinition?: string;
  impactDefault?: string;
  limit?: number;
}

export class ClientError extends Error {
  diagnostic: Diagnostic | Record<string, JsonValue> | null;
  exitCode: number | null;
  stdout: string;
  stderr: string;
  constructor(
    message: string,
    fields?: {
      diagnostic?: Diagnostic | Record<string, JsonValue> | null;
      exitCode?: number | null;
      stdout?: string;
      stderr?: string;
    },
  );
}

/**
 * Run one Section 12 batch against an editable-view document.
 * An applied batch rewrites the document; a refused batch
 * (patch null, empty changed_ids) is returned, not thrown.
 */
export declare function batch(
  documentPath: string,
  request: BatchRequest | Record<string, JsonValue>,
  options?: ClientOptions,
): BatchResponse;

/** Run one inspect query; a diagnostic refusal throws ClientError. */
export declare function inspect(
  documentPath: string,
  options?: InspectOptions,
): Record<string, JsonValue>;
