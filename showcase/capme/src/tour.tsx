// The CAPME tour: real recorded sessions, the real compiler on the phone and the desk views, and the real desk
// app in a frame. Nothing here calls a model or a server; the files come from recording/.
import { StrictMode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactElement } from "react";
import { createRoot } from "react-dom/client";
import { playEarcon } from "@desk/earcon/synth";
import type { EarconCue } from "@desk/earcon";
import { CHAPTERS } from "./chapters";
import type { Cell, Chapter, DeskStep } from "./chapters";
import { PlanView, fieldsUsed, planFor } from "./views";
import type { RecordedCsp } from "./views";
import "./tour.css";

const DWELL_MS = 16000;
/** Optional narration: audio/<chapter id>.mp3 (see showcase/capme/public/audio/README.md). Missing files are skipped. */
const clips = new Map<string, Promise<boolean>>();
function hasClip(id: string): Promise<boolean> {
  let p = clips.get(id);
  if (!p) {
    p = fetch(`audio/${id}.mp3`, { method: "HEAD" }).then((r) => r.ok && (r.headers.get("content-type") ?? "").includes("audio"), () => false);
    clips.set(id, p);
  }
  return p;
}
const REC = "recording/";
const CELLS: Array<{ id: Cell; label: string; hint: string }> = [
  { id: "KINETIC", label: "Speak", hint: "moving, hands busy" },
  { id: "GLANCEABLE", label: "Glance", hint: "a few seconds" },
  { id: "DEEP_AUDIT", label: "Deep audit", hint: "sitting down" },
];

let restIndex: Promise<Record<string, string>> | null = null;
async function loadCsp(id: string): Promise<RecordedCsp> {
  restIndex ??= fetch(`${REC}rest/index.json`).then((r) => r.json() as Promise<Record<string, string>>);
  const file = (await restIndex)[`GET /api/csp/${id}`];
  if (!file) throw new Error("CSP not in the recording");
  return ((await (await fetch(`${REC}rest/${file}`)).json()) as { body: RecordedCsp }).body;
}

// ---------------------------------------------------------------- sound
let audio: AudioContext | null = null;
function earcon(cue: string | null | undefined): void {
  if (!cue) return;
  audio ??= new AudioContext();
  void audio.resume();
  playEarcon(audio as never, cue as EarconCue, () => undefined);
}
function speak(text: string): void {
  if (!("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.rate = 1.02;
  window.speechSynthesis.speak(u);
}

// ---------------------------------------------------------------- driving the real desk
const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));
async function find(doc: Document, step: Extract<DeskStep, { click: string }>): Promise<HTMLElement | null> {
  for (let i = 0; i < 60; i += 1) {
    let all = [...doc.querySelectorAll<HTMLElement>(step.click)];
    if (step.text) all = all.filter((el) => (el.textContent ?? "").trim().startsWith(step.text ?? ""));
    const el = step.last ? all[all.length - 1] : all[step.nth ?? 0];
    if (el) return el;
    await sleep(150);
  }
  return null;
}
async function drive(frame: HTMLIFrameElement, steps: DeskStep[], alive: () => boolean): Promise<void> {
  const doc = frame.contentDocument;
  if (!doc) return;
  for (const step of steps) {
    if (!alive()) return;
    if ("wait" in step) {
      await sleep(step.wait);
      continue;
    }
    const el = await find(doc, step);
    if (!el || !alive()) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.add("tour-pulse");
    await sleep(450);
    el.click();
    await sleep(350);
  }
}

// ---------------------------------------------------------------- parts
function Phone({ chapter, csp, cell, real }: { chapter: Chapter; csp: RecordedCsp | null; cell: Cell; real: boolean }): ReactElement {
  const shot = chapter.phoneShot ?? (real ? chapter.realShot : undefined);
  return (
    <div className="phone">
      <div className="phone-notch" />
      {shot ? (
        <figure className="phone-shot">
          <img src={shot.src} alt={shot.caption} />
        </figure>
      ) : (
        <div className="phone-screen">
          <div className="phone-bar">
            <span>GarageNote</span>
            <span className="muted">{CELLS.find((c) => c.id === cell)?.label}</span>
          </div>
          {chapter.said && (
            <div className={`said ${chapter.said.from}`}>
              <small>{chapter.said.from === "phone" ? "You, from this phone" : "You, at the desk"}</small>
              <p>{chapter.said.text}</p>
            </div>
          )}
          {csp ? <PlanView csp={csp} cell={cell} device="PHONE" /> : <p className="muted">Loading the recorded answer…</p>}
        </div>
      )}
      {shot && <p className="phone-caption">{shot.caption}</p>}
    </div>
  );
}

