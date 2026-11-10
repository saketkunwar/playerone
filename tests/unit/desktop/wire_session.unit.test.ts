import { describe, expect, it } from "vitest";
import {
  MAX_RECONNECT_INTERVAL_MS,
  MemoryWireStore,
  WireSession,
  parseEnvelope,
  type Envelope,
  type Timers,
  type WireSocket,
} from "../../../src/desktop/src/wire";

class FakeSocket implements WireSocket {
  sent: Envelope[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  onmessage: ((data: unknown) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(
    readonly url: string,
    readonly protocols: string[],
  ) {}
  send(data: string): void {
    this.sent.push(JSON.parse(data) as Envelope);
  }
  close(): void {
    this.closed = true;
  }
  receive(env: unknown): void {
    this.onmessage?.(typeof env === "string" ? env : JSON.stringify(env));
  }
}

class FakeTimers implements Timers {
  pending = new Map<number, { fn: () => void; ms: number }>();
  private next = 1;
  setTimeout(fn: () => void, ms: number): unknown {
    const h = this.next++;
    this.pending.set(h, { fn, ms });
    return h;
  }
  clearTimeout(h: unknown): void {
    this.pending.delete(h as number);
  }
  fire(): void {
    const [h, t] = [...this.pending.entries()][0] ?? [];
    if (h === undefined || t === undefined) throw new Error("no timer");
    this.pending.delete(h);
    t.fn();
  }
}

let counter = 0;
function uuid(): string {
  counter += 1;
  const hex = counter.toString(16).padStart(12, "0");
  return `00000000-0000-4000-8000-${hex}`;
}

function setup(extra: { interval?: number } = {}) {
  const store = new MemoryWireStore();
  const timers = new FakeTimers();
  const sockets: FakeSocket[] = [];
  const received: Envelope[] = [];
  const states: boolean[] = [];
  const session = new WireSession({
    url: "ws://x/ws",
    token: "tok",
    store,
    timers,
    newId: uuid,
    now: () => 1000,
    reconnectIntervalMs: extra.interval,
    createSocket: (url, protocols) => {
      const s = new FakeSocket(url, protocols);
      sockets.push(s);
      return s;
    },
    onEnvelope: (e) => received.push(e),
    onConnectionChange: (c) => states.push(c),
  });
  const last = (): FakeSocket => sockets[sockets.length - 1] as FakeSocket;
  return { store, timers, sockets, received, states, session, last };
}

async function open(ctx: ReturnType<typeof setup>): Promise<FakeSocket> {
  ctx.session.connect();
  ctx.last().onopen?.();
  await ctx.session.idle();
  return ctx.last();
}

const inbound = (type = "csp.render"): Envelope => ({
  v: 1,
  id: uuid(),
  type,
  ts: 5,
  payload: { a: 1 },
});

describe("parseEnvelope", () => {
  it("accepts a valid envelope and rejects malformed ones", () => {
    const ok = inbound();
    expect(parseEnvelope(JSON.stringify(ok))).toEqual(ok);
    expect(parseEnvelope("nope")).toBeNull();
    expect(parseEnvelope("[]")).toBeNull();
    expect(parseEnvelope(new ArrayBuffer(1))).toBeNull();
    expect(parseEnvelope(JSON.stringify({ ...ok, id: "abc" }))).toBeNull();
    expect(parseEnvelope(JSON.stringify({ ...ok, v: 1.5 }))).toBeNull();
    expect(parseEnvelope(JSON.stringify({ ...ok, ts: "1" }))).toBeNull();
    expect(parseEnvelope(JSON.stringify({ ...ok, payload: [] }))).toBeNull();
    expect(parseEnvelope(JSON.stringify({ ...ok, type: "" }))).toBeNull();
  });
});

describe("WireSession", () => {
  it("authenticates with the bearer subprotocol", async () => {
    const ctx = setup();
    const s = await open(ctx);
    expect(s.protocols).toEqual(["capme.bearer.tok"]);
    expect(ctx.states).toEqual([true]);
  });

  it("journals a sent envelope until acked", async () => {
    const ctx = setup();
    const s = await open(ctx);
    const env = await ctx.session.send("approval.decision", { ok: true });
    expect(s.sent.map((e) => e.id)).toEqual([env.id]);
    expect(await ctx.store.list()).toHaveLength(1);
    s.receive({ v: 1, id: uuid(), type: "ack", ts: 1, payload: { id: env.id } });
    await ctx.session.idle();
    expect(await ctx.store.list()).toHaveLength(0);
  });

  it("acks inbound envelopes, delivers once, and re-acks duplicates", async () => {
    const ctx = setup();
    const s = await open(ctx);
    const e = inbound();
    s.receive(e);
    s.receive(e);
    await ctx.session.idle();
    expect(ctx.received).toEqual([e]);
    const acks = s.sent.filter((m) => m.type === "ack");
    expect(acks.map((a) => a.payload["id"])).toEqual([e.id, e.id]);
    expect(await ctx.store.list()).toHaveLength(0); // acks are not journaled
  });

  it("discards invalid messages without an ack", async () => {
    const ctx = setup();
    const s = await open(ctx);
    s.receive("not json");
    s.receive({ v: 1, id: "bad", type: "x", ts: 1, payload: {} });
    await ctx.session.idle();
    expect(s.sent).toHaveLength(0);
    expect(ctx.received).toHaveLength(0);
  });

  it("acks even an ack-less unknown type but never acks an ack", async () => {
    const ctx = setup();
    const s = await open(ctx);
    s.receive({ v: 1, id: uuid(), type: "ack", ts: 1, payload: { id: uuid() } });
    await ctx.session.idle();
    expect(s.sent).toHaveLength(0);
  });

  it("queues sends while disconnected and replays in order on reconnect", async () => {
    const ctx = setup();
    const a = await ctx.session.send("t", { n: 1 });
    const b = await ctx.session.send("t", { n: 2 });
    const s = await open(ctx);
    expect(s.sent.map((e) => e.id)).toEqual([a.id, b.id]);
    const c = await ctx.session.send("t", { n: 3 });
    expect(s.sent.map((e) => e.id)).toEqual([a.id, b.id, c.id]);
  });

  it("replays unacked envelopes after an unexpected close, retrying within 5 s", async () => {
    const ctx = setup({ interval: 60000 });
    const s1 = await open(ctx);
    const a = await ctx.session.send("t", {});
    s1.onclose?.();
    expect(ctx.session.isConnected).toBe(false);
    expect(ctx.states).toEqual([true, false]);
    expect([...ctx.timers.pending.values()].map((t) => t.ms)).toEqual([MAX_RECONNECT_INTERVAL_MS]);
    ctx.timers.fire();
    expect(ctx.sockets).toHaveLength(2);
    expect(ctx.last().protocols).toEqual(["capme.bearer.tok"]);
    ctx.last().onopen?.();
    await ctx.session.idle();
    expect(ctx.last().sent.map((e) => e.id)).toEqual([a.id]);
  });

  it("keeps retrying after failed attempts", async () => {
    const ctx = setup({ interval: 1000 });
    ctx.session.connect();
    for (let i = 0; i < 3; i++) {
      ctx.last().onclose?.();
      expect([...ctx.timers.pending.values()].map((t) => t.ms)).toEqual([1000]);
      ctx.timers.fire();
    }
    expect(ctx.sockets).toHaveLength(4);
  });

  it("does not retry after a user-initiated disconnect", async () => {
    const ctx = setup();
    const s = await open(ctx);
    ctx.session.disconnect();
    expect(s.closed).toBe(true);
    s.onclose?.();
    expect(ctx.timers.pending.size).toBe(0);
    expect(ctx.session.isConnected).toBe(false);
  });

  it("dedupes across a reconnect using the persisted processed set", async () => {
    const ctx = setup();
    const s1 = await open(ctx);
    const e = inbound();
    s1.receive(e);
    await ctx.session.idle();
    s1.onclose?.();
    ctx.timers.fire();
    const s2 = ctx.last();
    s2.onopen?.();
    await ctx.session.idle();
    s2.receive(e);
    await ctx.session.idle();
    expect(ctx.received).toHaveLength(1);
    expect(s2.sent.filter((m) => m.type === "ack")).toHaveLength(1);
  });
});
