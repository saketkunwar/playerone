import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { CheckAudit, TurnAudit, auditPlace, describeTarget, makeAuditApi, parseCheckRun, parseTurn } from "../../../src/desktop/src/audit";
import { dispatchViewAction, sessionActionsFor } from "../../../src/desktop/src/agent";
import { actionFor, compileView, formatRef, parseRef, targetOfAction } from "../../../src/desktop/src/views";
import { ViewPlanView } from "../../../src/desktop/src/views/components";
import type { RefTarget, ViewDocument } from "../../../src/desktop/src/views";

const SID = "22222222-2222-4222-8222-222222222222";

describe("ref grammar", () => {
  const targets: RefTarget[] = [
    { kind: "session", sessionId: SID },
    { kind: "turn", sessionId: SID, turn: 7 },
    { kind: "diff", sessionId: SID, turn: 2, path: "src/a.py" },
    { kind: "diff", sessionId: SID, turn: 2, path: "dir:with:colons/file:1.txt" },
    { kind: "check", sessionId: SID, checkRunId: "c1" },
    { kind: "ledger", sessionId: SID, turn: 3, id: "u1" },
    { kind: "ledger", sessionId: SID, turn: 3, id: "1" },
    { kind: "claim", messageId: "44444444-4444-4444-8444-444444444444", index: 3 },
  ];

  it("round-trips every kind of target", () => {
    for (const target of targets) {
      const { kind, id } = formatRef(target);
      expect(parseRef(kind, id)).toEqual(target);
    }
  });

  it("keeps colons of a path and never changes the session", () => {
    const parsed = parseRef("WORK_DIFF", `${SID}:4:a:b:c`);
    expect(parsed).toEqual({ kind: "diff", sessionId: SID, turn: 4, path: "a:b:c" });
  });

  it("reads the refs that older stored reports hold", () => {
    expect(parseRef("TURN", `${SID}:3`)).toEqual({ kind: "turn", sessionId: SID, turn: 3 });
    expect(parseRef("WORK_DIFF", `${SID}:3:x.txt`)).toMatchObject({ kind: "diff", path: "x.txt" });
    // a bare ledger id and a `<session>:<id>` ledger id name no turn: the session's audit page opens
    expect(parseRef("LEDGER", "9f1c")).toEqual({ kind: "session", sessionId: "9f1c" });
    expect(parseRef("LEDGER", `${SID}:u1`)).toEqual({ kind: "session", sessionId: SID });
  });

  it("refuses refs it cannot read", () => {
    expect(parseRef("TURN", "no-colon")).toBeNull();
    expect(parseRef("TURN", `${SID}:abc`)).toBeNull();
    expect(parseRef("TURN", `${SID}:-1`)).toBeNull();
    expect(parseRef("WORK_DIFF", `${SID}:2:`)).toBeNull();
    expect(parseRef("CHECK_RUN", `${SID}:`)).toBeNull();
    expect(parseRef("CSP", "no-index")).toBeNull();
    expect(parseRef("CSP", "#2")).toBeNull();
    expect(parseRef("LEDGER", "")).toBeNull();
    expect(parseRef("SPAN", "anything")).toBeNull();
  });

  it("maps every action to a target kind", () => {
    expect(targetOfAction({ kind: "OPEN_TURN", ref: `${SID}:1` })?.kind).toBe("turn");
    expect(targetOfAction({ kind: "OPEN_DIFF", ref: `${SID}:1:a` })?.kind).toBe("diff");
    expect(targetOfAction({ kind: "RUN_CHECK", ref: `${SID}:c` })?.kind).toBe("check");
    expect(targetOfAction({ kind: "OPEN_LEDGER", ref: `${SID}:1:r` })?.kind).toBe("ledger");
    expect(targetOfAction({ kind: "OPEN_CLAIM", ref: "m#0" })?.kind).toBe("claim");
    expect(targetOfAction({ kind: "OPEN_SPAN", ref: "x" })).toBeNull();
  });

  it("gives ledger and CSP refs an action, and never an approve, decline or pin", () => {
    expect(actionFor({ kind: "LEDGER", id: `${SID}:1:r` })).toEqual({ kind: "OPEN_LEDGER", ref: `${SID}:1:r` });
    expect(actionFor({ kind: "CSP", id: "m#1" })).toEqual({ kind: "OPEN_CLAIM", ref: "m#1" });
  });
});

describe("audit places", () => {
  it("opens the session for a session link and the item for an exact one", () => {
    expect(auditPlace({ kind: "session", sessionId: SID })).toEqual({ sessionId: SID });
    expect(auditPlace({ kind: "turn", sessionId: SID, turn: 2 })).toEqual({ sessionId: SID, target: { kind: "turn", turn: 2 } });
    expect(auditPlace({ kind: "claim", messageId: "m", index: 0 })).toBeNull();
    expect(describeTarget({ kind: "diff", turn: 2, path: "a.py" })).toBe("file a.py in turn 2");
  });
});

