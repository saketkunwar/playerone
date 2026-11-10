// Browser glue: builds the WebSocket URL and adapts `WebSocket` to the `WireSocket` seam.
import type { WireSocket, WireSocketFactory } from "../wire";

export function wireUrl(location: { host: string }, clientId: string): string {
  return `wss://${location.host}/ws?client_id=${encodeURIComponent(clientId)}&client_type=desktop`;
}

export const browserSocketFactory: WireSocketFactory = (url, protocols) => {
  const ws = new WebSocket(url, protocols);
  const sock: WireSocket = {
    send: (d) => {
      ws.send(d);
    },
    close: () => {
      ws.close();
    },
    onopen: null,
    onclose: null,
    onmessage: null,
    onerror: null,
  };
  ws.onopen = () => sock.onopen?.();
  ws.onclose = () => sock.onclose?.();
  ws.onerror = () => sock.onerror?.();
  ws.onmessage = (e: MessageEvent) => sock.onmessage?.(e.data);
  return sock;
};

/** Token from `#token=...` (removed from the address bar), else sessionStorage. */
export function readToken(
  loc: { hash: string },
  storage: Pick<Storage, "getItem" | "setItem">,
): string | null {
  const m = /(?:^#|&)token=([^&]+)/.exec(loc.hash);
  if (m?.[1]) {
    const token = decodeURIComponent(m[1]);
    storage.setItem("capme_token", token);
    return token;
  }
  return storage.getItem("capme_token");
}
