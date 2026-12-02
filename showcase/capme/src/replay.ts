// The recorded backend. Loaded before the CAPME desk, it answers the desk's REST calls and WebSocket from the
// files in recording/ (made by scripts/showcase/record_capme.py from a real CAPME backend). It never sends a
// network request outside this site. Anything that would change data (a prompt, an approval, an edit) is refused
// with a plain message, because a recording cannot run the agent or a model.

const BASE = new URL("recording/", new URL(import.meta.env.BASE_URL, window.location.href)).href;
const NOT_RECORDED = "This is a recording of real sessions. That request was not part of it.";
export const READ_ONLY = "This is a recording. Nothing is sent: no agent or model runs here.";

type Envelope = { v: number; id: string; type: string; ts: number; payload: Record<string, unknown> };

const cache = new Map<string, Promise<unknown>>();
function load(path: string): Promise<unknown> {
  let p = cache.get(path);
  if (!p) {
    p = fetch(BASE + path).then((r) => {
      if (!r.ok) throw new Error(`missing ${path}`);
      return r.json();
    });
    cache.set(path, p);
  }
  return p;
}
const bytesCache = new Map<string, Promise<Uint8Array>>();
function sourceBytes(id: string): Promise<Uint8Array> {
  let p = bytesCache.get(id);
  if (!p) {
    p = fetch(`${BASE}sources/${id}.txt`).then(async (r) => {
      if (!r.ok) throw new Error("missing source");
      return new Uint8Array(await r.arrayBuffer());
    });
    bytesCache.set(id, p);
  }
  return p;
}

