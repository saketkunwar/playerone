import { describe, expect, it } from "vitest";
import { makeAuditApi, parseCsp, parseIndex, parseTurn } from "../../../src/desktop/src/audit";

describe("audit api parsing", () => {
  it("maps ledger rows to their CSP id from message_id or csp_ref", () => {
    const index = parseIndex({ turns: [{ turn_index: 1, csp_message_id: "m" }], ledger: [{ entry_id: "e", bluf_headline: "h", status: "S", message_id: "m" }, { entry_id: "f", csp_ref: "n" }] });
    expect(index.turns[0]?.csp_message_id).toBe("m");
    expect(index.ledger.map((e) => e.csp_message_id)).toEqual(["m", "n"]);
  });

  it("keeps the decision, permission and diff hash of an action", () => {
    const turn = parseTurn({
      turn_index: 2,
      lines: [{}, {}],
      work_diff: { available: true, entries: [{ path: "a", change: "ADDED", entry_sha256: "h" }] },
      actions: [{ action_kind: "fs_write", summary: "Write a", outcome: "ALLOWED", permission: { surface: "DESK", option_kind: "allow_once", request_id: "r" }, diff_entries: [{ path: "a", change: "ADDED", entry_sha256: "h" }] }],
    });
    expect(turn.line_count).toBe(2);
    expect(turn.actions[0]?.permission?.option_kind).toBe("allow_once");
    expect(turn.actions[0]?.diff_entries[0]?.entry_sha256).toBe("h");
  });

  it("parses spans and claims, tolerating junk", () => {
    const csp = parseCsp({ message_id: "m", claims: [{ statement: "s", cited_span_ids: ["a"] }, 3], spans: [{ span_id: "a", source_id: null, start: 1, end: 2, text: "t" }] });
    expect(csp.claims).toHaveLength(1);
    expect(csp.spans[0]?.source_id).toBeNull();
    expect(parseCsp(null).spans).toEqual([]);
  });

  it("calls the routes with the method and path", async () => {
    const calls: string[] = [];
    const api = makeAuditApi(
      (url, init) => {
        calls.push(`${init.method} ${url}`);
        return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ verified: true }), text: () => Promise.resolve("x"), blob: () => Promise.resolve(new Blob()) });
      },
      {},
    );
    await api.exportSession("s");
    await api.deleteSession("s");
    expect(await api.bytes("ab", 1, 3)).toBe("x");
    expect(calls).toEqual(["POST /api/agent/sessions/s/export", "DELETE /api/agent/sessions/s", "GET /api/sources/ab/bytes?start=1&end=3"]);
  });
});
