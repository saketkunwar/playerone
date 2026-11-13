/** REST calls for Project changes. Each carries X-Capme-Client-Id so the backend accepts it (Req 1.6, 20.3). */
import { parseProject } from "./model";
import type { Project } from "./model";

export type FetchLike = (
  url: string,
  init: { method: string; headers: Record<string, string>; body?: string },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

export interface ProjectApi {
  create(body: Record<string, unknown>): Promise<Project>;
  edit(projectId: string, body: Record<string, unknown>): Promise<Project>;
  archive(projectId: string): Promise<Project>;
  unarchive(projectId: string): Promise<Project>;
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

export function makeProjectApi(fetchFn: FetchLike, clientId: string): ProjectApi {
  const headers = {
    "Content-Type": "application/json",
    "X-Capme-Client-Id": clientId,
  };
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
  };
}
