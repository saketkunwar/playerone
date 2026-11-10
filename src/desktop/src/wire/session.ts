import { isUuid4, parseEnvelope, PROTOCOL_VERSION, serializeEnvelope, type Envelope } from "./envelope";
import type { WireStore } from "./journal";

/** Maximum reconnect interval (Req 22.4). */
export const MAX_RECONNECT_INTERVAL_MS = 5000;

/** Minimal WebSocket surface used by the session; a fake implements it in tests. */
export interface WireSocket {
  send(data: string): void;
  close(): void;
  onopen: (() => void) | null;
  onclose: (() => void) | null;
  onmessage: ((data: unknown) => void) | null;
  onerror: (() => void) | null;
}

export interface WireSocketFactory {
  (url: string, protocols: string[]): WireSocket;
}

export interface Timers {
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
}

export interface WireSessionOptions {
  url: string;
  /** Bearer token (Req 23); sent as the `capme.bearer.<token>` subprotocol. */
  token: string;
  store: WireStore;
  createSocket: WireSocketFactory;
  timers?: Timers;
  now?: () => number;
  newId?: () => string;
  /** Reconnect interval in ms; clamped to 1..MAX_RECONNECT_INTERVAL_MS. */
  reconnectIntervalMs?: number;
  /** Called for each new (non-duplicate, non-ack) valid envelope. */
  onEnvelope: (env: Envelope) => void;
  onConnectionChange?: (connected: boolean) => void;
}

const defaultTimers: Timers = {
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (h) => {
    clearTimeout(h as ReturnType<typeof setTimeout>);
  },
};

export class WireSession {
  private socket: WireSocket | null = null;
  private connected = false;
  private userClosed = true;
  private retryHandle: unknown = null;
  private readonly timers: Timers;
  private readonly interval: number;
  private readonly now: () => number;
  private readonly newId: () => string;
  /** Serializes inbound processing and sends so order is preserved. */
  private chain: Promise<void> = Promise.resolve();
  private readonly sentThisConnection = new Set<string>();

  constructor(private readonly opts: WireSessionOptions) {
    this.timers = opts.timers ?? defaultTimers;
    this.interval = Math.min(
      MAX_RECONNECT_INTERVAL_MS,
      Math.max(1, opts.reconnectIntervalMs ?? MAX_RECONNECT_INTERVAL_MS),
    );
    this.now = opts.now ?? (() => Date.now());
    this.newId = opts.newId ?? (() => crypto.randomUUID());
  }

  get isConnected(): boolean {
    return this.connected;
  }

  /** Start (or restart) the connection. */
  connect(): void {
    this.userClosed = false;
    this.open();
  }

  /** User-initiated disconnect: no reconnect attempts. */
  disconnect(): void {
    this.userClosed = true;
    this.cancelRetry();
    const s = this.socket;
    this.socket = null;
    s?.close();
    this.setConnected(false);
  }

  /** Journal an envelope, then send it if connected. Returns the envelope. */
  async send(type: string, payload: Record<string, unknown>): Promise<Envelope> {
    const env: Envelope = { v: PROTOCOL_VERSION, id: this.newId(), type, ts: this.now(), payload };
    await this.enqueue(async () => {
      await this.opts.store.append(env);
      if (this.connected && !this.sentThisConnection.has(env.id)) this.transmit(env);
    });
    return env;
  }

  /** Resolves when all queued work has finished (useful for tests and shutdown). */
  idle(): Promise<void> {
    return this.chain;
  }

  private enqueue(task: () => Promise<void>): Promise<void> {
    const next = this.chain.then(task);
    this.chain = next.catch(() => undefined);
    return next;
  }

  private transmit(env: Envelope): void {
    this.sentThisConnection.add(env.id);
    this.socket?.send(serializeEnvelope(env));
  }

  private open(): void {
    this.cancelRetry();
    if (this.socket) {
      const old = this.socket;
      this.socket = null;
      old.onclose = null;
      old.close();
    }
    const sock = this.opts.createSocket(this.opts.url, [`capme.bearer.${this.opts.token}`]);
    this.socket = sock;
    sock.onopen = () => {
      if (this.socket !== sock) return;
      this.sentThisConnection.clear();
      // Replay the journal in send order before any new envelope (Req 3.6).
      void this.enqueue(async () => {
        const pending = await this.opts.store.list();
        if (this.socket !== sock) return;
        for (const env of pending) this.transmit(env);
        this.setConnected(true);
      });
    };
    sock.onmessage = (data) => {
      if (this.socket !== sock) return;
      void this.enqueue(() => this.receive(data));
    };
    sock.onerror = () => {
      /* close follows; handled in onclose */
    };
    sock.onclose = () => {
      if (this.socket !== sock) return;
      this.socket = null;
      this.setConnected(false);
      if (!this.userClosed) this.scheduleRetry();
    };
  }

  private async receive(data: unknown): Promise<void> {
    const env = parseEnvelope(data);
    if (env === null) return; // Req 3.12: discard, no ack.
    if (env.type === "ack") {
      const id = env.payload["id"];
      if (isUuid4(id)) await this.opts.store.remove(id);
      return;
    }
    // Ack every non-ack envelope, including duplicates (Req 3.4, 3.8).
    const seen = await this.opts.store.hasProcessed(env.id);
    this.sendAck(env.id);
    if (seen) return;
    await this.opts.store.markProcessed(env.id);
    this.opts.onEnvelope(env);
  }

  private sendAck(id: string): void {
    const ack: Envelope = {
      v: PROTOCOL_VERSION,
      id: this.newId(),
      type: "ack",
      ts: this.now(),
      payload: { id },
    };
    // Acks are never journaled (Req 3.5).
    this.socket?.send(serializeEnvelope(ack));
  }

  private scheduleRetry(): void {
    this.cancelRetry();
    this.retryHandle = this.timers.setTimeout(() => {
      this.retryHandle = null;
      if (!this.userClosed) this.open();
    }, this.interval);
  }

  private cancelRetry(): void {
    if (this.retryHandle !== null) this.timers.clearTimeout(this.retryHandle);
    this.retryHandle = null;
  }

  private setConnected(value: boolean): void {
    if (this.connected === value) return;
    this.connected = value;
    this.opts.onConnectionChange?.(value);
  }
}
