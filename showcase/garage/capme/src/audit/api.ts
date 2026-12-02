/** REST calls for hydration, audit navigation, export and deletion (design A16, Req 17). */

export type AuditFetch = (
  url: string,
  init: { method: string; headers: Record<string, string> },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown>; text: () => Promise<string>; blob: () => Promise<Blob> }>;

export type Rec = Record<string, unknown>;
export const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);
export const asList = (v: unknown): Rec[] => (Array.isArray(v) ? v.filter(isRec) : []);
export const asStr = (v: unknown): string => (typeof v === "string" ? v : "");

export interface AuditTurnRow {
  turn_index: number;
  csp_message_id: string | null;
  presenter_status: string | null;
  record_sha256: string;
}

export interface AuditLedgerRow {
  entry_id: string;
  headline: string;
  status: string;
  /** The CSP the entry points at, from `message_id` or `csp_ref`. */
  csp_message_id: string | null;
}

export interface AuditIndex {
  turns: AuditTurnRow[];
  ledger: AuditLedgerRow[];
}

export interface DiffEntry {
  path: string;
  change: string;
  entry_sha256: string;
}

export interface AuditAction {
  action_kind: string;
  summary: string;
  outcome: string;
  /** The decision line of the Turn_Record, when present: surface and option. */
  permission: { surface: string; option_kind: string; request_id: string } | null;
  diff_entries: DiffEntry[];
}

export interface AuditPermission {
  request_key: string;
  state: string;
  option_sent: string | null;
  received_at: number | null;
  answered_at: number | null;
}

export interface AuditUngated {
  ungated_id: string;
  source: string;
  /** The stored detail, as text. */
  detail: string;
  ledger_entry_id: string;
}

export interface AuditCheckRun {
  check_run_id: string;
  name: string;
  argv: string[];
  result: string | null;
  exit_code: number | null;
  started_at: number | null;
  ended_at: number | null;
  /** The redacted tail of the output, or null when it was not kept. */
  output: string | null;
}

export interface AuditTurn {
  turn_index: number;
  record_sha256: string;
  csp_message_id: string | null;
  line_count: number;
  diff_available: boolean;
  diff_entries: DiffEntry[];
  actions: AuditAction[];
  permission_requests: AuditPermission[];
  ungated: AuditUngated[];
}

export interface AuditSpan {
  span_id: string;
  source_id: string | null;
  source_title: string;
  start: number;
  end: number;
  text: string;
}

export interface AuditClaim {
  statement: string;
  cited_span_ids: string[];
  /** The derivation the engine computed for the claim, or null when the stored CSP does not say. */
  derivation: string | null;
}

export interface AuditCsp {
  message_id: string;
  claims: AuditClaim[];
  spans: AuditSpan[];
}

export interface ExportResult {
  bundle: string;
  download: string;
  verified: boolean;
  failures: string[];
}

export interface DeleteResult {
  snapshots_removed: string[];
}

const nullableStr = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);
const entries = (v: unknown): DiffEntry[] =>
  asList(v).map((e) => ({ path: asStr(e.path), change: asStr(e.change), entry_sha256: asStr(e.entry_sha256) }));

export function parseIndex(raw: unknown): AuditIndex {
  const body = isRec(raw) ? raw : {};
  return {
    turns: asList(body.turns).map((t) => ({
      turn_index: typeof t.turn_index === "number" ? t.turn_index : 0,
      csp_message_id: nullableStr(t.csp_message_id),
      presenter_status: nullableStr(t.presenter_status),
      record_sha256: asStr(t.record_sha256),
    })),
    ledger: asList(body.ledger).map((e) => ({
      entry_id: asStr(e.entry_id),
      headline: asStr(e.bluf_headline),
      status: asStr(e.status),
      csp_message_id: nullableStr(e.message_id) ?? nullableStr(e.csp_ref),
    })),
  };
}

export function parseTurn(raw: unknown): AuditTurn {
  const body = isRec(raw) ? raw : {};
  const diff = isRec(body.work_diff) ? body.work_diff : null;
  return {
    turn_index: typeof body.turn_index === "number" ? body.turn_index : 0,
    record_sha256: asStr(body.record_sha256),
    csp_message_id: nullableStr(body.csp_message_id),
    line_count: Array.isArray(body.lines) ? body.lines.length : 0,
    diff_available: diff !== null && diff.available === true,
    diff_entries: diff === null ? [] : entries(diff.entries),
    actions: asList(body.actions).map((a) => {
      const p = isRec(a.permission) ? a.permission : null;
      return {
        action_kind: asStr(a.action_kind),
        summary: asStr(a.summary) || asStr(a.command),
        outcome: asStr(a.outcome),
        permission:
          p === null
            ? null
            : { surface: asStr(p.surface), option_kind: asStr(p.option_kind), request_id: asStr(p.request_id) },
        diff_entries: entries(a.diff_entries),
      };
    }),
    permission_requests: asList(body.permission_requests).map((r) => ({
      request_key: asStr(r.request_key),
      state: asStr(r.state),
      option_sent: nullableStr(r.option_sent),
      received_at: typeof r.received_at === "number" ? r.received_at : null,
      answered_at: typeof r.answered_at === "number" ? r.answered_at : null,
    })),
    ungated: asList(body.ungated).map((u) => ({
      ungated_id: asStr(u.ungated_id),
      source: asStr(u.source),
      detail: typeof u.detail === "string" ? u.detail : JSON.stringify(u.detail ?? ""),
      ledger_entry_id: asStr(u.ledger_entry_id),
    })),
  };
}

