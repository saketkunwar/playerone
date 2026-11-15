import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import {
  ApprovalCardView,
  SessionView,
  SummaryDocumentView,
  dispatchViewAction,
  renderMarkdownHtml,
  splitUnifiedDiff,
  summaryUrl,
} from "../../../src/desktop/src/agent";
import type { AgentViewInput, SessionActions, SessionCapabilities } from "../../../src/desktop/src/agent";

const actions = (): SessionActions => ({
  stop: vi.fn(), stopAndClear: vi.fn(), setMode: vi.fn(), runCheck: vi.fn(), compact: vi.fn(), openTurn: vi.fn(),
});
const caps: SessionCapabilities = { usage: true, modes: true, available_modes: ["kiro_default", "kiro_planner"], compaction: true, runCheck: true, resume: true };

function input(over: Partial<AgentViewInput> = {}): AgentViewInput {
  return {
    session: { status: "RUNNING" },
    turns: [{ turn_id: "t1", prompt: "do it", agent_text: "**done** <script>alert(1)</script>", tool_calls: [{ id: "c", title: "edit", status: "ok", output: "![x](http://evil/x.png)" }] }],
    pending_approvals: [
      { proposal_id: "p1", created_at: "2026-01-01", summary: "write a.py", allowed_surfaces: ["DESKTOP_DIFF"], files: [{ path: "a.py", diff: "--- a\n+++ b\n@@\n ctx\n-old\n+new" }] },
    ],
    facts_by_turn: { t1: { rows: [{ label: "Files", value: "1" }], files_changed: ["a.py"], ungated: [] } },
    csp_by_turn: {},
    check_runs: [{ command: "pytest -q", status: "PASS" }],
    usage: { credits: 2, tokens: 100, context_percent: 85 },
    raw_events: [{ a: 1 }],
    render_cell: "DEEP_AUDIT_DESKTOP",
    viewport: { widthPx: 1280, heightPx: 800, density: 1 },
    ...over,
  };
}

const render = (props: Partial<Parameters<typeof SessionView>[0]> = {}): string =>
  renderToStaticMarkup(
    createElement(SessionView, {
      sessionId: "s1", input: input(), caps, actions: actions(), send: () => Promise.resolve(), fetchJson: () => Promise.resolve({}), ...props,
    }),
  );

describe("sanitized markdown (Req 14.7)", () => {
  it("escapes raw HTML and renders no images or links", () => {
    const html = renderMarkdownHtml("**b** <script>x</script> ![i](http://e/x.png) [l](http://e) <http://auto.example>");
    expect(html).toContain("<strong>b</strong>");
    expect(html).not.toContain("<script");
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<a ");
  });
});

describe("diff helpers", () => {
  it("splits a unified diff into before and after panes", () => {
    expect(splitUnifiedDiff("--- a\n+++ b\n@@ -1 +1 @@\n ctx\n-old\n+new")).toEqual({ before: "ctx\nold", after: "ctx\nnew" });
  });
});

