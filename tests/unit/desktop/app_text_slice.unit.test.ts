import { describe, expect, it } from "vitest";
import { INITIAL_STATE, cellParts, diffProposal, reduce, readToken, wireUrl } from "../../../src/desktop/src/app";
import type { Envelope } from "../../../src/desktop/src/wire";

const env = (type: string, payload: Record<string, unknown>): Envelope => ({
  v: 1,
  id: "6f4a2e38-5f03-4e7f-8f1c-92a8c04b5510",
  type,
  ts: 1,
  payload,
});

const csp = {
  message_id: "11111111-1111-4111-8111-111111111111",
  epistemic_summary: { earcon_cue: "CHIME_VERIFIED", dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
  spoken_projection: { bluf_headline: "Hello there", voice_options_prompt: "", grammar_triggers: [] },
  provenance_ledger: [],
  hitl_proposal: {
    target_resource: "r",
    target_scope: "s",
    state_before: 1,
    state_after: 2,
    human_rationale: "why",
  },
};

describe("text slice state", () => {
  it("maps cells to mode and device", () => {
    expect(cellParts("DEEP_AUDIT_DESKTOP")).toEqual({ mode: "MODE_3_DEEP_AUDIT", device: "DESKTOP_LANDSCAPE" });
    expect(cellParts("nope")).toBeNull();
  });

  it("csp.ready produces a plan for the backend's render_cell", () => {
    const s = reduce(INITIAL_STATE, env("csp.ready", { message_id: csp.message_id, csp, render_cell: "GLANCEABLE_DESKTOP" }));
    expect(s.plan?.cell).toBe("GLANCEABLE_DESKTOP");
    expect(s.plan?.messageId).toBe(csp.message_id);
  });

  it("ignores malformed csp.ready", () => {
    expect(reduce(INITIAL_STATE, env("csp.ready", { csp: {}, render_cell: "GLANCEABLE_DESKTOP" }))).toBe(INITIAL_STATE);
    expect(reduce(INITIAL_STATE, env("csp.ready", { csp, render_cell: "X" }))).toBe(INITIAL_STATE);
  });

  it("hitl.request sets awaiting and the diff proposal id", () => {
    const ready = reduce(INITIAL_STATE, env("csp.ready", { message_id: csp.message_id, csp, render_cell: "DEEP_AUDIT_DESKTOP" }));
    const s = reduce(ready, env("hitl.request", {
      proposal_id: "22222222-2222-4222-8222-222222222222",
      message_id: csp.message_id,
      risk_tier: "HIGH_CRITICAL",
      allowed_surfaces: ["DESKTOP_DIFF"],
    }));
    expect(s.awaiting?.riskTier).toBe("HIGH_CRITICAL");
    expect(diffProposal(s)?.proposal_id).toBe("22222222-2222-4222-8222-222222222222");
  });

  it("ledger.update and notice are folded in", () => {
    const s = reduce(INITIAL_STATE, env("ledger.update", { entry: { entry_id: "e", status: "PINNED_UNRESOLVED" } }));
    expect(s.ledger).toHaveLength(1);
    expect(reduce(s, env("notice", { code: "LLM_UNAVAILABLE", text: "" })).notice).toBe("LLM_UNAVAILABLE");
  });
});

describe("connect helpers", () => {
  it("builds the wss url", () => {
    expect(wireUrl({ host: "h:8443" }, "id")).toBe("wss://h:8443/ws?client_id=id&client_type=desktop");
  });

  it("reads the token from the hash and stores it", () => {
    const mem = new Map<string, string>();
    const storage = { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) };
    expect(readToken({ hash: "#token=abc" }, storage)).toBe("abc");
    expect(readToken({ hash: "" }, storage)).toBe("abc");
    expect(readToken({ hash: "" }, { getItem: () => null, setItem: () => undefined })).toBeNull();
  });
});
