import { describe, expect, it, vi } from "vitest";
import {
  AgentFeed,
  INITIAL_AGENT_STATE,
  agentViewInput,
  compileAgentView,
  pendingByProject,
  reduceAgent,
  waitingApprovals,
  sessionCapabilities,
  sessionRows,
} from "../../../src/desktop/src/agent";
import type { AgentAction, AgentState } from "../../../src/desktop/src/agent";
import type { Envelope } from "../../../src/desktop/src/wire";
import { makeProjectApi, parseBudgetRows, parseSources, toRequestBody, emptyForm } from "../../../src/desktop/src/projects";

const SID = "11111111-1111-4111-8111-111111111111";
const PID = "22222222-2222-4222-8222-222222222222";
const PROP = "33333333-3333-4333-8333-333333333333";
let n = 0;
const env = (type: string, payload: Record<string, unknown>): Envelope => ({ v: 1, id: `e${String(++n)}`, type, ts: n, payload });
const ev = (seq: number, kind: string, payload: Record<string, unknown>): Envelope =>
  env("agent.event", { agent_session_id: SID, seq, event: { kind, payload } });
const run = (state: AgentState, ...actions: AgentAction[]): AgentState => actions.reduce(reduceAgent, state);
const e = (x: Envelope): AgentAction => ({ kind: "env", env: x });
const view = (s: AgentState) => agentViewInput(s, SID, { widthPx: 1280, heightPx: 800, density: 1 })!;

const session = (extra: Record<string, unknown> = {}): Envelope =>
  env("agent.session", {
    session: {
      agent_session_id: SID, project_id: PID, status: "IDLE", title: "", mode: null,
      capabilities: { tools: true, permissions: true, resume: false, modes: true, usage: false, available_modes: ["vibe", "spec"] },
      ...extra,
    },
  });

