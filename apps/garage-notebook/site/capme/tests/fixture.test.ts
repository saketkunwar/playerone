import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { parseCsp, parseIndex, parseTurn } from "../src/audit/api";
import { byteSlice, fixtureFetch, isFixture, makeReplayApi, NOT_AVAILABLE } from "../src/fixture";
import type { Fixture } from "../src/fixture";

const here = (p: string): string => fileURLToPath(new URL(p, import.meta.url));
const raw: unknown = JSON.parse(readFileSync(here("../public/data/fixture.json"), "utf8"));
if (!isFixture(raw)) throw new Error("the fixture is not in the expected format");
const fixture: Fixture = raw;
const api = makeReplayApi(fixture);
const sha = (path: string): string => createHash("sha256").update(readFileSync(here(path))).digest("hex");

describe("the recorded session as the audit page reads it", () => {
  it("has a turn and a ledger entry for each of the 24 runs, and one more for the approved profile change", async () => {
    const index = await api.index(fixture.session_id);
    expect(index.turns.map((t) => t.turn_index)).toEqual(Array.from({ length: 25 }, (_, i) => i + 1));
    expect(index.ledger).toHaveLength(25);
    expect(index.ledger[18]).toMatchObject({ entry_id: "run:19", status: "CONFLICT" });
    expect(index.ledger[24]).toMatchObject({ status: "APPROVED", csp_message_id: null });
    expect(index.turns.every((t) => /^[0-9a-f]{64}$/.test(t.record_sha256))).toBe(true);
  });

  it("opens each stored CSP from its ledger entry, with claims that cite spans that exist", async () => {
    const index = await api.index(fixture.session_id);
    for (const entry of index.ledger.slice(0, 24)) {
      const csp = await api.csp(entry.csp_message_id ?? "");
      const ids = new Set(csp.spans.map((s) => s.span_id));
      expect(csp.spans.length).toBeGreaterThan(0);
      for (const claim of csp.claims) {
        expect(claim.cited_span_ids.length).toBeGreaterThan(0);
        for (const id of claim.cited_span_ids) expect(ids.has(id)).toBe(true);
        expect(claim.derivation).not.toBeNull();
      }
    }
  });

  it("gives, for every span, the exact bytes it rests on: the words the span quotes", async () => {
    let checked = 0;
    for (const message of Object.keys(fixture.csps)) {
      const csp = await api.csp(message);
      for (const span of csp.spans) {
        expect(span.source_id).not.toBeNull();
        expect(await api.bytes(span.source_id ?? "", span.start, span.end)).toBe(span.text);
        checked += 1;
      }
    }
    const total = Object.values(fixture.csps).reduce((n: number, c) => n + ((c as { spans: unknown[] }).spans.length), 0);
    expect(checked).toBe(total);
    expect(checked).toBeGreaterThan(50);
  });

  it("shows the real conflict of run 19 as a claim that cites two spans", async () => {
    const index = await api.index(fixture.session_id);
    const csp = await api.csp(index.ledger[18]?.csp_message_id ?? "");
    const claim = csp.claims.find((c) => c.statement.includes("says it was sissoo before the change"));
    expect(claim?.cited_span_ids.length).toBeGreaterThanOrEqual(2);
    expect(claim?.derivation).toBe("CONFLICT_DETECTED");
  });

  it("lists what the model proposed as actions stored without asking, each with its quote and span", async () => {
    const turn = await api.turn(fixture.session_id, 3);
    expect(turn.ungated).toHaveLength(1);
    expect(turn.ungated[0]).toMatchObject({ ledger_entry_id: "run:3" });
    expect(turn.ungated[0]?.detail).toContain('weight_g = 640.0 from "640 grams"');
    const plain = await api.turn(fixture.session_id, 4);
    expect(plain.ungated).toEqual([]);
  });

  it("shows the profile change as an approved action with its request, its decision and its diff hashes", async () => {
    const turn = await api.turn(fixture.session_id, 25);
    expect(turn.actions).toHaveLength(1);
    const action = turn.actions[0];
    expect(action).toMatchObject({ action_kind: "profile_draft", outcome: "approved", permission: { surface: "audit_ui", option_kind: "approve_once" } });
    expect(action?.summary).toContain("grain_type");
    expect(turn.permission_requests).toHaveLength(1);
    expect(turn.permission_requests[0]).toMatchObject({ state: "approved", option_sent: "approve" });
    const [received, answered] = [turn.permission_requests[0]?.received_at, turn.permission_requests[0]?.answered_at];
    expect(typeof received).toBe("number");
    expect(answered ?? 0).toBeGreaterThanOrEqual(received ?? Infinity);
    expect(turn.diff_available).toBe(true);
    expect(turn.diff_entries.map((e) => e.change)).toEqual(["added", "created"]);
    expect(turn.diff_entries.every((e) => /^[0-9a-f]{64}$/.test(e.entry_sha256))).toBe(true);
  });

  it("has a passed engine-validator check run for every run, and one for the profile built from the draft", async () => {
    for (let n = 1; n <= 24; n += 1) {
      const check = await api.checkRun(fixture.session_id, `validate-run-${String(n)}`);
      expect(check).toMatchObject({ result: "passed", exit_code: 0 });
      expect(check.output).toContain("validator accepted");
    }
    const draft = await api.checkRun(fixture.session_id, "draft-profile-valid");
    expect(draft.result).toBe("passed");
  });

  it("opens every suggested link: its turn, check run or diff entry exists", async () => {
    expect(fixture.jump.length).toBeGreaterThanOrEqual(5);
    for (const { target } of fixture.jump) {
      if (target.kind === "check") {
        expect((await api.checkRun(fixture.session_id, target.checkRunId)).check_run_id).toBe(target.checkRunId);
      } else {
        const turn = await api.turn(fixture.session_id, target.turn);
        if (target.kind === "diff") expect(turn.diff_entries.map((e) => e.path)).toContain(target.path);
      }
    }
  });
});

