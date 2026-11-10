import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { createElement } from "react";
import { CONFIRM_DELAY_MS, DiffConfirmController } from "../../../src/desktop/src/diff/confirm";
import { DiffModalView } from "../../../src/desktop/src/diff/DiffModal";
import { applyLedgerUpdate } from "../../../src/desktop/src/ledger/entries";
import { LedgerPanel } from "../../../src/desktop/src/ledger/LedgerPanel";
import { decideKey, KeyHandler, type KeyContext } from "../../../src/desktop/src/mode/keys";

const PID = "11111111-1111-4111-8111-111111111111";

function harness() {
  let t = 1000;
  const sent: Array<{ type: string; payload: Record<string, unknown> }> = [];
  const send = (type: string, payload: Record<string, unknown>): Promise<unknown> => {
    sent.push({ type, payload });
    return Promise.resolve();
  };
  return { sent, send, now: () => t, advance: (ms: number) => { t += ms; } };
}

describe("DiffConfirmController", () => {
  it("enables confirm only after 2 s of continuous display", () => {
    const h = harness();
    const c = new DiffConfirmController({ proposalId: PID, send: h.send, now: h.now });
    c.setPanesDisplayed(true);
    h.advance(CONFIRM_DELAY_MS - 1);
    expect(c.confirmEnabled).toBe(false);
    expect(c.confirm()).toBe(false);
    expect(h.sent).toHaveLength(0);
    h.advance(1);
    expect(c.confirmEnabled).toBe(true);
  });

  it("restarts the delay when panes stop being displayed or the modal is reopened", () => {
    const h = harness();
    const c = new DiffConfirmController({ proposalId: PID, send: h.send, now: h.now });
    c.setPanesDisplayed(true);
    h.advance(1500);
    c.setPanesDisplayed(false);
    expect(c.confirmEnabled).toBe(false);
    c.setPanesDisplayed(true);
    h.advance(1500);
    expect(c.confirmEnabled).toBe(false);
    h.advance(500);
    expect(c.confirmEnabled).toBe(true);
    c.open();
    c.setPanesDisplayed(true);
    expect(c.confirmEnabled).toBe(false);
  });

  it("sends one DESKTOP_DIFF approval with confirmation_step 2, then nothing", () => {
    const h = harness();
    const c = new DiffConfirmController({ proposalId: PID, send: h.send, now: h.now });
    c.setPanesDisplayed(true);
    h.advance(2000);
    expect(c.confirm()).toBe(true);
    expect(c.confirm()).toBe(false);
    expect(h.sent).toEqual([
      { type: "hitl.answer", payload: { proposal_id: PID, decision: "APPROVE", surface: "DESKTOP_DIFF", confirmation_step: 2 } },
    ]);
  });

  it("never enables without a proposal id", () => {
    const h = harness();
    const c = new DiffConfirmController({ proposalId: null, send: h.send, now: h.now });
    c.setPanesDisplayed(true);
    h.advance(5000);
    expect(c.confirm()).toBe(false);
  });
});

describe("DiffModalView", () => {
  const proposal = { target_resource: "r", target_scope: "s", state_before: { a: 1 }, state_after: { a: 2 }, human_rationale: "why" };
  it("renders both panes and a disabled confirm", () => {
    const html = renderToStaticMarkup(createElement(DiffModalView, { proposal, confirmEnabled: false, confirmed: false, onConfirm: () => undefined }));
    expect(html).toContain("diff-before");
    expect(html).toContain("diff-after");
    expect(html).toMatch(/ disabled=/);
  });
  it("renders an enabled confirm", () => {
    const html = renderToStaticMarkup(createElement(DiffModalView, { proposal, confirmEnabled: true, confirmed: false, onConfirm: () => undefined }));
    expect(html).not.toMatch(/ disabled=/);
  });
});

describe("ledger", () => {
  const e = (id: string, status = "PINNED_UNRESOLVED", created = 1) => ({ entry_id: id, status, created_at: created, bluf_headline: id, defer_reason: "USER_PIN" });
  it("keeps hydration order and updates in place", () => {
    let l = applyLedgerUpdate([], e("b", "PINNED_UNRESOLVED", 5));
    l = applyLedgerUpdate(l, e("a", "PINNED_UNRESOLVED", 1));
    l = applyLedgerUpdate(l, e("b", "RESOLVED", 5));
    expect(l.map((x) => [x.entry_id, x.status])).toEqual([["b", "RESOLVED"], ["a", "PINNED_UNRESOLVED"]]);
  });
  it("ignores malformed entries and renders in order", () => {
    let l = applyLedgerUpdate([], { nope: 1 });
    expect(l).toEqual([]);
    l = applyLedgerUpdate(applyLedgerUpdate(l, e("x")), e("y"));
    const html = renderToStaticMarkup(createElement(LedgerPanel, { entries: l }));
    expect(html.indexOf('data-entry-id="x"')).toBeLessThan(html.indexOf('data-entry-id="y"'));
  });
});

describe("Spacebar and P rules", () => {
  const ctx = (over: Partial<KeyContext> = {}): KeyContext => ({
    cell: "GLANCEABLE_DESKTOP",
    awaiting: { proposalId: PID, riskTier: "LOW" },
    messageId: "m1",
    ...over,
  });
  it("approves LOW and MEDIUM with TAP", () => {
    for (const tier of ["LOW", "MEDIUM"]) {
      expect(decideKey(" ", { tagName: "BODY" }, ctx({ awaiting: { proposalId: PID, riskTier: tier } }))).toEqual({ kind: "APPROVE_TAP", proposalId: PID });
    }
  });
  it("does nothing for HIGH_CRITICAL, no proposal, text entry or another cell", () => {
    expect(decideKey(" ", null, ctx({ awaiting: { proposalId: PID, riskTier: "HIGH_CRITICAL" } })).kind).toBe("NONE");
    expect(decideKey(" ", null, ctx({ awaiting: null })).kind).toBe("NONE");
    expect(decideKey(" ", { tagName: "INPUT", type: "text" }, ctx()).kind).toBe("NONE");
    expect(decideKey(" ", { tagName: "TEXTAREA" }, ctx()).kind).toBe("NONE");
    expect(decideKey(" ", { isContentEditable: true }, ctx()).kind).toBe("NONE");
    expect(decideKey(" ", null, ctx({ cell: "DEEP_AUDIT_DESKTOP" })).kind).toBe("NONE");
    expect(decideKey("p", { tagName: "INPUT" }, ctx()).kind).toBe("NONE");
  });
  it("P requests a pin", () => {
    expect(decideKey("P", null, ctx())).toEqual({ kind: "PIN", messageId: "m1" });
  });
  it("KeyHandler sends one TAP answer per proposal", () => {
    const h = harness();
    const k = new KeyHandler(h.send);
    expect(k.handle(" ", null, ctx())).toBe(true);
    expect(k.handle(" ", null, ctx())).toBe(true);
    expect(h.sent).toEqual([
      { type: "hitl.answer", payload: { proposal_id: PID, decision: "APPROVE", surface: "TAP", confirmation_step: 1 } },
    ]);
    const h2 = harness();
    expect(new KeyHandler(h2.send).handle(" ", null, ctx({ awaiting: null }))).toBe(false);
    expect(h2.sent).toHaveLength(0);
  });
});