describe("links in drawings", () => {
  const doc: ViewDocument = {
    spec: {
      schema_version: "1",
      template_id: "t",
      root: {
        kind: "stack",
        key: "root",
        children: [
          { kind: "bar_chart", key: "bars", bind: "a" },
          { kind: "line_chart", key: "line", bind: "b" },
          { kind: "graph", key: "graph", bind: "c" },
          { kind: "item_list", key: "list", bind: "d" },
        ],
      },
    },
    data: {
      a: { shape: "series", value: { x_kind: "time", points: [{ x: "2026-01-01", y: 2, ref: { kind: "TURN", id: `${SID}:1` } }] } },
      b: { shape: "series", value: { x_kind: "time", points: [{ x: "2026-01-01", y: 1, ref: { kind: "CHECK_RUN", id: `${SID}:c1` } }] } },
      c: { shape: "graph", value: { nodes: [{ id: "n", label: "pytest failed", ref: { kind: "CHECK_RUN", id: `${SID}:c1` } }], edges: [] } },
      d: { shape: "list", value: { items: [{ text: "Action without approval", ref: { kind: "LEDGER", id: `${SID}:2:u1` } }] } },
    },
    data_sha256: "x",
    computed_at: "2026-01-02T00:00:00Z",
  };

  it("renders a link button for chart points, graph nodes and ledger entries", () => {
    const html = renderToStaticMarkup(
      createElement(ViewPlanView, { plan: compileView(doc, "DEEP_AUDIT_DESKTOP", { tz: "UTC" }), onAction: () => undefined }),
    );
    expect(html).toContain('data-testid="chart-links"');
    expect(html).toContain('data-testid="graph-links"');
    expect(html).toContain("Open turn");
    expect(html).toContain("Run check");
    expect(html).toContain("Open ledger entry");
  });

  it("renders no link list without a handler", () => {
    const html = renderToStaticMarkup(
      createElement(ViewPlanView, { plan: compileView(doc, "DEEP_AUDIT_DESKTOP", { tz: "UTC" }) }),
    );
    expect(html).not.toContain("Open turn");
  });
});

describe("session actions", () => {
  it("routes the other links of the Summary tab to the audit page", () => {
    const open = vi.fn();
    const actions = { runCheck: vi.fn(), openTurn: vi.fn(), open };
    expect(dispatchViewAction({ kind: "OPEN_DIFF", ref: `${SID}:1:a` }, actions)).toBe(true);
    expect(dispatchViewAction({ kind: "OPEN_LEDGER", ref: `${SID}:1:r` }, actions)).toBe(true);
    expect(open).toHaveBeenCalledTimes(2);
    expect(dispatchViewAction({ kind: "OPEN_DIFF", ref: "x" }, { runCheck: vi.fn(), openTurn: vi.fn() })).toBe(false);
  });

  it("opens a turn through the page's opener instead of ignoring it", () => {
    const open = vi.fn();
    const actions = sessionActionsFor({ sessionId: SID, send: () => Promise.resolve(undefined) as never, notify: () => undefined, open });
    actions.openTurn(`${SID}:3`);
    expect(open).toHaveBeenCalledWith({ kind: "OPEN_TURN", ref: `${SID}:3` });
  });
});

describe("audit evidence", () => {
  it("parses the requests and ungated actions of a turn and marks the one a link named", () => {
    const turn = parseTurn({
      turn_index: 2,
      record_sha256: "h",
      lines: [],
      work_diff: { available: true, entries: [{ path: "src/a.py", change: "MODIFIED", entry_sha256: "e" }] },
      permission_requests: [{ request_key: `${SID}:2:1`, state: "ALLOWED", option_sent: "allow_once", received_at: 1, answered_at: 2 }],
      ungated: [{ ungated_id: "u1", source: "tool_call", detail: { title: "rm x" }, ledger_entry_id: "l1" }],
    });
    expect(turn.permission_requests[0]).toMatchObject({ state: "ALLOWED", option_sent: "allow_once" });
    expect(turn.ungated[0]?.detail).toBe('{"title":"rm x"}');
    const html = renderToStaticMarkup(createElement(TurnAudit, { turn, focus: { path: "src/a.py" } }));
    expect(html).toContain('data-testid="diff-entry" data-target="true"');
    const ungated = renderToStaticMarkup(createElement(TurnAudit, { turn, focus: { id: "u1" } }));
    expect(ungated).toContain('data-testid="audit-ungated" data-target="true"');
    const request = renderToStaticMarkup(createElement(TurnAudit, { turn, focus: { id: "1" } }));
    expect(request).toContain('data-testid="audit-request" data-target="true"');
  });

  it("copes with a turn that has no stored requests", () => {
    const html = renderToStaticMarkup(createElement(TurnAudit, { turn: parseTurn({ turn_index: 1 }) }));
    expect(html).toContain("No permission requests were stored for this turn.");
  });

  it("shows a check run and says when its output was not kept", () => {
    const run = parseCheckRun({ check_run_id: "c1", name: "pytest -q", argv: ["pytest", "-q"], result: "EXITED", exit_code: 1, output: "E assert 1 == 2" });
    expect(renderToStaticMarkup(createElement(CheckAudit, { check: run }))).toContain("E assert 1 == 2");
    const none = parseCheckRun({ check_run_id: "c2", name: "x", result: "TIMEOUT" });
    const html = renderToStaticMarkup(createElement(CheckAudit, { check: none }));
    expect(html).toContain("The output was not kept.");
    expect(html).toContain("exit code unreported");
  });

  it("fetches one check run from its route", async () => {
    const calls: string[] = [];
    const api = makeAuditApi(
      (url, init) => {
        calls.push(`${init.method} ${url}`);
        return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ check_run_id: "c1", name: "n" }), text: () => Promise.resolve(""), blob: () => Promise.resolve(new Blob()) });
      },
      {},
    );
    expect((await api.checkRun(SID, "c1")).check_run_id).toBe("c1");
    expect(calls).toEqual([`GET /api/agent/sessions/${SID}/checks/c1`]);
  });
});
