import { useEffect, useMemo, useState } from "react";
import type { ReactElement } from "react";
import { AuditPage } from "./audit/AuditPage";
import type { AuditTarget } from "./audit/target";
import { isFixture, makeReplayApi } from "./fixture";
import type { Fixture } from "./fixture";

const FOOTER = "Recorded replay, no live model calls, numbers illustrative.";

/** Which recording to show: the mallet by default, the hammer session with ?demo=hammer. */
export function fixtureFor(search: string): string {
  return new URLSearchParams(search).get("demo") === "hammer" ? "./data/hammer.json" : "./data/fixture.json";
}

export function App({ fixtureUrl = fixtureFor(typeof window === "undefined" ? "" : window.location.search) }: { fixtureUrl?: string }): ReactElement {
  const [fixture, setFixture] = useState<Fixture | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [target, setTarget] = useState<AuditTarget | undefined>(undefined);
  const [openKey, setOpenKey] = useState(0);

  useEffect(() => {
    let live = true;
    fetch(fixtureUrl).then(
      (response) => (response.ok ? response.json() : Promise.reject(new Error(`the recording could not be loaded (${String(response.status)})`))),
    ).then(
      (body: unknown) => {
        if (!live) return;
        if (isFixture(body)) setFixture(body);
        else setProblem("The recording is not in the expected format.");
      },
      (e: unknown) => { if (live) setProblem(e instanceof Error ? e.message : "the recording could not be loaded"); },
    );
    return () => { live = false; };
  }, [fixtureUrl]);

  const api = useMemo(() => (fixture === null ? null : makeReplayApi(fixture)), [fixture]);

  return (
    <main>
      <h1>CAPME audit: the garage notebook, recorded</h1>
      <p className="notice" data-testid="site-notice">
        <a href="../index.html">← All demos</a> · This is the CAPME desktop audit page reading a recorded session.
        {fixture !== null && (
          <> {fixture.label} Event log head <code>{fixture.event_log_head}</code> ({String(fixture.events)} events, verified when this site was built).</>
        )}
      </p>
      {problem !== null && <p role="alert" data-testid="load-error">{problem}</p>}
      {fixture === null || api === null ? (
        problem === null && <p>Loading the recording.</p>
      ) : (
        <>
          <section aria-label="Jump to">
            <h2>Open the page at one item, as a link from a report would</h2>
            <ul className="jumps">
              {fixture.jump.map((j) => (
                <li key={j.label}>
                  <button type="button" data-action="jump" onClick={() => { setTarget(j.target); setOpenKey((k) => k + 1); }}>{j.label}</button>
                </li>
              ))}
            </ul>
          </section>
          <AuditPage
            key={openKey}
            sessionId={fixture.session_id}
            api={api}
            {...(target !== undefined ? { target } : {})}
            onBack={() => { window.location.assign("../index.html"); }}
            onDeleted={() => { window.location.assign("../index.html"); }}
          />
        </>
      )}
      <p className="footer" data-testid="site-footer">{FOOTER}</p>
    </main>
  );
}
