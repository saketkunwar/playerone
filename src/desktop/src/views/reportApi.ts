/** REST calls and pure helpers for the catch-up report (design A27, Req 27). */
import type { ViewData, ViewDocument, ViewSpec } from "./types";

export type ReportFetch = (
  url: string,
  init: { method: string; headers: Record<string, string>; body?: string },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

export const REPORT_TEMPLATES: readonly { id: string; label: string }[] = [
  { id: "catch_up", label: "Catch-up" },
  { id: "failures_and_fixes", label: "Failures and fixes" },
  { id: "what_changed", label: "What changed" },
  { id: "cost", label: "Cost" },
];

export interface UnseenCounts {
  counts: Record<string, number>;
  open_items: number;
  since: string;
  until: string;
}

export interface StoredReportRow {
  report_id: string;
  template_id: string;
  window_start: string;
  window_end: string;
  layout: "ARRANGED" | "DEFAULT";
  created_at: string;
}

export interface ReportDoc {
  report_id: string;
  project_id: string;
  template_id: string;
  window_start: string;
  window_end: string;
  layout: "ARRANGED" | "DEFAULT";
  spec: ViewSpec;
  data: Record<string, ViewData | null>;
  data_sha256: string;
  created_at: string;
}

export type ReportRequest =
  | { window: "since_marker"; template_id: string }
  | { window: "range"; template_id: string; start: string; end: string };

export interface ReportApi {
  unseen(projectId: string): Promise<UnseenCounts>;
  generate(projectId: string, request: ReportRequest): Promise<ReportDoc>;
  list(projectId: string): Promise<StoredReportRow[]>;
  open(reportId: string): Promise<ReportDoc>;
  markSeen(reportId: string): Promise<void>;
}

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);

export class ReportApiError extends Error {}

export function parseUnseen(raw: unknown): UnseenCounts {
  const body = isRec(raw) ? raw : {};
  const counts: Record<string, number> = {};
  if (isRec(body.counts)) for (const [k, v] of Object.entries(body.counts)) if (typeof v === "number") counts[k] = v;
  return {
    counts,
    open_items: typeof body.open_items === "number" ? body.open_items : 0,
    since: typeof body.since === "string" ? body.since : "",
    until: typeof body.until === "string" ? body.until : "",
  };
}

export function parseReportRows(raw: unknown): StoredReportRow[] {
  const rows: StoredReportRow[] = [];
  for (const r of Array.isArray(raw) ? raw : []) {
    if (!isRec(r) || typeof r.report_id !== "string") continue;
    rows.push({
      report_id: r.report_id,
      template_id: String(r.template_id ?? ""),
      window_start: String(r.window_start ?? ""),
      window_end: String(r.window_end ?? ""),
      layout: r.layout === "DEFAULT" ? "DEFAULT" : "ARRANGED",
      created_at: String(r.created_at ?? ""),
    });
  }
  return rows;
}

export function parseReportDoc(raw: unknown): ReportDoc {
  if (!isRec(raw) || typeof raw.report_id !== "string" || !isRec(raw.spec) || !isRec(raw.data)) {
    throw new ReportApiError("unexpected report response");
  }
  return {
    report_id: raw.report_id,
    project_id: String(raw.project_id ?? ""),
    template_id: String(raw.template_id ?? ""),
    window_start: String(raw.window_start ?? ""),
    window_end: String(raw.window_end ?? ""),
    layout: raw.layout === "DEFAULT" ? "DEFAULT" : "ARRANGED",
    spec: raw.spec as unknown as ViewSpec,
    data: raw.data as Record<string, ViewData | null>,
    data_sha256: String(raw.data_sha256 ?? ""),
    created_at: String(raw.created_at ?? ""),
  };
}

/** The View_Document the View_Compiler reads (task 25.9). */
export function reportDocument(report: ReportDoc): ViewDocument {
  return { spec: report.spec, data: report.data, data_sha256: report.data_sha256, computed_at: report.created_at };
}

/** True when the report holds a narrative written by the model (Req 27.7). */
export function hasModelNarrative(report: ReportDoc): boolean {
  return Object.values(report.data).some((d) => d !== null && d.shape === "text" && d.value.author === "MODEL");
}

/** The agent session a report link points into: ids of turns, check runs and diffs start with it. */
export function sessionOfRef(ref: string): string {
  const at = ref.indexOf(":");
  return at < 0 ? ref : ref.slice(0, at);
}

/** Window picker input (a `datetime-local` value, read as UTC) to an ISO instant, or null. */
export function toInstant(local: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(local)) return null;
  const t = Date.parse(`${local.length === 16 ? `${local}:00` : local}Z`);
  return Number.isNaN(t) ? null : new Date(t).toISOString();
}

export function requestFor(mode: "since_marker" | "range", template: string, start: string, end: string): ReportRequest | string {
  if (mode === "since_marker") return { window: "since_marker", template_id: template };
  const s = toInstant(start);
  const e = toInstant(end);
  if (s === null || e === null) return "Pick a start and an end.";
  if (s >= e) return "The start must be before the end.";
  return { window: "range", template_id: template, start: s, end: e };
}

export function makeReportApi(
  fetchFn: ReportFetch,
  clientId: string,
  headers: Record<string, string>,
): ReportApi {
  const call = async (method: string, url: string, body?: Rec): Promise<unknown> => {
    const res = await fetchFn(url, body === undefined ? { method, headers } : { method, headers, body: JSON.stringify(body) });
    const parsed: unknown = await res.json().catch(() => null);
    if (!res.ok) {
      const d = isRec(parsed) && typeof parsed.detail === "string" ? parsed.detail : `request failed (${String(res.status)})`;
      throw new ReportApiError(d);
    }
    return parsed;
  };
  const p = (id: string, tail: string): string => `/api/projects/${encodeURIComponent(id)}${tail}`;
  return {
    unseen: async (id) => parseUnseen(await call("GET", `${p(id, "/unseen")}?client_id=${encodeURIComponent(clientId)}`)),
    generate: async (id, request) => parseReportDoc(await call("POST", p(id, "/reports"), { client_id: clientId, ...request })),
    list: async (id) => parseReportRows(await call("GET", p(id, "/reports"))),
    open: async (rid) => parseReportDoc(await call("GET", `/api/reports/${encodeURIComponent(rid)}`)),
    markSeen: async (rid) => { await call("POST", `/api/reports/${encodeURIComponent(rid)}/seen`); },
  };
}
