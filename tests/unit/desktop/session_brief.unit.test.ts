import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BRIEF_TEMPLATE_ID, BriefPanel, briefUrl, dispatchViewAction } from "../../../src/desktop/src/agent";
import { compileView } from "../../../src/desktop/src/views";
import type { ViewDocument } from "../../../src/desktop/src/views";
import { ViewPlanView } from "../../../src/desktop/src/views/components";

const SID = "22222222-2222-4222-8222-222222222222";

describe("the session brief", () => {
  it("is fetched from its own template", () => {
    expect(BRIEF_TEMPLATE_ID).toBe("session_brief");
    expect(briefUrl("a b")).toBe("/api/agent/sessions/a%20b/views/session_brief");
  });

  it("shows a heading and a loading line before the brief arrives", () => {
    const html = renderToStaticMarkup(
      createElement(BriefPanel, {
        sessionId: SID,
        fetchJson: () => new Promise(() => undefined),
        actions: { runCheck: () => undefined, openTurn: () => undefined },
        tz: "UTC",
        refreshKey: "IDLE:2",
      }),
    );
    expect(html).toContain('data-testid="session-brief"');
    expect(html).toContain("Where we left off");
    expect(html).toContain("Loading.");
  });

  const doc: ViewDocument = {
    spec: {
      schema_version: "1",
      template_id: "session_brief",
      root: {
        kind: "stack",
        key: "root",
        children: [
          { kind: "item_list", key: "last", title: "Where it stands", bind: "session.brief_last" },
          { kind: "item_list", key: "open", title: "What is open", bind: "session.brief_open" },
          { kind: "file_list", key: "files", title: "Changed in the last turn", bind: "session.brief_files" },
        ],
      },
    },
    data: {
      "session.brief_last": { shape: "list", value: { items: [{ text: 'You last asked: "make the tests pass"', ref: { kind: "TURN", id: `${SID}:2` } }] } },
      "session.brief_open": {
        shape: "list",
        value: {
          items: [
            { text: "Waiting for your approval: shell pytest -q", status: "warn", ref: { kind: "LEDGER", id: `${SID}:2:5` } },
            { text: "Check failing: pytest -q", status: "fail", ref: { kind: "CHECK_RUN", id: `${SID}:c3` } },
          ],
        },
      },
      "session.brief_files": { shape: "file_changes", value: { files: [{ path: "src/a.py", change: "MODIFIED", ref: { kind: "WORK_DIFF", id: `${SID}:2:src/a.py` } }] } },
    },
    data_sha256: "x",
    computed_at: "2026-01-01T00:00:00Z",
  };

  it("links each item to its evidence", () => {
    const html = renderToStaticMarkup(
      createElement(ViewPlanView, { plan: compileView(doc, "DEEP_AUDIT_DESKTOP", { tz: "UTC" }), onAction: () => undefined }),
    );
    expect(html).toContain("Where it stands");
    expect(html).toContain("Waiting for your approval: shell pytest -q");
    for (const label of ["Open turn", "Open ledger entry", "Run check", "Open diff"]) expect(html).toContain(label);
  });

  it("opens the audit page for a link and runs nothing it should not", () => {
    const opened: string[] = [];
    const actions = {
      runCheck: () => { opened.push("run"); },
      openTurn: (ref: string) => { opened.push(`turn ${ref}`); },
      open: (a: { kind: string; ref: string }) => { opened.push(`${a.kind} ${a.ref}`); },
    };
    dispatchViewAction({ kind: "OPEN_TURN", ref: `${SID}:2` }, actions);
    dispatchViewAction({ kind: "OPEN_LEDGER", ref: `${SID}:2:5` }, actions);
    dispatchViewAction({ kind: "OPEN_DIFF", ref: `${SID}:2:a.py` }, actions);
    expect(opened).toEqual([`turn ${SID}:2`, `OPEN_LEDGER ${SID}:2:5`, `OPEN_DIFF ${SID}:2:a.py`]);
  });
});
