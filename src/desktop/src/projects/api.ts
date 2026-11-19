/** REST calls for Project changes. Each carries X-Capme-Client-Id so the backend accepts it (Req 1.6, 20.3). */
import { parseKiroModels, parseProject } from "./model";
import type { KiroModels, Project } from "./model";
import type { BudgetRow } from "./BudgetPage";
import { parseMetrics } from "./MetricsPage";
import type { ProjectMetrics } from "./MetricsPage";
import { parseDoctor } from "./DoctorPage";
import { parseInspect } from "./InspectorPage";
import type { InspectReport } from "./InspectorPage";
import type { DoctorReport } from "./DoctorPage";
import type { SourceRow, SourceSkip } from "./SourcesPage";

export type FetchLike = (
  url: string,
  init: { method: string; headers: Record<string, string>; body?: string },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

export interface ProjectApi {
  create(body: Record<string, unknown>): Promise<Project>;
  edit(projectId: string, body: Record<string, unknown>): Promise<Project>;
  archive(projectId: string): Promise<Project>;
  unarchive(projectId: string): Promise<Project>;
  /** Indexed sources and the files skipped by the last scan (Req 12.4). */
  getSources(projectId: string): Promise<{ sources: SourceRow[]; skipped: SourceSkip[] }>;
  /** Used and limit per budget for today (Req 18.2). */
  getBudgets(projectId: string): Promise<BudgetRow[]>;
  /** p50 and p95 of the per-turn metrics, per backend (Req 22.2). */
  getMetrics(projectId: string): Promise<ProjectMetrics>;
  /** The Doctor's checks (Req 22.4). */
  getDoctor(): Promise<DoctorReport>;
  /** The Spec_Inspector report for the project root (Req 21.6). */
  getInspect(projectId: string): Promise<InspectReport>;
  /** The models kiro-cli offers, with effort levels. Optional so older callers still type-check. */
  getModels?(): Promise<KiroModels>;
}

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);

export function parseSources(raw: unknown): { sources: SourceRow[]; skipped: SourceSkip[] } {
  const body = isRec(raw) ? raw : {};
  const sources: SourceRow[] = [];
  for (const s of Array.isArray(body.sources) ? body.sources : []) {
    if (isRec(s) && typeof s.source_id === "string" && typeof s.title === "string") {
      sources.push({ source_id: s.source_id, title: s.title, byte_length: typeof s.byte_length === "number" ? s.byte_length : 0 });
    }
  }
  const skipped: SourceSkip[] = [];
  for (const s of Array.isArray(body.skipped) ? body.skipped : []) {
    if (isRec(s) && typeof s.path === "string") skipped.push({ path: s.path, reason: typeof s.reason === "string" ? s.reason : "" });
  }
  return { sources, skipped };
}

export function parseBudgetRows(raw: unknown): BudgetRow[] {
  const list = isRec(raw) && Array.isArray(raw.budgets) ? raw.budgets : [];
  const rows: BudgetRow[] = [];
  for (const b of list) {
    if (!isRec(b) || typeof b.key !== "string") continue;
    rows.push({
      key: b.key,
      label: typeof b.label === "string" ? b.label : b.key,
      used: typeof b.used === "number" ? b.used : 0,
      limit: typeof b.limit === "number" ? b.limit : null,
    });
  }
  return rows;
}

export class ProjectApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function detail(res: { json: () => Promise<unknown> }, status: number): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body === "object" && body !== null && "detail" in body && typeof body.detail === "string") return body.detail;
  } catch {
    /* fall through */
  }
  return `request failed (${String(status)})`;
}

/** Headers every REST call carries: the client id (Req 20.3) and, when known, the bearer token (Req 23.1). */
export function restHeaders(clientId: string, token?: string | null): Record<string, string> {
  return {
    "Content-Type": "application/json",
    "X-Capme-Client-Id": clientId,
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

export function makeProjectApi(fetchFn: FetchLike, clientId: string, token?: string | null): ProjectApi {
  const headers = restHeaders(clientId, token);
  async function read(url: string): Promise<unknown> {
    const res = await fetchFn(url, { method: "GET", headers });
    if (!res.ok) throw new ProjectApiError(res.status, await detail(res, res.status));
    return res.json();
  }
  async function call(method: string, url: string, body?: Record<string, unknown>): Promise<Project> {
    const res = await fetchFn(url, body === undefined ? { method, headers } : { method, headers, body: JSON.stringify(body) });
    if (!res.ok) throw new ProjectApiError(res.status, await detail(res, res.status));
    const project = parseProject(await res.json());
    if (project === null) throw new ProjectApiError(res.status, "unexpected response");
    return project;
  }
  const url = (id: string, tail = ""): string => `/api/projects/${encodeURIComponent(id)}${tail}`;
  return {
    create: (body) => call("POST", "/api/projects", body),
    edit: (id, body) => call("PATCH", url(id), body),
    archive: (id) => call("POST", url(id, "/archive")),
    unarchive: (id) => call("POST", url(id, "/unarchive")),
    getSources: async (id) => parseSources(await read(url(id, "/sources"))),
    getBudgets: async (id) => parseBudgetRows(await read(url(id, "/budgets"))),
    getMetrics: async (id) => parseMetrics(await read(url(id, "/metrics"))),
    getInspect: async (id) => parseInspect(await read(url(id, "/inspect"))),
    getDoctor: async () => parseDoctor(await read("/api/doctor")),
    getModels: async () => {
      const m = parseKiroModels(await read("/api/agent/models"));
      if (m === null) throw new ProjectApiError(200, "unexpected response");
      return m;
    },
  };
}
