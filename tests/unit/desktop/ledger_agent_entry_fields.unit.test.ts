import { describe, expect, it } from "vitest";
import { applyLedgerUpdate, parseLedgerEntry } from "../../../src/desktop/src/ledger";

const base = {
  entry_id: "e1",
  bluf_headline: "agent changed a file",
  status: "PINNED_UNRESOLVED",
  created_at: 5,
  resolved_at: null,
};

describe("agent ledger entries", () => {
  it("accepts null message_id/csp_ref with agent_session_id and UNGATED_ACTION", () => {
    const e = parseLedgerEntry({
      ...base,
      message_id: null,
      csp_ref: null,
      proposal_id: null,
      defer_reason: "UNGATED_ACTION",
      agent_session_id: "a-1",
    });
    expect(e).not.toBeNull();
    expect(e?.message_id).toBeNull();
    expect(e?.agent_session_id).toBe("a-1");
    expect(e?.defer_reason).toBe("UNGATED_ACTION");
  });

  it("keeps agent_session_id null for engine entries and updates in place", () => {
    const list = applyLedgerUpdate([], { ...base, message_id: "m1", defer_reason: "USER_PIN" });
    expect(list[0]?.agent_session_id).toBeNull();
    const next = applyLedgerUpdate(list, { ...base, message_id: "m1", status: "RESOLVED", resolved_at: 9 });
    expect(next).toHaveLength(1);
    expect(next[0]?.status).toBe("RESOLVED");
  });
});
