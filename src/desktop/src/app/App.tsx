import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import type { FormEvent, MouseEvent, ReactElement } from "react";
import { AgentFeed, INITIAL_AGENT_STATE, reduceAgent } from "../agent";
import { RenderCellView } from "../cells";
import { DiffModal } from "../diff";
import { LedgerPanel } from "../ledger";
import { KeyHandler } from "../mode";
import { makeProjectApi, restHeaders } from "../projects";
import { makeReportApi } from "../views";
import { makeAuditApi } from "../audit";
import { PIN_REQUEST_TYPE, RESOLVE_REQUEST_TYPE, pinRequest, resolveRequest } from "../wire/answers";
import { IndexedDbWireStore, MemoryWireStore, WireSession } from "../wire";
import type { Envelope, WireStore } from "../wire";
import { browserSocketFactory, readToken, watchToken, wireUrl } from "./connect";
import { AppShell } from "./AppShell";
import { INITIAL_STATE, diffProposal, reduce, setConnected } from "./state";
import type { AppState } from "./state";

type Action = { kind: "env"; env: Envelope } | { kind: "connected"; value: boolean };

function step(state: AppState, a: Action): AppState {
  return a.kind === "env" ? reduce(state, a.env) : setConnected(state, a.value);
}

function clientId(): string {
  const key = "capme_client_id";
  const known = localStorage.getItem(key);
  if (known) return known;
  const fresh = crypto.randomUUID();
  localStorage.setItem(key, fresh);
  return fresh;
}

function makeStore(): WireStore {
  return typeof indexedDB === "undefined" ? new MemoryWireStore() : new IndexedDbWireStore(indexedDB);
}

function fetchWithBearer(token: string, id: string): (url: string) => Promise<unknown> {
  return async (url) => {
    const res = await fetch(url, { headers: { Authorization: `Bearer ${token}`, "X-Capme-Client-Id": id } });
    if (!res.ok) throw new Error(`request failed (${String(res.status)})`);
    return res.json();
  };
}

export function App(): ReactElement {
  const [token, setToken] = useState(() => readToken(window.location, sessionStorage));
  useEffect(() => watchToken(window, sessionStorage, setToken), []);
  const [state, dispatch] = useReducer(step, INITIAL_STATE);
  const [agent, dispatchAgent] = useReducer(reduceAgent, INITIAL_AGENT_STATE);
  const session = useRef<WireSession | null>(null);
  const feed = useMemo(
    () =>
      new AgentFeed(
        (type, payload) => (session.current ? session.current.send(type, payload) : Promise.reject(new Error("not connected"))),
        (env) => {
          dispatchAgent({ kind: "env", env });
        },
      ),
    [],
  );
  const [text, setText] = useState("");

  useEffect(() => {
    if (token === null) return;
    const s = new WireSession({
      url: wireUrl(window.location, clientId()),
      token,
      store: makeStore(),
      createSocket: browserSocketFactory,
      onEnvelope: (env) => {
        dispatch({ kind: "env", env });
        feed.onEnvelope(env);
      },
      onConnectionChange: (value) => {
        dispatch({ kind: "connected", value });
        feed.onConnection(value);
      },
    });
    session.current = s;
    s.connect();
    return () => {
      s.disconnect();
      session.current = null;
    };
  }, [token, feed]);

  const send = useMemo(
    () => (type: string, payload: Record<string, unknown>) =>
      session.current ? session.current.send(type, payload) : Promise.reject(new Error("not connected")),
    [],
  );
  const rest = useMemo(() => {
    const id = clientId();
    return {
      api: makeProjectApi((url, init) => fetch(url, init), id, token),
      fetchJson: fetchWithBearer(token ?? "", id),
      audit: makeAuditApi((url, init) => fetch(url, init), restHeaders(id, token)),
      reports: makeReportApi((url, init) => fetch(url, init), id, restHeaders(id, token)),
    };
  }, [token]);
  const keys = useMemo(() => new KeyHandler(send), [send]);

  const stateRef = useRef(state);
  stateRef.current = state;
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      const plan = stateRef.current.plan;
      if (plan === null) return;
      const target = e.target as HTMLElement | null;
      const handled = keys.handle(
        e.key,
        target ? { tagName: target.tagName, type: (target as HTMLInputElement).type, isContentEditable: target.isContentEditable } : null,
        { cell: plan.cell, awaiting: stateRef.current.awaiting, messageId: plan.messageId },
      );
      if (handled) e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [keys]);

  if (token === null) {
    return <p>Open this page with #token=&lt;bearer token&gt; to connect.</p>;
  }

  const submit = (e: FormEvent): void => {
    e.preventDefault();
    const value = text.trim();
    if (value === "") return;
    void send("text.input", { text: value }).catch(() => undefined);
    setText("");
  };
  const proposal = diffProposal(state);
  const onPinClick = (e: MouseEvent<HTMLElement>): void => {
    const el = e.target as HTMLElement;
    const btn = el.closest?.('[data-action="pin"]');
    const messageId = state.plan?.messageId;
    if (btn && messageId) void send(PIN_REQUEST_TYPE, pinRequest(messageId)).catch(() => undefined);
  };
  const onResolve = (entryId: string): void => {
    void send(RESOLVE_REQUEST_TYPE, resolveRequest(entryId)).catch(() => undefined);
  };

  const chat = (
    <div data-testid="chat-page">
      {state.notice !== null && <p role="alert">{state.notice}</p>}
      <form onSubmit={submit}>
        <input value={text} onChange={(e) => { setText(e.target.value); }} aria-label="Message" maxLength={8000} />
        <button type="submit" disabled={!state.connected}>Send</button>
      </form>
      {state.plan !== null && (
        <div onClick={onPinClick}>
          <RenderCellView plan={state.plan} speaking={state.speakingMessageId === state.plan.messageId} />
        </div>
      )}
      {state.plan?.cell === "DEEP_AUDIT_DESKTOP" && proposal !== null && (
        <DiffModal proposal={proposal} send={send} />
      )}
      <LedgerPanel entries={state.ledger} onResolve={onResolve} />
    </div>
  );

  return (
    <main>
      <p data-testid="status">{state.connected ? "Connected" : "Connecting"}</p>
      <AppShell
        agent={agent}
        dispatchAgent={dispatchAgent}
        feed={feed}
        ledger={state.ledger}
        send={send}
        api={rest.api}
        fetchJson={rest.fetchJson}
        reports={rest.reports}
        audit={rest.audit}
        chat={chat}
      />
    </main>
  );
}