function RawCsp({ csp, used }: { csp: RecordedCsp; used: string[] }): ReactElement {
  const keys = ["spoken_projection", "epistemic_summary", "audit_claims", "provenance_ledger", "visual_topology", "comparative_matrix", "hitl_proposal"];
  return (
    <div className="raw">
      <p className="muted">
        The payload exactly as recorded. Highlighted fields are the ones the two screens above read. The rest are kept for
        the audit.
      </p>
      {keys.map((k) => {
        const v = (csp as unknown as Record<string, unknown>)[k];
        return (
          <details key={k} open={used.includes(k) && k !== "provenance_ledger"} className={used.includes(k) ? "used" : ""}>
            <summary>
              <code>{k}</code> {v == null ? <span className="muted">absent</span> : used.includes(k) ? <span className="tag">used</span> : null}
            </summary>
            {v != null && <pre>{JSON.stringify(v, null, 2)}</pre>}
          </details>
        );
      })}
    </div>
  );
}

function App(): ReactElement {
  const start = Math.max(0, CHAPTERS.findIndex((c) => `#${c.id}` === window.location.hash));
  const [index, setIndex] = useState(start);
  const chapter = CHAPTERS[index] as Chapter;
  const [cell, setCell] = useState<Cell>(chapter.cell ?? "GLANCEABLE");
  const [deskCell, setDeskCell] = useState<Cell>(chapter.deskCell ?? "DEEP_AUDIT");
  const [csp, setCsp] = useState<RecordedCsp | null>(null);
  const [tab, setTab] = useState<"views" | "desk" | "raw">(chapter.right);
  const [playing, setPlaying] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [touched, setTouched] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement | null>(null);
  const [deskKey, setDeskKey] = useState(0);
  const [real, setReal] = useState(false);
  const [clip, setClip] = useState(false);
  const voice = useRef<HTMLAudioElement | null>(null);

  const go = useCallback((n: number) => {
    const next = Math.max(0, Math.min(CHAPTERS.length - 1, n));
    const ch = CHAPTERS[next] as Chapter;
    setIndex(next);
    setCell(ch.cell ?? "GLANCEABLE");
    setDeskCell(ch.deskCell ?? "DEEP_AUDIT");
    setTab(ch.right);
    setElapsed(0);
    setReal(false);
    setDeskKey((k) => k + 1);
    window.history.replaceState(null, "", `#${ch.id}`);
  }, []);

  useEffect(() => {
    setCsp(null);
    if (!chapter.csp) return;
    let live = true;
    loadCsp(chapter.csp).then((c) => { if (live) setCsp(c); }, () => undefined);
    return () => { live = false; };
  }, [chapter.csp]);

  useEffect(() => {
    let live = true;
    setClip(false);
    void hasClip(chapter.id).then((ok) => { if (live) setClip(ok); });
    return () => { live = false; voice.current?.pause(); };
  }, [chapter.id]);
  useEffect(() => {
    if (clip && playing && voice.current) { voice.current.currentTime = 0; void voice.current.play().catch(() => undefined); }
  }, [clip, playing, chapter.id]);

  useEffect(() => {
    if (touched && chapter.earcon && csp) earcon(csp.epistemic_summary.earcon_cue);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [csp]);

  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => setElapsed((e) => e + 250), 250);
    return () => clearInterval(t);
  }, [playing]);
  useEffect(() => {
    if (!playing || elapsed < DWELL_MS) return;
    if (index < CHAPTERS.length - 1) go(index + 1);
    else setPlaying(false);
  }, [elapsed, playing, index, go]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === "ArrowRight") { setTouched(true); go(index + 1); }
      if (e.key === "ArrowLeft") { setTouched(true); go(index - 1); }
      if (e.key === " " && (e.target as HTMLElement).tagName !== "BUTTON") { e.preventDefault(); setPlaying((p) => !p); }
    };
    const onMsg = (e: MessageEvent): void => {
      if (e.origin === window.location.origin && (e.data as { capmeReplay?: string })?.capmeReplay === "refused") {
        setNote("This is a recording, so nothing is sent: no agent or model runs here. Everything you can open is live.");
        setPlaying(false);
        setTimeout(() => setNote(null), 5000);
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("message", onMsg);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("message", onMsg); };
  }, [index, go]);

  const onDeskLoad = (): void => {
    const f = frame.current;
    if (!f || !chapter.desk) return;
    const key = deskKey;
    void drive(f, chapter.desk, () => key === deskKey);
  };

  const used = useMemo(() => {
    if (!csp) return [];
    const of = (c: Cell, d: "PHONE" | "DESK"): string[] => (c === "KINETIC" ? ["spoken_projection", "epistemic_summary"] : fieldsUsed(planFor(csp, c, d)));
    return [...new Set([...of(cell, "PHONE"), ...of(deskCell, "DESK")])];
  }, [csp, cell, deskCell]);
  const interact = (): void => { setTouched(true); setPlaying(false); };
  const deskSrc = chapter.right === "desk" ? `desk.html?c=${chapter.id}-${String(deskKey)}` : `desk.html#view=csp&id=${chapter.csp ?? ""}`;

  return (
    <div className="tour" onPointerDown={() => setTouched(true)}>
      <header className="top">
        <a className="brand" href="../">CAPME</a>
        <span className="tagline">One answer, shaped for where you are.</span>
        <span className="badge">Recorded replay of real sessions · no model runs on this page</span>
        <a className="next-app" href="../garage/">The app it built →</a>
      </header>

      <nav className="rail" aria-label="Chapters">
        <button type="button" className="play" onClick={() => { setTouched(true); setPlaying((p) => !p); }} aria-pressed={playing}>
          {playing ? "❚❚ Pause" : "▶ Play tour"}
        </button>
        {CHAPTERS.map((c, i) => (
          <button key={c.id} type="button" className={`step ${i === index ? "on" : ""} ${i < index ? "done" : ""}`} onClick={() => { interact(); go(i); }}>
            <span className="num">{i + 1}</span>
            <span className="t">{c.title}</span>
            {i === index && playing && <span className="bar" style={{ width: `${String(Math.min(100, (elapsed / DWELL_MS) * 100))}%` }} />}
          </button>
        ))}
      </nav>

      <section className="caption">
        <div>
          <h1>{chapter.title}</h1>
          <p className="lead">{chapter.lead}</p>
        </div>
        <div>
          <p className="story">{chapter.story}</p>
          <p className="try"><b>Try it:</b> {chapter.tryIt}</p>
          {clip && (
            <p className="listen">
              <audio ref={voice} src={`audio/${chapter.id}.mp3`} controls preload="none" />
            </p>
          )}
        </div>
      </section>

      <main className="stage">
        <div className="left">
          {chapter.csp && !chapter.phoneShot && (
            <div className="cells" role="group" aria-label="View">
              {CELLS.map((c) => (
                <button key={c.id} type="button" className={c.id === cell ? "on" : ""} onClick={() => { interact(); setCell(c.id); if (c.id === "KINETIC" && csp) { earcon(csp.epistemic_summary.earcon_cue); speak(`${csp.spoken_projection.bluf_headline} ${csp.spoken_projection.voice_options_prompt ?? ""}`); } }}>
                  {c.label}
                  <small>{c.hint}</small>
                </button>
              ))}
              {csp && (
                <button type="button" className="speaker" title="Hear it" onClick={() => { interact(); earcon(csp.epistemic_summary.earcon_cue); speak(csp.spoken_projection.bluf_headline); }}>
                  🔊
                </button>
              )}
            </div>
          )}
          <Phone chapter={chapter} csp={csp} cell={cell} real={real} />
          {chapter.realShot && (
            <div className="cells small">
              <button type="button" className={!real ? "on" : ""} onClick={() => { interact(); setReal(false); }}>Compiled view</button>
              <button type="button" className={real ? "on" : ""} onClick={() => { interact(); setReal(true); }}>Real phone</button>
            </div>
          )}
        </div>

        <div className="right">
          <div className="tabs" role="tablist">
            {chapter.csp && (
              <button type="button" role="tab" aria-selected={tab === "views"} onClick={() => { interact(); setTab("views"); }}>
                Same CSP on the desk
              </button>
            )}
            <button type="button" role="tab" aria-selected={tab === "desk"} onClick={() => { interact(); setTab("desk"); }}>
              The real desk app
            </button>
            {chapter.csp && (
              <button type="button" role="tab" aria-selected={tab === "raw"} onClick={() => { interact(); setTab("raw"); }}>
                Raw CSP
              </button>
            )}
            {csp && tab !== "desk" && (
              <button type="button" role="tab" aria-selected={false} className="open-real" onClick={() => { interact(); setTab("desk"); }}>
                Open this CSP in the real desk ↗
              </button>
            )}
          </div>
          <div className="pane" onPointerDown={interact}>
            {tab === "views" && csp && (
              <div className="desk-views">
                <div className="desk-cells" role="group" aria-label="Desk view">
                  <span className="muted">The desk shows it as</span>
                  {CELLS.map((c) => (
                    <button key={c.id} type="button" className={c.id === deskCell ? "on" : ""} onClick={() => { interact(); setDeskCell(c.id); }}>
                      {c.label}
                    </button>
                  ))}
                </div>
                <PlanView csp={csp} cell={deskCell} device="DESK" />
                <p className="fine">
                  Layout from CAPME's Presentation_Compiler, run in your browser on the recorded payload. The Android app runs
                  a Kotlin port that produces the identical plan.
                </p>
              </div>
            )}
            {tab === "raw" && csp && <RawCsp csp={csp} used={used} />}
            {tab === "desk" && (
              <iframe key={deskKey} ref={frame} title="The real CAPME desk, on the recording" src={deskSrc} onLoad={onDeskLoad} />
            )}
          </div>
        </div>
      </main>

      <footer className="foot">
        <button type="button" onClick={() => { interact(); go(index - 1); }} disabled={index === 0}>← Back</button>
        <span>
          Chapter {index + 1} of {CHAPTERS.length} · arrow keys move, space plays · recorded 21 to 27 Nov 2026 from the GarageNote
          project
        </span>
        {index < CHAPTERS.length - 1 ? (
          <button type="button" className="primary" onClick={() => { interact(); go(index + 1); }}>Next →</button>
        ) : (
          <a className="primary" href="../garage/">See the app it built →</a>
        )}
      </footer>
      {note && <div className="toast" role="status">{note}</div>}
    </div>
  );
}

const root = document.getElementById("tour");
if (root) createRoot(root).render(<StrictMode><App /></StrictMode>);