describe("a read-only replay", () => {
  it("refuses to export, delete or download, with a clear message", async () => {
    await expect(api.exportSession(fixture.session_id)).rejects.toThrow(NOT_AVAILABLE);
    await expect(api.deleteSession(fixture.session_id)).rejects.toThrow(NOT_AVAILABLE);
    await expect(api.download("/x")).rejects.toThrow(NOT_AVAILABLE);
  });

  it("answers anything but a read with 405, and an unknown address, session, turn, check or CSP with 404", async () => {
    const f = fixtureFetch(fixture);
    for (const method of ["POST", "DELETE", "PUT", "PATCH"]) expect((await f("/api/agent/sessions/x/audit", { method, headers: {} })).status).toBe(405);
    const get = async (url: string): Promise<number> => (await f(url, { method: "GET", headers: {} })).status;
    const sid = encodeURIComponent(fixture.session_id);
    expect(await get(`/api/agent/sessions/${sid}/audit`)).toBe(200);
    expect(await get("/api/agent/sessions/other/audit")).toBe(404);
    expect(await get(`/api/agent/sessions/${sid}/turns/99`)).toBe(404);
    expect(await get(`/api/agent/sessions/${sid}/checks/nope`)).toBe(404);
    expect(await get("/api/csp/nope")).toBe(404);
    expect(await get("/api/sources/voice%3Anarration%3A1/bytes?start=5&end=2")).toBe(404);
    expect(await get("/api/sources/voice%3Anarration%3A1/bytes?start=-1&end=2")).toBe(404);
    expect(await get("/api/sources/voice%3Anarration%3A1/bytes?start=a&end=2")).toBe(404);
    expect(await get("/api/elsewhere")).toBe(404);
    expect(await get("/api/csp/__proto__")).toBe(404);
    expect(await get(`/api/agent/sessions/${sid}/turns/constructor`)).toBe(404);
  });

  it("reports a missing item as an error the page can show", async () => {
    await expect(api.turn(fixture.session_id, 99)).rejects.toThrow("request failed (404)");
    await expect(api.checkRun(fixture.session_id, "nope")).rejects.toThrow("request failed (404)");
  });

  it("reads through the same parsers the CAPME page uses", () => {
    expect(parseIndex(fixture.audit).turns).toHaveLength(25);
    expect(parseTurn(fixture.turns["25"]).actions).toHaveLength(1);
    expect(parseCsp(Object.values(fixture.csps)[0]).spans.length).toBeGreaterThan(0);
  });

  it("counts a span's offsets in bytes, not characters", () => {
    expect(byteSlice("héllo wörld", 0, 3)).toBe("hé");
    expect(byteSlice("héllo", 1, 3)).toBe("é");
    expect(byteSlice("abc", 1, 99)).toBe("bc");
  });
});

describe("the vendored CAPME code", () => {
  const manifest = JSON.parse(readFileSync(here("../VENDORED.json"), "utf8")) as {
    source_commit: string;
    files: Record<string, { sha256: string }>;
    excerpts: Record<string, { sha256: string }>;
  };

  it("is byte for byte what was copied, so any edit is noticed", () => {
    expect(manifest.source_commit).toMatch(/^[0-9a-f]{40}$/);
    expect(Object.keys(manifest.files).sort()).toEqual(["src/audit/AuditPage.tsx", "src/audit/api.ts", "src/audit/target.ts"]);
    for (const [path, entry] of Object.entries({ ...manifest.files, ...manifest.excerpts })) {
      expect(sha(`../${path}`), path).toBe(entry.sha256);
    }
  });
});