describe("agent reducer", () => {
  it("lists sessions and full projects from project.list and agent.session", () => {
    const s = run(
      INITIAL_AGENT_STATE,
      e(env("project.list", { projects: [{ project_id: PID, name: "demo", root: "/r", default_backend: "KIRO_ACP", archived: false, diff_ignore: ["*.log"] }] })),
      e(session()),
    );
    expect(s.projects.map((p) => p.name)).toEqual(["demo"]);
    expect(s.details[PID]?.diff_ignore).toEqual(["*.log"]);
    expect(sessionRows(s)).toEqual([{ agent_session_id: SID, project_id: PID, status: "IDLE" }]);
  });

  it("hides controls the backend does not advertise (Req 2.8)", () => {
    const s = run(INITIAL_AGENT_STATE, e(session()));
    const caps = sessionCapabilities(s.sessions[SID]!.caps);
    expect(caps).toMatchObject({ modes: true, usage: false, resume: false, compaction: false, runCheck: false });
    expect(caps.available_modes).toEqual(["vibe", "spec"]);
    expect(sessionCapabilities(null)).toMatchObject({ modes: false, usage: false, resume: false, available_modes: [] });
  });

  it("builds turns from events and closes a turn on TURN_END", () => {
    const s = run(
      INITIAL_AGENT_STATE,
      e(session()),
      { kind: "prompt", sessionId: SID, text: "do it" },
      e(ev(1, "STATUS", { status: "RUNNING" })),
      e(ev(2, "MESSAGE_CHUNK", { text: "Hello " })),
      e(ev(3, "MESSAGE_CHUNK", { text: "world" })),
      e(ev(4, "TOOL_CALL", { toolCallId: "tc", title: "Write a.txt", status: "pending" })),
      e(ev(5, "TOOL_CALL_UPDATE", { toolCallId: "tc", status: "completed" })),
      e(ev(6, "USAGE", { credits: 0.5, input_tokens: 10, output_tokens: 5, context_percent: 12 })),
      e(ev(7, "TURN_END", { stop_reason: "END_TURN" })),
      e(ev(8, "MESSAGE_CHUNK", { text: "second" })),
    );
    const input = view(s);
    expect(input.turns.map((t) => [t.turn_id, t.prompt, t.agent_text])).toEqual([["1", "do it", "Hello world"], ["2", "", "second"]]);
    expect(input.turns[0]?.tool_calls).toEqual([{ id: "tc", title: "Write a.txt", status: "completed", output: "" }]);
    expect(input.usage).toEqual({ credits: 0.5, tokens: 15, context_percent: 12 });
    expect(input.session.status).toBe("RUNNING");
    expect(input.raw_events).toHaveLength(8);
  });

  it("queues a prompt sent while a turn runs for the next turn", () => {
    const s = run(
      INITIAL_AGENT_STATE, e(session()),
      { kind: "prompt", sessionId: SID, text: "one" },
      { kind: "prompt", sessionId: SID, text: "two" },
      e(ev(1, "TURN_END", {})),
      e(ev(2, "MESSAGE_CHUNK", { text: "x" })),
    );
    expect(view(s).turns.map((t) => t.prompt)).toEqual(["one", "two"]);
  });

  it("lists every waiting approval with its plain gist from the approval CSP, on any page", () => {
    const req = env("hitl.request", {
      proposal_id: PROP, message_id: null, agent_session_id: SID, risk_tier: "MEDIUM", reversible: 0.5, summary: "The agent asks to write the file a.txt. Digest 0123456789ab.",
      allowed_surfaces: ["VOICE", "TAP", "DESKTOP_DIFF"],
      action: { kind: "FILE_WRITE", target_resource: "a.txt", target_scope: "a.txt", view: { kind: "FILE_WRITE", lines: ["a.txt", "+new"] } },
    });
    const csp = env("csp.ready", {
      message_id: "44444444-4444-4444-8444-444444444444", render_cell: "DEEP_AUDIT_DESKTOP",
      csp: {
        message_id: "44444444-4444-4444-8444-444444444444",
        epistemic_summary: { earcon_cue: "PROMPT_HITL", dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
        spoken_projection: { bluf_headline: "The agent wants to: Create a.txt.", voice_options_prompt: "Say approve or decline.", grammar_triggers: [] },
        hitl_proposal: { proposal_id: PROP },
      },
    });
    const before = run(INITIAL_AGENT_STATE, e(session()), e(req));
    expect(waitingApprovals(before)).toEqual([{ sessionId: SID, projectId: PID, proposalId: PROP, gist: "The agent asks to write the file a.txt. Digest 0123456789ab.", prompt: "" }]);
    const s = run(before, e(csp));
    expect(waitingApprovals(s)).toEqual([{ sessionId: SID, projectId: PID, proposalId: PROP, gist: "The agent wants to: Create a.txt.", prompt: "Say approve or decline." }]);
    expect(view(s).pending_approvals[0]?.summary).toBe("The agent wants to: Create a.txt.");
    expect(waitingApprovals(run(s, { kind: "answered", proposalId: PROP, outcome: "APPROVED" }))).toEqual([]);
  });

  it("turns an agent hitl.request into an approval with the file diff, and removes it when answered or withdrawn", () => {
    const req = env("hitl.request", {
      proposal_id: PROP, message_id: null, agent_session_id: SID, risk_tier: "HIGH_CRITICAL", reversible: 0, summary: "Write a.txt",
      allowed_surfaces: ["DESKTOP_DIFF"],
      action: { kind: "FILE_WRITE", target_resource: "a.txt", target_scope: "a.txt", view: { kind: "FILE_WRITE", lines: ["a.txt", "--- before", "+++ after", "@@ -1 +1 @@", "-old", "+new"] } },
    });
    const s = run(INITIAL_AGENT_STATE, e(session()), e(req));
    expect(view(s).pending_approvals[0]).toMatchObject({ proposal_id: PROP, allowed_surfaces: ["DESKTOP_DIFF"], files: [{ path: "a.txt" }] });
    expect(view(s).pending_approvals[0]?.files[0]?.diff).toContain("+new");
    expect(pendingByProject(s)).toEqual({ [PID]: 1 });
    const answered = run(s, { kind: "answered", proposalId: PROP, outcome: "DECLINED" });
    expect(view(answered).pending_approvals).toEqual([]);
    expect(view(answered).turns[0]?.decisions).toEqual([{ proposal_id: PROP, outcome: "DECLINED" }]);
    expect(view(run(s, e(env("hitl.request.withdrawn", { proposal_id: PROP })))).pending_approvals).toEqual([]);
  });

  it("keeps the approval view lines of a command (not a file write)", () => {
    const s = run(INITIAL_AGENT_STATE, e(session()), e(env("hitl.request", {
      proposal_id: PROP, message_id: null, agent_session_id: SID, risk_tier: "HIGH_CRITICAL", reversible: 0, summary: "run",
      allowed_surfaces: ["TAP"], action: { kind: "COMMAND_EXEC", view: { kind: "COMMAND_EXEC", lines: ["command: ls", "cwd: /"] } },
    })));
    expect(view(s).pending_approvals[0]).toMatchObject({ files: [], action_kind: "COMMAND_EXEC", lines: ["command: ls", "cwd: /"] });
  });

  it("ignores a text-slice hitl.request", () => {
    const s = run(INITIAL_AGENT_STATE, e(session()), e(env("hitl.request", { proposal_id: PROP, message_id: "m", risk_tier: "LOW", summary: "x", allowed_surfaces: ["TAP"] })));
    expect(view(s).pending_approvals).toEqual([]);
  });

  it("fills facts_by_turn from agent.facts and the CSP of the Presenter by message id", () => {
    const csp = {
      message_id: "m1", provenance_ledger: [],
      epistemic_summary: { earcon_cue: null, dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
      spoken_projection: { bluf_headline: "Done", voice_options_prompt: "", grammar_triggers: [] },
    };
    const facts = { rows: [{ label: "Files changed", value: "1" }], files_changed: ["a.txt"], ungated: [], stop_reason: "END_TURN", presenter_status: "RELEASED", presenter_message_id: "m1" };
    const s = run(INITIAL_AGENT_STATE, e(session()), e(ev(1, "MESSAGE_CHUNK", { text: "t" })), e(ev(2, "TURN_END", {})),
      e(env("agent.facts", { agent_session_id: SID, turn_index: 1, facts })), e(env("csp.ready", { render_cell: "DEEP_AUDIT_DESKTOP", csp })));
    const input = view(s);
    expect(input.facts_by_turn["1"]).toEqual({ rows: facts.rows, files_changed: ["a.txt"], ungated: [] });
    expect(input.csp_by_turn["1"]).toMatchObject({ system_error: false, bluf_headline: "Done" });
    const cspBlock = compileAgentView(input).find((b) => b.type === "CspPanel") as { turns: Array<{ state: string }> };
    expect(cspBlock.turns[0]?.state).toBe("VERIFIED");
  });

  it("records desk.open and a notice, and ignores timing notices", () => {
    let s = run(INITIAL_AGENT_STATE, e(env("desk.open", { agent_session_id: SID, turn_index: 2 })), e(env("notice", { code: "BUDGET_EXHAUSTED" })));
    expect(s.deskOpen).toEqual({ agent_session_id: SID, turn_index: 2 });
    expect(s.notice).toBe("BUDGET_EXHAUSTED");
    s = run(s, e(env("notice", { code: "SPEECH_STARTED" })), { kind: "dismiss_desk_open" });
    expect(s.notice).toBe("BUDGET_EXHAUSTED");
    expect(s.deskOpen).toBeNull();
  });
});

describe("AgentFeed", () => {
  const make = () => {
    const sent: Array<[string, Record<string, unknown>]> = [];
    const out: Envelope[] = [];
    const feed = new AgentFeed((t, p) => { sent.push([t, p]); return Promise.resolve(); }, (x) => out.push(x));
    return { feed, sent, out };
  };

  it("delivers ordered events once and asks for the missing ones after a gap", () => {
    const { feed, sent, out } = make();
    feed.onEnvelope(ev(1, "MESSAGE_CHUNK", { text: "a" }));
    feed.onEnvelope(ev(1, "MESSAGE_CHUNK", { text: "a" }));
    feed.onEnvelope(ev(3, "MESSAGE_CHUNK", { text: "c" }));
    expect(out.map((x) => (x.payload["seq"]))).toEqual([1]);
    expect(sent).toEqual([["agent.subscribe", { agent_session_id: SID, from_seq: 2 }]]);
    feed.onEnvelope(ev(2, "MESSAGE_CHUNK", { text: "b" }));
    expect(out).toHaveLength(2);
  });

  it("subscribes once to a session it did not start and not at all to its own start", () => {
    const { feed, sent } = make();
    feed.expectOwnStart();
    feed.onEnvelope(session());
    feed.open(SID);
    expect(sent).toEqual([]);
    const other = "44444444-4444-4444-8444-444444444444";
    feed.open(other);
    feed.open(other);
    expect(sent).toEqual([["agent.subscribe", { agent_session_id: other, from_seq: 1 }]]);
  });

  it("subscribes again from the last applied event after a reconnect, not at the first connection", () => {
    const { feed, sent } = make();
    feed.onConnection(true);
    feed.onEnvelope(ev(1, "MESSAGE_CHUNK", { text: "a" }));
    feed.onConnection(false);
    feed.onConnection(true);
    expect(sent).toEqual([["agent.subscribe", { agent_session_id: SID, from_seq: 2 }]]);
  });

  it("a refused start clears the expectation", () => {
    const { feed, sent } = make();
    feed.expectOwnStart();
    feed.onEnvelope(env("notice", { code: "PROJECT_NOT_FOUND" }));
    feed.onEnvelope(session());
    feed.open(SID);
    expect(sent).toHaveLength(1);
  });
});

describe("project REST", () => {
  it("sends the bearer token and client id, and parses sources and budgets", async () => {
    const calls: Array<{ url: string; headers: Record<string, string> }> = [];
    const fetchFn = vi.fn((url: string, init: { headers: Record<string, string> }) => {
      calls.push({ url, headers: init.headers });
      const body = url.endsWith("/sources")
        ? { sources: [{ source_id: "s", title: "a.md", byte_length: 3 }], skipped: [{ path: "b.bin", reason: "not UTF-8" }] }
        : { budgets: [{ key: "k", label: "Kiro", used: 2, limit: null }] };
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
    });
    const api = makeProjectApi(fetchFn, "cid", "tok");
    expect((await api.getSources("p")).skipped).toEqual([{ path: "b.bin", reason: "not UTF-8" }]);
    expect(await api.getBudgets("p")).toEqual([{ key: "k", label: "Kiro", used: 2, limit: null }]);
    expect(calls.map((c) => c.url)).toEqual(["/api/projects/p/sources", "/api/projects/p/budgets"]);
    expect(calls[0]?.headers).toMatchObject({ Authorization: "Bearer tok", "X-Capme-Client-Id": "cid" });
    expect(parseSources(null)).toEqual({ sources: [], skipped: [] });
    expect(parseBudgetRows({ budgets: [{ nokey: 1 }] })).toEqual([]);
    expect(toRequestBody(emptyForm())["diff_ignore"]).toEqual([]);
  });
});