describe("session view", () => {
  it("shows side-by-side approval panes with confirm disabled until the delay passes", () => {
    const html = render();
    expect(html).toContain('class="diff-before"');
    expect(html).toContain("old");
    expect(html).toContain("new");
    expect(html).toMatch(/data-action="confirm"[^>]*disabled/);
  });

  it("hides the confirm control when DESKTOP_DIFF is not an allowed surface", () => {
    const html = renderToStaticMarkup(createElement(ApprovalCardView, { block: { type: "ApprovalCard", proposal_id: "p", summary: "s", allowed_surfaces: ["TAP"], files: [] }, send: () => Promise.resolve() }));
    expect(html).not.toContain('data-action="confirm"');
  });

  it("renders agent text through markdown without live script or image", () => {
    const html = render();
    expect(html).not.toContain("<script");
    expect(html).not.toContain("<img");
    expect(html).toContain("<strong>done</strong>");
  });

  it("shows facts, checks with run check, usage with compaction warning and raw panel", () => {
    const html = render();
    expect(html).toContain('data-testid="facts"');
    expect(html).toContain('data-action="run-check"');
    expect(html).toContain('data-warning="true"');
    expect(html).toContain('data-action="compact"');
    expect(html).toContain('data-testid="raw"');
  });

  it("hides controls for capabilities that are false (Req 2.8)", () => {
    const html = render({ caps: { usage: false, modes: false, available_modes: [], compaction: false } });
    expect(html).not.toContain('data-testid="mode-picker"');
    expect(html).not.toContain('data-testid="usage"');
    expect(html).not.toContain('data-action="compact"');
  });

  it("hides Run check unless the wire has a run-check message (Req 2.8)", () => {
    expect(render({ caps: { ...caps, runCheck: false } })).not.toContain('data-action="run-check"');
  });

  it("offers Resume only for an advertised, resumable session and hides Stop for a closed one", () => {
    const interrupted = input({ session: { status: "INTERRUPTED" } });
    const a = { ...actions(), resume: vi.fn() };
    expect(render({ input: interrupted, actions: a })).toContain('data-action="resume"');
    expect(render({ input: interrupted, actions: a, caps: { ...caps, resume: false } })).not.toContain('data-action="resume"');
    const closed = render({ input: input({ session: { status: "CLOSED" } }), onPrompt: vi.fn() });
    expect(closed).not.toContain('data-action="stop"');
    expect(closed).toMatch(/data-action="send-prompt"[^>]*disabled/);
  });

  it("shows a prompt box only when a handler is given", () => {
    expect(render()).not.toContain('data-testid="prompt-box"');
    expect(render({ onPrompt: vi.fn() })).toContain('data-testid="prompt-box"');
  });

  it("shows Decline on every approval card and Approve for a TAP-only card", () => {
    expect(render()).toContain('data-action="decline"');
    const tap = renderToStaticMarkup(createElement(ApprovalCardView, { block: { type: "ApprovalCard", proposal_id: "p", summary: "s", allowed_surfaces: ["TAP"], files: [] }, send: () => Promise.resolve() }));
    expect(tap).toContain('data-action="approve"');
    expect(tap).toContain('data-action="decline"');
  });

  it("shows the action lines of a command approval, not only file diffs (Req 9.12)", () => {
    const html = renderToStaticMarkup(createElement(ApprovalCardView, {
      block: { type: "ApprovalCard", proposal_id: "p", summary: "run", allowed_surfaces: ["DESKTOP_DIFF"], files: [] },
      send: () => Promise.resolve(),
      view: { action_kind: "COMMAND_EXEC", lines: ["command: rm -rf x", "cwd: /tmp"] },
    }));
    expect(html).toContain("COMMAND_EXEC");
    expect(html).toContain("command: rm -rf x");
    expect(html).toContain("cwd: /tmp");
  });

  it("renders a verified Presenter CSP through the engine compiler, not as JSON", () => {
    const csp = {
      csp_version: "1.0.0", message_id: "m1", provenance_ledger: [],
      epistemic_summary: { earcon_cue: null, dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
      spoken_projection: { bluf_headline: "All good here", voice_options_prompt: "", grammar_triggers: [] },
    };
    const html = render({ input: input({ csp_by_turn: { t1: { system_error: false, bluf_headline: "All good here", csp } } }) });
    expect(html).toContain('data-testid="csp-render"');
    expect(html).toContain('data-cell="DEEP_AUDIT_DESKTOP"');
    expect(html).toContain("All good here");
    expect(html).not.toContain("epistemic_summary");
  });

  it("offers compaction only when advertised", () => {
    expect(render({ caps: { ...caps, compaction: false } })).not.toContain('data-action="compact"');
  });

  it("builds the mode picker from the advertised modes only", () => {
    const html = render({ currentMode: "kiro_default" });
    expect(html).toContain("kiro_planner");
    expect(html).not.toContain("kiro_other");
  });

  it("shows stop and stop-and-clear, the desk.open banner and the Summary tab", () => {
    const html = render({ deskOpen: { agent_session_id: "s1", turn_index: 3 } });
    expect(html).toContain('data-action="stop"');
    expect(html).toContain('data-action="stop-clear"');
    expect(html).toContain('data-testid="desk-open-banner"');
    expect(html).toContain('data-tab="summary"');
    expect(render()).not.toContain('data-testid="desk-open-banner"');
  });
});

describe("summary tab", () => {
  it("renders session_summary through the View_Compiler", () => {
    const html = renderToStaticMarkup(
      createElement(SummaryDocumentView, {
        doc: {
          spec: { schema_version: "1", template_id: "session_summary", root: { kind: "text", key: "x", bind: "b", density: "full" } },
          data: { b: { shape: "text", value: { markdown: "hello", author: "CAPME" } } },
          data_sha256: "", computed_at: "",
        },
        actions: actions(), tz: "UTC",
      }),
    );
    expect(html).toContain('data-template="session_summary"');
    expect(html).toContain("hello");
  });

  it("routes RUN_CHECK and OPEN_TURN actions and builds the URL", () => {
    const a = actions();
    expect(dispatchViewAction({ kind: "RUN_CHECK", ref: "c1" }, a)).toBe(true);
    expect(dispatchViewAction({ kind: "OPEN_TURN", ref: "t1" }, a)).toBe(true);
    expect(dispatchViewAction({ kind: "OPEN_DIFF", ref: "d" }, a)).toBe(false);
    expect(a.runCheck).toHaveBeenCalledWith("c1");
    expect(a.openTurn).toHaveBeenCalledWith("t1");
    expect(summaryUrl("a/b")).toBe("/api/agent/sessions/a%2Fb/views/session_summary");
  });
});
