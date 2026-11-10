import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { INITIAL_STATE, reduce, setConnected, stopSpeaking } from "../../../src/desktop/src/app";
import type { AppState } from "../../../src/desktop/src/app";
import { RenderCellView } from "../../../src/desktop/src/cells";
import { compile } from "../../../src/desktop/src/compiler";
import type { CspView } from "../../../src/desktop/src/compiler";
import type { Envelope } from "../../../src/desktop/src/wire";

// Primary-node pulsing while the headline is spoken (task 21.2; Req 4.1, 10.5).

const MID = "11111111-1111-4111-8111-111111111111";
const env = (type: string, payload: Record<string, unknown>): Envelope => ({
  v: 1,
  id: "6f4a2e38-5f03-4e7f-8f1c-92a8c04b5510",
  type,
  ts: 1,
  payload,
});
const notice = (code: string, text = MID): Envelope => env("notice", { code, text });

function csp(nodes: Array<Record<string, unknown>>): CspView {
  return {
    message_id: MID,
    epistemic_summary: { earcon_cue: "CHIME_VERIFIED", dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
    spoken_projection: { bluf_headline: "Pump failed", voice_options_prompt: "", grammar_triggers: [] },
    provenance_ledger: [],
    visual_topology: { nodes, edges: [] },
  } as unknown as CspView;
}

const node = (id: string, status: string, weight: number, extra: Record<string, unknown> = {}): Record<string, unknown> => ({
  id,
  status,
  criticality_weight: weight,
  epistemic_type: "DIRECT_EXTRACTION",
  label: `Node ${id}`,
  ...extra,
});

function planOf(nodes: Array<Record<string, unknown>>, cell = "GLANCEABLE_DESKTOP") {
  return compile(csp(nodes), cell === "GLANCEABLE_DESKTOP" ? "MODE_2_GLANCEABLE" : "MODE_3_DEEP_AUDIT", "DESKTOP_LANDSCAPE");
}

function pulseId(nodes: Array<Record<string, unknown>>): string | null | undefined {
  const flow = planOf(nodes).components.find((c) => c.kind === "PRUNED_FLOW");
  return flow?.kind === "PRUNED_FLOW" ? flow.pulseNodeId : undefined;
}

describe("pulseNodeId", () => {
  it("is the first kept node: CONFLICT first, then criticality, then id", () => {
    expect(pulseId([node("b", "CRITICAL", 0.9), node("a", "CRITICAL", 0.9), node("c", "CONFLICT", 0.2)])).toBe("c");
    expect(pulseId([node("b", "CRITICAL", 0.9), node("a", "CRITICAL", 0.9), node("c", "WARNING", 0.5)])).toBe("a");
    expect(pulseId([node("n", "NOMINAL", 0.2, { epistemic_type: "CONFLICT_DETECTED" }), node("a", "CRITICAL", 0.9)])).toBe("n");
  });

  it("falls back to the heaviest node when none meets the retention rule (Req 7.5)", () => {
    expect(pulseId([node("b", "NOMINAL", 0.3), node("a", "NOMINAL", 0.5)])).toBe("a");
  });

  it("is null for an empty graph and absent without a topology", () => {
    expect(pulseId([])).toBeNull();
    const c = csp([]);
    delete (c as unknown as Record<string, unknown>)["visual_topology"];
    expect(compile(c, "MODE_2_GLANCEABLE", "DESKTOP_LANDSCAPE").components.some((x) => x.kind === "PRUNED_FLOW")).toBe(false);
  });
});

describe("speaking state", () => {
  it("SPEECH_STARTED starts it and SPEECH_ENDED stops it, without showing an alert", () => {
    const started = reduce(INITIAL_STATE, notice("SPEECH_STARTED"));
    expect(started.speakingMessageId).toBe(MID);
    expect(started.notice).toBeNull();
    const ended = reduce(started, notice("SPEECH_ENDED"));
    expect(ended.speakingMessageId).toBeNull();
    expect(ended.notice).toBeNull();
  });

  it("keeps an earlier alert when a timing notice arrives", () => {
    const alerted = reduce(INITIAL_STATE, notice("LLM_UNAVAILABLE", ""));
    expect(reduce(alerted, notice("SPEECH_STARTED")).notice).toBe("LLM_UNAVAILABLE");
  });

  it("ignores SPEECH_ENDED for another message and a SPEECH_STARTED without an id", () => {
    const started = reduce(INITIAL_STATE, notice("SPEECH_STARTED"));
    expect(reduce(started, notice("SPEECH_ENDED", "other")).speakingMessageId).toBe(MID);
    expect(reduce(INITIAL_STATE, notice("SPEECH_STARTED", "")).speakingMessageId).toBeNull();
  });

  it("a barge-in (USER_TURN_STARTED), a new CSP, a disconnect and a local stop all end it", () => {
    const started = reduce(INITIAL_STATE, notice("SPEECH_STARTED"));
    expect(reduce(started, notice("USER_TURN_STARTED", "3")).speakingMessageId).toBeNull();
    expect(setConnected(started, false).speakingMessageId).toBeNull();
    expect(setConnected(started, true).speakingMessageId).toBe(MID);
    expect(stopSpeaking(started).speakingMessageId).toBeNull();
    expect(stopSpeaking(INITIAL_STATE)).toBe(INITIAL_STATE);
    const ready = reduce(started, env("csp.ready", { render_cell: "GLANCEABLE_DESKTOP", csp: csp([node("a", "CRITICAL", 0.9)]) }));
    expect(ready.speakingMessageId).toBeNull();
    expect(ready.plan).not.toBeNull();
  });

  it("USER_TURN_STARTED while silent changes nothing", () => {
    expect(reduce(INITIAL_STATE, notice("USER_TURN_STARTED", "1"))).toBe(INITIAL_STATE);
  });

  it("folds 2000 timing notices well inside 100 ms (reducer cost only, not the network path)", () => {
    let s: AppState = INITIAL_STATE;
    const started = performance.now();
    for (let i = 0; i < 1000; i++) {
      s = reduce(s, notice("SPEECH_STARTED"));
      s = reduce(s, notice("SPEECH_ENDED"));
    }
    expect(performance.now() - started).toBeLessThan(100);
    expect(s.speakingMessageId).toBeNull();
  });
});

describe("rendering", () => {
  const nodes = [node("a", "CRITICAL", 0.9), node("b", "WARNING", 0.5)];
  const html = (speaking: boolean, cell = "GLANCEABLE_DESKTOP"): string =>
    renderToStaticMarkup(createElement(RenderCellView, { plan: planOf(nodes, cell), speaking }));

  it("pulses exactly the primary node while speaking", () => {
    const markup = html(true);
    expect(markup.match(/data-pulse="true"/g)).toHaveLength(1);
    expect(markup).toMatch(/data-node-id="a"[^>]*data-pulse="true"/);
    expect(markup).toMatch(/data-node-id="b"[^>]*data-pulse="false"/);
    expect(markup).toContain("capme-pulse");
  });

  it("pulses nothing when not speaking", () => {
    expect(html(false)).not.toContain('data-pulse="true"');
    expect(html(false)).not.toContain("capme-pulse");
  });

  it("does not pulse in the Deep Audit cell", () => {
    expect(html(true, "DEEP_AUDIT_DESKTOP")).not.toContain('data-pulse="true"');
  });
});