export function parseCheckRun(raw: unknown): AuditCheckRun {
  const body = isRec(raw) ? raw : {};
  const num = (v: unknown): number | null => (typeof v === "number" ? v : null);
  return {
    check_run_id: asStr(body.check_run_id),
    name: asStr(body.name),
    argv: Array.isArray(body.argv) ? body.argv.map(String) : [],
    result: nullableStr(body.result),
    exit_code: num(body.exit_code),
    started_at: num(body.started_at),
    ended_at: num(body.ended_at),
    output: nullableStr(body.output),
  };
}

export function parseCsp(raw: unknown): AuditCsp {
  const body = isRec(raw) ? raw : {};
  const stored = asList(body.audit_claims); // the stored CSP's own claims, in the same order as `claims`
  return {
    message_id: asStr(body.message_id),
    claims: asList(body.claims).map((c, i) => ({
      statement: asStr(c.statement),
      cited_span_ids: Array.isArray(c.cited_span_ids) ? c.cited_span_ids.map(String) : [],
      derivation: nullableStr(stored[i]?.derivation),
    })),
    spans: asList(body.spans).map((s) => ({
      span_id: asStr(s.span_id),
      source_id: nullableStr(s.source_id),
      source_title: asStr(s.source_title),
      start: typeof s.start === "number" ? s.start : 0,
      end: typeof s.end === "number" ? s.end : 0,
      text: asStr(s.text),
    })),
  };
}

export interface AuditApi {
  index(sessionId: string): Promise<AuditIndex>;
  turn(sessionId: string, turnIndex: number): Promise<AuditTurn>;
  checkRun(sessionId: string, checkRunId: string): Promise<AuditCheckRun>;
  csp(messageId: string): Promise<AuditCsp>;
  /** The snapshot bytes of a span (UTF-8 text). */
  bytes(sourceId: string, start: number, end: number): Promise<string>;
  exportSession(sessionId: string): Promise<ExportResult>;
  deleteSession(sessionId: string): Promise<DeleteResult>;
  /** The exported zip. The bearer header is needed, so it is fetched and not linked. */
  download(path: string): Promise<Blob>;
}

export function makeAuditApi(fetchFn: AuditFetch, headers: Record<string, string>): AuditApi {
  async function call(method: string, url: string): Promise<{ json: () => Promise<unknown>; text: () => Promise<string>; blob: () => Promise<Blob> }> {
    const res = await fetchFn(url, { method, headers });
    if (!res.ok) throw new Error(`request failed (${String(res.status)})`);
    return res;
  }
  const enc = encodeURIComponent;
  return {
    async index(sid) {
      return parseIndex(await (await call("GET", `/api/agent/sessions/${enc(sid)}/audit`)).json());
    },
    async turn(sid, n) {
      return parseTurn(await (await call("GET", `/api/agent/sessions/${enc(sid)}/turns/${String(n)}`)).json());
    },
    async checkRun(sid, id) {
      return parseCheckRun(await (await call("GET", `/api/agent/sessions/${enc(sid)}/checks/${enc(id)}`)).json());
    },
    async csp(id) {
      return parseCsp(await (await call("GET", `/api/csp/${enc(id)}`)).json());
    },
    async bytes(sourceId, start, end) {
      return (await call("GET", `/api/sources/${enc(sourceId)}/bytes?start=${String(start)}&end=${String(end)}`)).text();
    },
    async exportSession(sid) {
      const body = await (await call("POST", `/api/agent/sessions/${enc(sid)}/export`)).json();
      const r = isRec(body) ? body : {};
      return {
        bundle: asStr(r.bundle),
        download: asStr(r.download),
        verified: r.verified === true,
        failures: Array.isArray(r.failures) ? r.failures.map(String) : [],
      };
    },
    async download(path) {
      return (await call("GET", path)).blob();
    },
    async deleteSession(sid) {
      const body = await (await call("DELETE", `/api/agent/sessions/${enc(sid)}`)).json();
      const r = isRec(body) ? body : {};
      return { snapshots_removed: Array.isArray(r.snapshots_removed) ? r.snapshots_removed.map(String) : [] };
    },
  };
}
