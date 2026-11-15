import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  DEFAULT_CRITICAL_SCOPES,
  ProjectApiError,
  ProjectEditor,
  ProjectHome,
  buildHomeRows,
  emptyForm,
  formFromProject,
  makeProjectApi,
  parseBudgets,
  parseProject,
  parseProjectList,
  toRequestBody,
  validateForm,
} from "../../../src/desktop/src/projects";
import type { FetchLike } from "../../../src/desktop/src/projects";

const raw = {
  project_id: "p1",
  name: "Alpha",
  root: "/work/alpha",
  source_folders: [{ path: "/docs", label: "Docs" }],
  default_backend: "DIRECT",
  critical_scopes: ["x/**"],
  check_commands: ["pytest -q"],
  budgets: { credits: 5 },
  archived: false,
};

describe("project model", () => {
  it("parses a project list and skips malformed rows", () => {
    const l = parseProjectList({ projects: [{ project_id: "a", name: "A", archived: true }, { name: "x" }, 3] });
    expect(l).toEqual([{ project_id: "a", name: "A", default_backend: "KIRO_ACP", archived: true }]);
    expect(parseProjectList(null)).toEqual([]);
  });

  it("round-trips a project through the form to a request body", () => {
    const p = parseProject(raw);
    expect(p).not.toBeNull();
    const body = toRequestBody(formFromProject(p!));
    expect(body).toMatchObject({
      name: "Alpha",
      root: "/work/alpha",
      source_folders: [{ path: "/docs", label: "Docs" }],
      default_backend: "DIRECT",
      critical_scopes: ["x/**"],
      check_commands: ["pytest -q"],
      budgets: { credits: 5 },
    });
    expect(parseProject({ name: "no id" })).toBeNull();
  });

  it("validates the form", () => {
    expect(validateForm(emptyForm()).length).toBe(2);
    const ok = { ...emptyForm(), name: "n", root: "/r" };
    expect(validateForm(ok)).toEqual([]);
    expect(validateForm({ ...ok, source_folders: [{ path: "rel", label: "" }] }).length).toBe(2);
    expect(validateForm({ ...ok, budgets: "credits=abc" }).length).toBe(1);
  });

  it("parses budgets", () => {
    expect(parseBudgets("a=1\n b = 2.5 \n")).toEqual({ budgets: { a: 1, b: 2.5 }, errors: [] });
    expect(parseBudgets("a=-1\nnoequals").errors.length).toBe(2);
  });

  it("groups sessions and approvals per project, archived last", () => {
    const projects = [
      { project_id: "b", name: "B", default_backend: "KIRO_ACP", archived: true },
      { project_id: "a", name: "A", default_backend: "KIRO_ACP", archived: false },
    ];
    const sessions = [{ agent_session_id: "s1", project_id: "a", status: "RUNNING" }];
    expect(buildHomeRows(projects, sessions, { a: 2 }, false).map((r) => r.project.project_id)).toEqual(["a"]);
    const rows = buildHomeRows(projects, sessions, { a: 2 }, true);
    expect(rows.map((r) => r.project.project_id)).toEqual(["a", "b"]);
    expect(rows[0]?.pending_approvals).toBe(2);
    expect(rows[0]?.sessions).toHaveLength(1);
    expect(rows[1]?.pending_approvals).toBe(0);
  });
});

describe("project api", () => {
  it("sends the client id header and maps errors", async () => {
    const calls: { url: string; init: Parameters<FetchLike>[1] }[] = [];
    const fetchFn: FetchLike = (url, init) => {
      calls.push({ url, init });
      return Promise.resolve(
        url.endsWith("bad")
          ? { ok: false, status: 422, json: () => Promise.resolve({ detail: "root does not exist: /x" }) }
          : { ok: true, status: 200, json: () => Promise.resolve(raw) },
      );
    };
    const api = makeProjectApi(fetchFn, "c1");
    await api.create({ name: "A" });
    await api.edit("p 1", { name: "B" });
    await api.archive("p1");
    await api.unarchive("p1");
    expect(calls.map((c) => `${c.init.method} ${c.url}`)).toEqual([
      "POST /api/projects",
      "PATCH /api/projects/p%201",
      "POST /api/projects/p1/archive",
      "POST /api/projects/p1/unarchive",
    ]);
    expect(calls.every((c) => c.init.headers["X-Capme-Client-Id"] === "c1")).toBe(true);
    expect(calls.some((c) => "Authorization" in c.init.headers)).toBe(false);
    expect(calls[0]?.init.body).toBe('{"name":"A"}');
    expect(calls[2]?.init.body).toBeUndefined();
    await expect(api.edit("bad", {})).rejects.toMatchObject({ status: 422, message: "root does not exist: /x" });
    await expect(api.edit("bad", {})).rejects.toBeInstanceOf(ProjectApiError);
  });
});

describe("request body", () => {
  it("only sends keys the backend ProjectCreate/ProjectPatch accept", () => {
    const allowed = ["name", "root", "source_folders", "default_backend", "critical_scopes", "check_commands", "budgets", "diff_ignore"];
    const body = toRequestBody(emptyForm());
    expect(Object.keys(body).every((k) => allowed.includes(k))).toBe(true);
    expect("ignore_lists" in body).toBe(false);
    expect(body["diff_ignore"]).toEqual([]);
  });
});

describe("project views", () => {
  const noop = (): void => undefined;
  it("home shows sessions, status, verdict, approvals and archive/unarchive", () => {
    const rows = buildHomeRows(
      [
        { project_id: "a", name: "Alpha", default_backend: "KIRO_ACP", archived: false },
        { project_id: "b", name: "Beta", default_backend: "KIRO_ACP", archived: true },
      ],
      [{ agent_session_id: "s1", project_id: "a", status: "WAITING_ON_USER", title: "Fix bug", verdict: "PASS" }],
      { a: 1 },
      true,
    );
    const html = renderToStaticMarkup(
      createElement(ProjectHome, { rows, onCreate: noop, onEdit: noop, onArchive: noop, onUnarchive: noop, onOpenSession: noop }),
    );
    expect(html).toContain("Fix bug");
    expect(html).toContain("WAITING_ON_USER");
    expect(html).toContain("Spec verdict: PASS");
    expect(html).toContain("1 pending approval<");
    expect(html).toContain("0 pending approvals");
    expect(html).toContain('data-action="archive"');
    expect(html).toContain('data-action="unarchive"');
  });

  it("editor shows default scopes read-only and blocks save when invalid", () => {
    const html = renderToStaticMarkup(
      createElement(ProjectEditor, { form: emptyForm(), projectId: null, error: "boom", onChange: noop, onSave: noop, onCancel: noop }),
    );
    for (const s of DEFAULT_CRITICAL_SCOPES) expect(html).toContain(`<code>${s}</code>`);
    expect(html).not.toMatch(/<textarea[^>]*>\.git/);
    expect(html).toContain("boom");
    expect(html).toContain("disabled");
    expect(html).toContain("Check commands");
  });
});
