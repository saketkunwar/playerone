// Serves the recorded mallet session to the vendored CAPME audit code, in place of the backend.
//
// The vendored makeAuditApi builds the REST calls of the real backend. Here the "network" is a function
// that answers those same calls from the recorded fixture (made by notebook/export_capme.py). Nothing
// leaves the page. Anything that would change data (export, delete) is refused.
import { makeAuditApi } from "./audit/api";
import type { AuditApi, AuditFetch } from "./audit/api";
import type { AuditTarget } from "./audit/target";

export interface Jump {
  label: string;
  target: AuditTarget;
}

export interface Fixture {
  format: string;
  session_id: string;
  demo_id: string;
  label: string;
  event_log_head: string;
  events: number;
  audit: unknown;
  turns: Record<string, unknown>;
  checks: Record<string, unknown>;
  csps: Record<string, unknown>;
  sources: Record<string, string>;
  jump: Jump[];
}

export const FIXTURE_FORMAT = "capme-audit-fixture-1";
export const NOT_AVAILABLE = "Not available in the recorded replay: it is read-only.";

type Reply = Awaited<ReturnType<AuditFetch>>;

const reply = (status: number, body: unknown): Reply => ({
  ok: status >= 200 && status < 300,
  status,
  json: () => Promise.resolve(body),
  text: () => Promise.resolve(typeof body === "string" ? body : JSON.stringify(body)),
  blob: () => Promise.resolve(new Blob([typeof body === "string" ? body : JSON.stringify(body)])),
});

/** The bytes [start, end) of a UTF-8 text, as text. A span's offsets count bytes, not characters. */
export function byteSlice(text: string, start: number, end: number): string {
  const bytes = new TextEncoder().encode(text);
  return new TextDecoder().decode(bytes.slice(start, end));
}

export function isFixture(value: unknown): value is Fixture {
  return typeof value === "object" && value !== null && (value as { format?: unknown }).format === FIXTURE_FORMAT;
}

/** Answers the audit page's GET requests from the fixture. Every other method gets 405. */
export function fixtureFetch(fixture: Fixture): AuditFetch {
  const sid = encodeURIComponent(fixture.session_id);
  return (url, init) => {
    if (init.method !== "GET") return Promise.resolve(reply(405, { error: NOT_AVAILABLE }));
    const parsed = new URL(url, "http://replay.invalid");
    const path = parsed.pathname;
    const find = <T>(table: Record<string, T>, key: string): T | undefined => (Object.hasOwn(table, key) ? table[key] : undefined);
    let m = /^\/api\/agent\/sessions\/([^/]+)\/audit$/.exec(path);
    if (m) return Promise.resolve(m[1] === sid ? reply(200, fixture.audit) : reply(404, { error: "no such session" }));
    m = /^\/api\/agent\/sessions\/([^/]+)\/turns\/(\d+)$/.exec(path);
    if (m) {
      const turn = m[1] === sid ? find(fixture.turns, m[2] ?? "") : undefined;
      return Promise.resolve(turn === undefined ? reply(404, { error: "no such turn" }) : reply(200, turn));
    }
    m = /^\/api\/agent\/sessions\/([^/]+)\/checks\/([^/]+)$/.exec(path);
    if (m) {
      const check = m[1] === sid ? find(fixture.checks, decodeURIComponent(m[2] ?? "")) : undefined;
      return Promise.resolve(check === undefined ? reply(404, { error: "no such check run" }) : reply(200, check));
    }
    m = /^\/api\/csp\/([^/]+)$/.exec(path);
    if (m) {
      const csp = find(fixture.csps, decodeURIComponent(m[1] ?? ""));
      return Promise.resolve(csp === undefined ? reply(404, { error: "no such CSP" }) : reply(200, csp));
    }
    m = /^\/api\/sources\/([^/]+)\/bytes$/.exec(path);
    if (m) {
      const source = find(fixture.sources, decodeURIComponent(m[1] ?? ""));
      const start = Number(parsed.searchParams.get("start"));
      const end = Number(parsed.searchParams.get("end"));
      if (source === undefined || !Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start) {
        return Promise.resolve(reply(404, { error: "no such bytes" }));
      }
      return Promise.resolve(reply(200, byteSlice(source, start, end)));
    }
    return Promise.resolve(reply(404, { error: "unknown address" }));
  };
}

/** The vendored audit API over the fixture, with the actions that would change data refused with a clear message. */
export function makeReplayApi(fixture: Fixture): AuditApi {
  const real = makeAuditApi(fixtureFetch(fixture), {});
  const refuse = (): Promise<never> => Promise.reject(new Error(NOT_AVAILABLE));
  return { ...real, exportSession: refuse, deleteSession: refuse, download: refuse };
}
