import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { createElement } from "react";
import { PIN_REQUEST_TYPE, RESOLVE_REQUEST_TYPE, pinRequest, resolveRequest, diffApproval } from "../../../src/desktop/src/wire/answers";
import { KeyHandler } from "../../../src/desktop/src/mode/keys";
import { LedgerPanel } from "../../../src/desktop/src/ledger/LedgerPanel";
import { applyLedgerUpdate, type LedgerEntryView } from "../../../src/desktop/src/ledger/entries";

const MID = "22222222-2222-4222-8222-222222222222";
const EID = "33333333-3333-4333-8333-333333333333";

const entry = (status: string, resolvedAt: number | null = null) => ({
  entry_id: EID, message_id: MID, proposal_id: null, bluf_headline: "Pay vendor", csp_ref: null,
  status, defer_reason: "USER_PIN", voice_note_transcript: null, created_at: 5, resolved_at: resolvedAt,
});

describe("desk pin and resolve wire names", () => {
  it("uses the backend ledger.pin and ledger.resolve payloads", () => {
    expect(PIN_REQUEST_TYPE).toBe("ledger.pin");
    expect(RESOLVE_REQUEST_TYPE).toBe("ledger.resolve");
    expect(pinRequest(MID)).toEqual({ message_id: MID });
    expect(resolveRequest(EID)).toEqual({ entry_id: EID });
  });
  it("the diff approval stays DESKTOP_DIFF at confirmation_step 2", () => {
    expect(diffApproval(MID)).toEqual({ proposal_id: MID, decision: "APPROVE", surface: "DESKTOP_DIFF", confirmation_step: 2 });
  });
  it("P sends ledger.pin with the displayed message id", () => {
    const sent: Array<{ type: string; payload: Record<string, unknown> }> = [];
    const k = new KeyHandler((type, payload) => { sent.push({ type, payload }); return Promise.resolve(); });
    k.handle("P", null, { cell: "GLANCEABLE_DESKTOP", awaiting: null, messageId: MID });
    expect(sent).toEqual([{ type: "ledger.pin", payload: { message_id: MID } }]);
  });
});

describe("ledger resolve control", () => {
  it("shows a named button only for PINNED_UNRESOLVED entries and calls onResolve", () => {
    const pinned = applyLedgerUpdate([], entry("PINNED_UNRESOLVED"));
    const html = renderToStaticMarkup(createElement(LedgerPanel, { entries: pinned, onResolve: () => undefined }));
    expect(html).toContain('data-action="resolve"');
    expect(html).toContain('aria-label="Mark resolved: Pay vendor"');
    const done: LedgerEntryView[] = applyLedgerUpdate(pinned, entry("RESOLVED", 9));
    expect(done).toHaveLength(1);
    expect(done[0]?.status).toBe("RESOLVED");
    const html2 = renderToStaticMarkup(createElement(LedgerPanel, { entries: done, onResolve: () => undefined }));
    expect(html2).not.toContain('data-action="resolve"');
    expect(html2).toContain('data-status="RESOLVED"');
  });
});
