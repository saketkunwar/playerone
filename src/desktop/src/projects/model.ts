/** Project data types, parsing and form conversion for the Desktop_Client (Req 1.6, 14.8, 20.3). */

export interface SourceFolder {
  path: string;
  label: string;
}

export type Backend = "KIRO_ACP" | "DIRECT";

/** Approval mode of a Project: how much the agent may do without asking (backend ``autonomy``). */
export type Autonomy = "ASK" | "ROUTINE" | "YOLO";

export const AUTONOMY_LEVELS: readonly Autonomy[] = ["ASK", "ROUTINE", "YOLO"];

/** One line per mode, shown under the selector. Hard stops apply in every mode. */
export const AUTONOMY_HELP: Readonly<Record<Autonomy, string>> = {
  ASK: "Asks before every command and file write. Reads inside the project need no approval.",
  ROUTINE: "Writes inside the project and the allowed commands below run without asking. Anything else asks.",
  YOLO: "Every command and write inside the project runs without asking.",
};

export const HARD_STOP_NOTE =
  "In every mode, sudo, writes outside the project and protected paths (.git, .env, keys) are blocked, and commands that cannot be analysed (such as python -c) still ask.";

const parseAutonomy = (v: unknown): Autonomy => (v === "ROUTINE" || v === "YOLO" ? v : "ASK");

export interface Project {
  project_id: string;
  name: string;
  root: string;
  source_folders: SourceFolder[];
  default_backend: Backend;
  kiro_model: string | null;
  kiro_effort: string | null;
  critical_scopes: string[];
  check_commands: string[];
  budgets: Record<string, number>;
  diff_ignore: string[];
  autonomy: Autonomy;
  routine_commands: string[];
  archived: boolean;
}

/** One row of the `project.list` event payload. */
export interface ProjectSummary {
  project_id: string;
  name: string;
  default_backend: string;
  archived: boolean;
}

export interface SessionRow {
  agent_session_id: string;
  project_id: string;
  status: string;
  title?: string;
  /** Spec_Inspector verdict when one exists. */
  verdict?: string | null;
  /** Unresolved Ungated_Actions: while above 0 the session accepts no new prompt. */
  hold?: number;
}

/** Fixed Critical_Scopes shown read-only (Req 1.5). Path-dependent defaults come from the backend. */
export const DEFAULT_CRITICAL_SCOPES: readonly string[] = [
  "outside:/**",
  ".git/**",
  "**/.env*",
  "**/*secret*",
  "**/*.pem",
  "**/*.key",
];

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);
const strList = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

export function parseProjectList(payload: unknown): ProjectSummary[] {
  if (!isRec(payload) || !Array.isArray(payload.projects)) return [];
  const out: ProjectSummary[] = [];
  for (const p of payload.projects) {
    if (!isRec(p) || typeof p.project_id !== "string" || typeof p.name !== "string") continue;
    out.push({
      project_id: p.project_id,
      name: p.name,
      default_backend: typeof p.default_backend === "string" ? p.default_backend : "KIRO_ACP",
      archived: p.archived === true,
    });
  }
  return out;
}

export function parseProject(raw: unknown): Project | null {
  if (!isRec(raw) || typeof raw.project_id !== "string" || typeof raw.name !== "string" || typeof raw.root !== "string") {
    return null;
  }
  const folders: SourceFolder[] = [];
  if (Array.isArray(raw.source_folders)) {
    for (const f of raw.source_folders) {
      if (isRec(f) && typeof f.path === "string") folders.push({ path: f.path, label: typeof f.label === "string" ? f.label : "" });
    }
  }
  const budgets: Record<string, number> = {};
  if (isRec(raw.budgets)) {
    for (const [k, v] of Object.entries(raw.budgets)) if (typeof v === "number") budgets[k] = v;
  }
  return {
    project_id: raw.project_id,
    name: raw.name,
    root: raw.root,
    source_folders: folders,
    default_backend: raw.default_backend === "DIRECT" ? "DIRECT" : "KIRO_ACP",
    kiro_model: typeof raw.kiro_model === "string" ? raw.kiro_model : null,
    kiro_effort: typeof raw.kiro_effort === "string" ? raw.kiro_effort : null,
    critical_scopes: strList(raw.critical_scopes),
    check_commands: strList(raw.check_commands),
    budgets,
    diff_ignore: strList(raw.diff_ignore),
    autonomy: parseAutonomy(raw.autonomy),
    routine_commands: strList(raw.routine_commands),
    archived: raw.archived === true,
  };
}

/** Editable text form of a Project: list fields are one entry per line, budgets are `name=number` lines. */
export interface ProjectForm {
  name: string;
  root: string;
  source_folders: SourceFolder[];
  default_backend: Backend;
  /** Empty means the server default (qwen3-coder-next, medium). */
  kiro_model: string;
  kiro_effort: string;
  critical_scopes: string;
  check_commands: string;
  budgets: string;
  diff_ignore: string;
  autonomy: Autonomy;
  /** One command glob per line; used in ROUTINE mode. */
  routine_commands: string;
}