/** Listeners for "the visitor tried to change something" (the tour shows a note). */
const refusals: Array<(what: string) => void> = [];
export function onRefusal(fn: (what: string) => void): void {
  refusals.push(fn);
}
function refuse(what: string): void {
  for (const fn of refusals) fn(what);
  window.parent?.postMessage({ capmeReplay: "refused", what }, window.location.origin);
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

async function answer(method: string, url: URL): Promise<Response> {
  const path = url.pathname.replace(/^.*?(\/api\/)/, "/api/");
  if (method === "GET") {
    const src = /^\/api\/sources\/([0-9a-f]{64})\/bytes$/.exec(path);
    if (src?.[1]) {
      const all = await sourceBytes(src[1]).catch(() => null);
      if (!all) return json({ detail: NOT_RECORDED }, 404);
      const start = Number(url.searchParams.get("start") ?? 0);
      const end = url.searchParams.has("end") ? Number(url.searchParams.get("end")) : all.length;
      if (!(start >= 0 && start <= end && end <= all.length)) return json({ detail: "range outside the snapshot" }, 416);
      return new Response(all.slice(start, end), { headers: { "content-type": "text/plain; charset=utf-8" } });
    }
    const index = (await load("rest/index.json")) as Record<string, string>;
    const file = index[`GET ${path}`];
    if (!file) return json({ detail: NOT_RECORDED }, 404);
    const rec = (await load(`rest/${file}`)) as { status: number; body: unknown };
    return typeof rec.body === "string"
      ? new Response(rec.body, { status: rec.status, headers: { "content-type": "text/plain; charset=utf-8" } })
      : json(rec.body, rec.status);
  }
  // Opening a stored report marks it seen: harmless, so it succeeds.
  if (method === "POST" && /^\/api\/reports\/[^/]+\/seen$/.test(path)) return json({});
  // "Catch-up report" asks the backend to build one. The recording answers with the newest stored report.
  const gen = /^\/api\/projects\/([^/]+)\/reports$/.exec(path);
  if (method === "POST" && gen?.[1]) {
    const index = (await load("rest/index.json")) as Record<string, string>;
    const list = (await load(`rest/${index[`GET /api/projects/${gen[1]}/reports`] ?? ""}`).catch(() => null)) as
      | { body: Array<{ report_id: string; created_at: string }> }
      | null;
    const newest = [...(list?.body ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
    const file = newest ? index[`GET /api/reports/${newest.report_id}`] : undefined;
    if (file) return json(((await load(`rest/${file}`)) as { body: unknown }).body);
  }
  refuse(`${method} ${path}`);
  return json({ detail: READ_ONLY }, 403);
}

const realFetch = window.fetch.bind(window);
window.fetch = (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
  const url = new URL(typeof input === "string" || input instanceof URL ? input.toString() : input.url, window.location.href);
  if (url.origin === window.location.origin && url.pathname.includes("/api/")) {
    const method = (init?.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
    return answer(method, url);
  }
  return realFetch(input, init);
};

// ---------------------------------------------------------------- the WebSocket
const fresh = (e: Envelope): Envelope => ({ ...e, id: crypto.randomUUID(), ts: Date.now() });

class ReplaySocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  readyState = 0;
  protocol = "";
  onopen: ((e: Event) => void) | null = null;
  onclose: ((e: CloseEvent) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  private queue: Envelope[] = [];
  private pumping = false;

  constructor(_url: string, protocols?: string | string[]) {
    this.protocol = (Array.isArray(protocols) ? protocols[0] : protocols) ?? "";
    void load("ws.json").then((ws) => {
      this.readyState = 1;
      this.onopen?.(new Event("open"));
      this.push(((ws as { connect: Envelope[] }).connect ?? []).map(fresh));
    });
  }

  private push(envs: Envelope[]): void {
    this.queue.push(...envs);
    if (this.pumping) return;
    this.pumping = true;
    // A few hundred envelopes per tick, so a long session streams in without freezing the page.
    const tick = (): void => {
      const batch = this.queue.splice(0, 250);
      for (const env of batch) {
        if (this.readyState !== 1) return;
        this.onmessage?.(new MessageEvent("message", { data: JSON.stringify(env) }));
      }
      if (this.queue.length > 0) setTimeout(tick, 0);
      else this.pumping = false;
    };
    setTimeout(tick, 0);
  }

  send(data: string): void {
    let env: Envelope;
    try {
      env = JSON.parse(data) as Envelope;
    } catch {
      return;
    }
    if (env.type === "ack") return;
    this.push([{ v: 1, id: crypto.randomUUID(), type: "ack", ts: Date.now(), payload: { id: env.id } }]);
    if (env.type === "agent.subscribe") {
      const sid = String(env.payload.agent_session_id ?? "");
      const from = Number(env.payload.from_seq ?? 1);
      void load(`session-${sid}.json`)
        .then((list) => {
          const envs = (list as Envelope[]).filter(
            (e) => e.type !== "agent.event" || Number((e.payload as { seq?: number }).seq ?? 0) >= from,
          );
          this.push(envs.map(fresh));
        })
        .catch(() => undefined);
      return;
    }
    if (["agent.prompt", "agent.control", "hitl.answer", "text.input", "ledger.pin", "ledger.resolve"].includes(env.type)) {
      refuse(env.type);
    }
  }

  close(): void {
    this.readyState = 3;
    this.onclose?.(new CloseEvent("close"));
  }
  addEventListener(): void {}
  removeEventListener(): void {}
}

(window as unknown as { WebSocket: unknown }).WebSocket = ReplaySocket;

// Inside the tour the desk is in a frame. A CSP link would open a new tab and leave the tour, so it opens in
// this frame instead (the desk reads the address hash at start, so the frame reloads).
if (window.top !== window) {
  // The tour points at what it is about to click.
  const style = document.createElement("style");
  style.textContent =
    ".tour-pulse{outline:3px solid #ff9a4d!important;outline-offset:2px;border-radius:6px;animation:tourp 1s ease-in-out 2}" +
    "@keyframes tourp{50%{outline-color:transparent}}";
  document.head.appendChild(style);
  window.open = ((url?: string | URL): Window | null => {
    if (url === undefined) return null;
    const next = new URL(url.toString(), window.location.href);
    if (next.pathname !== window.location.pathname) return null;
    window.location.hash = next.hash;
    window.location.reload();
    return window;
  }) as typeof window.open;
}
// The desk reads its bearer token from sessionStorage. The recording needs none; any value lets the desk start.
sessionStorage.setItem("capme_token", "recorded-replay");

// Buttons that would change something get a plain note instead of a silent no-op, and a small label says what this is.
const WRITES =
  /^(Send prompt|Start session|New project|New session|Edit|Archive|Unarchive|Resume|Stop|Stop and clear queue|It is fine, carry on|Ask the agent to undo it|Delete session|Confirm delete|Export audit bundle|Save|Approve|Decline)$/;
document.addEventListener(
  "click",
  (e) => {
    const b = (e.target as HTMLElement | null)?.closest("button");
    const text = b?.textContent?.trim() ?? "";
    if (b && WRITES.test(text)) {
      e.preventDefault();
      e.stopPropagation();
      refuse(text);
      note();
    }
  },
  true,
);
let noteTimer = 0;
function note(): void {
  let el = document.getElementById("replay-note");
  if (!el) {
    el = document.createElement("div");
    el.id = "replay-note";
    el.setAttribute("role", "status");
    el.style.cssText =
      "position:fixed;left:50%;bottom:84px;transform:translateX(-50%);background:#1f2a45;color:#eef2fa;border:1px solid #ff9a4d;" +
      "padding:10px 16px;border-radius:10px;font:14px system-ui,sans-serif;z-index:99;max-width:520px;text-align:center";
    document.body.appendChild(el);
  }
  el.textContent = READ_ONLY;
  el.hidden = false;
  window.clearTimeout(noteTimer);
  noteTimer = window.setTimeout(() => { if (el) el.hidden = true; }, 4000);
}
window.addEventListener("DOMContentLoaded", () => {
  const tag = document.createElement("div");
  tag.textContent = "Recorded replay · read-only";
  tag.style.cssText =
    "position:fixed;right:12px;top:10px;background:#fff4ea;color:#9a4a0c;border:1px solid #f2b27e;border-radius:999px;" +
    "padding:3px 10px;font:12px system-ui,sans-serif;z-index:99";
  document.body.appendChild(tag);
});