export function emptyForm(): ProjectForm {
  return {
    name: "",
    root: "",
    source_folders: [],
    default_backend: "KIRO_ACP",
    kiro_model: "",
    kiro_effort: "",
    critical_scopes: "",
    check_commands: "",
    budgets: "",
    diff_ignore: "",
    autonomy: "ASK",
    routine_commands: "",
  };
}

export function formFromProject(p: Project): ProjectForm {
  return {
    name: p.name,
    root: p.root,
    source_folders: p.source_folders.map((f) => ({ ...f })),
    default_backend: p.default_backend,
    kiro_model: p.kiro_model ?? "",
    kiro_effort: p.kiro_effort ?? "",
    critical_scopes: p.critical_scopes.join("\n"),
    check_commands: p.check_commands.join("\n"),
    budgets: Object.entries(p.budgets)
      .map(([k, v]) => `${k}=${String(v)}`)
      .join("\n"),
    diff_ignore: p.diff_ignore.join("\n"),
    autonomy: p.autonomy,
    routine_commands: p.routine_commands.join("\n"),
  };
}

export function lines(text: string): string[] {
  return text
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l !== "");
}

export function parseBudgets(text: string): { budgets: Record<string, number>; errors: string[] } {
  const budgets: Record<string, number> = {};
  const errors: string[] = [];
  for (const line of lines(text)) {
    const i = line.indexOf("=");
    const key = i < 0 ? "" : line.slice(0, i).trim();
    const raw = i < 0 ? "" : line.slice(i + 1).trim();
    const n = raw === "" ? Number.NaN : Number(raw);
    if (key === "" || !Number.isFinite(n) || n < 0) errors.push(`Budget line "${line}" must look like name=number`);
    else budgets[key] = n;
  }
  return { budgets, errors };
}

export function validateForm(form: ProjectForm): string[] {
  const errors: string[] = [];
  const name = form.name.trim();
  if (name === "" || name.length > 80) errors.push("Name must be 1 to 80 characters");
  if (!form.root.trim().startsWith("/")) errors.push("Root must be an absolute path");
  for (const f of form.source_folders) {
    if (!f.path.trim().startsWith("/")) errors.push(`Source folder "${f.path}" must be an absolute path`);
    if (f.label.trim() === "") errors.push(`Source folder "${f.path}" needs a label`);
  }
  errors.push(...parseBudgets(form.budgets).errors);
  return errors;
}

/** Request body for create (full) and edit (same fields; the backend treats absent as unchanged). */
export function toRequestBody(form: ProjectForm): Record<string, unknown> {
  return {
    name: form.name.trim(),
    root: form.root.trim(),
    source_folders: form.source_folders.map((f) => ({ path: f.path.trim(), label: f.label.trim() })),
    default_backend: form.default_backend,
    ...(form.kiro_model !== "" ? { kiro_model: form.kiro_model } : {}),
    ...(form.kiro_effort !== "" ? { kiro_effort: form.kiro_effort } : {}),
    critical_scopes: lines(form.critical_scopes),
    check_commands: lines(form.check_commands),
    budgets: parseBudgets(form.budgets).budgets,
    diff_ignore: lines(form.diff_ignore),
    autonomy: form.autonomy,
    routine_commands: lines(form.routine_commands),
  };
}

export interface ProjectHomeRow {
  project: ProjectSummary;
  sessions: SessionRow[];
  pending_approvals: number;
}

/** Group sessions and pending-approval counts under each Project; non-archived first, then by name. */
export function buildHomeRows(
  projects: readonly ProjectSummary[],
  sessions: readonly SessionRow[],
  pendingByProject: Readonly<Record<string, number>>,
  showArchived: boolean,
): ProjectHomeRow[] {
  return projects
    .filter((p) => showArchived || !p.archived)
    .map((project) => ({
      project,
      sessions: sessions.filter((s) => s.project_id === project.project_id),
      pending_approvals: pendingByProject[project.project_id] ?? 0,
    }))
    .sort((a, b) => Number(a.project.archived) - Number(b.project.archived) || a.project.name.localeCompare(b.project.name));
}

/** One model kiro-cli offers (from `GET /api/agent/models`). `effort_levels` is empty when the model has no effort setting. */
export interface KiroModel {
  id: string;
  credits: number | null;
  effort_levels: string[];
  default_effort: string | null;
}

export interface KiroModels {
  default_model: string;
  default_effort: string;
  models: KiroModel[];
}

export function parseKiroModels(raw: unknown): KiroModels | null {
  if (!isRec(raw) || !Array.isArray(raw.models)) return null;
  const models: KiroModel[] = [];
  for (const m of raw.models) {
    if (!isRec(m) || typeof m.id !== "string") continue;
    models.push({
      id: m.id,
      credits: typeof m.credits === "number" ? m.credits : null,
      effort_levels: strList(m.effort_levels),
      default_effort: typeof m.default_effort === "string" ? m.default_effort : null,
    });
  }
  return {
    default_model: typeof raw.default_model === "string" ? raw.default_model : "",
    default_effort: typeof raw.default_effort === "string" ? raw.default_effort : "medium",
    models,
  };
}
