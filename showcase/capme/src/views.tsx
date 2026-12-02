// Draws a CSP the way CAPME's Presentation_Compiler lays it out. The compiler call is the real one
// (src/desktop/src/compiler/plan.ts, whose plan is identical to the Kotlin port in the Android app). Which
// components appear, their order, the pruned graph and every text come from the plan; only the drawing is styled
// for this page.
import { useState } from "react";
import type { ReactElement } from "react";
import { compile } from "@desk/compiler/plan";
import type { ComponentSpec, D4RenderPlan } from "@desk/compiler/plan";
import type { CspView, ProvenanceSpan } from "@desk/compiler/csp";
import type { RenderCell } from "@desk/compiler/registry";
import type { Cell } from "./chapters";

export type Device = "PHONE" | "DESK";

export interface RecordedCsp extends CspView {
  message_id: string;
  provenance_ledger: Array<ProvenanceSpan & { text?: string }>;
  audit_claims?: Array<{ statement: string; derivation: string; cited_span_ids: string[]; confidence?: number }>;
}

export function cellFor(cell: Cell, device: Device): RenderCell {
  const d = device === "PHONE" ? "MOBILE" : "DESKTOP";
  return `${cell}_${d}` as RenderCell;
}

export function planFor(csp: RecordedCsp, cell: Cell, device: Device): D4RenderPlan {
  const vp = device === "PHONE" ? { widthPx: 412, heightPx: 915, density: 2.6 } : { widthPx: 1440, heightPx: 900, density: 1 };
  return compile(csp, cellFor(cell, device), vp, { allowedSurfaces: ["TAP", "VOICE", "DESKTOP_DIFF"] });
}

/** The CSP fields a plan's components read, for highlighting in the raw view. */
export function fieldsUsed(plan: D4RenderPlan): string[] {
  const used = new Set<string>(["epistemic_summary"]);
  for (const c of plan.components) {
    const k = c.kind;
    if (/Banner|Subtitle|Callout|Caption|Executive/.test(k)) used.add("spoken_projection");
    if (/Pruned|Dag|Canvas/.test(k)) used.add("visual_topology");
    if (/Kpi|Matrix|Entity/.test(k)) used.add("comparative_matrix");
    if (/Source|Inspector/.test(k)) used.add("provenance_ledger");
    if (/Diff|Thumb|Pin|ActionBar/.test(k)) used.add("hitl_proposal");
    if (/Chips|Telemetry|Header/.test(k)) used.add("audit_claims");
  }
  if (plan.cell.startsWith("KINETIC")) used.add("spoken_projection");
  return [...used];
}

const COLOURS: Record<string, string> = { green: "#2fbf71", amber: "#f2a93b", red: "#ef5350", grey: "#8a94a6" };
const colour = (c: unknown): string => COLOURS[String(c)] ?? String(c ?? "#8a94a6");
const DERIV: Record<string, { label: string; c: string }> = {
  DIRECT_EXTRACTION: { label: "read from a source", c: "#2fbf71" },
  MULTI_HOP_INFERENCE: { label: "inferred", c: "#f2a93b" },
  SPECULATIVE_EXTRAPOLATION: { label: "speculative", c: "#ef8f3b" },
  CONFLICT_DETECTED: { label: "conflict", c: "#ef5350" },
};

function Graph({ props, vertical }: { props: Record<string, unknown>; vertical: boolean }): ReactElement {
  const graph = props.graph as { nodes: Array<{ id: string; label: string; status: string }>; edges: unknown[] } | undefined;
  const nodeColours = (props.nodeColours ?? {}) as Record<string, string>;
  const nodes = graph?.nodes ?? [];
  return (
    <div className={`v-graph ${vertical ? "td" : "lr"}`}>
      {nodes.map((n, i) => (
        <div key={n.id} className="v-node-wrap">
          <div className="v-node" style={{ borderColor: colour(nodeColours[n.id]) }}>
            <span className="dot" style={{ background: colour(nodeColours[n.id]) }} />
            {n.label}
          </div>
          {i < nodes.length - 1 && <span className="v-edge">{vertical ? "↓" : "→"}</span>}
        </div>
      ))}
    </div>
  );
}

/** "answer/<session>/5" reads better as "the agent's answer, turn 5". */
export function sourceName(title: string): string {
  const m = /^(answer|facts|prompt|record)\/[0-9a-f-]{36}\/(\d+)$/.exec(title);
  if (!m) return title;
  const what = { answer: "the agent's answer", facts: "the turn's facts", prompt: "your prompt", record: "the turn record" }[m[1] as "answer"];
  return `${what}, turn ${m[2] ?? ""}`;
}

function Spans({ csp }: { csp: RecordedCsp }): ReactElement {
  const [open, setOpen] = useState<string | null>(csp.provenance_ledger[0]?.span_id ?? null);
  const current = csp.provenance_ledger.find((s) => s.span_id === open);
  return (
    <div className="v-inspector">
      <div className="v-spans">
        {csp.provenance_ledger.map((s) => (
          <button key={s.span_id} type="button" className={open === s.span_id ? "on" : ""} onClick={() => setOpen(s.span_id)}>
            <b>{s.span_id}</b> {sourceName(s.source_title)}
          </button>
        ))}
      </div>
      <pre className="v-bytes">
        <small>
          {current ? `${sourceName(current.source_title)} · bytes ${String(current.byte_start)} to ${String(current.byte_end)}` : ""}
        </small>
        {"\n"}
        {current?.text ?? "Pick a source."}
      </pre>
    </div>
  );
}

function Claims({ csp, compact }: { csp: RecordedCsp; compact: boolean }): ReactElement {
  return (
    <ul className={`v-claims ${compact ? "compact" : ""}`}>
      {(csp.audit_claims ?? []).map((c, i) => {
        const d = DERIV[c.derivation] ?? { label: c.derivation, c: "#8a94a6" };
        return (
          <li key={i} style={{ borderLeftColor: d.c }}>
            <span>{c.statement}</span>
            <em style={{ color: d.c }}>
              {d.label}
              {c.cited_span_ids.length > 0 ? ` · cites ${c.cited_span_ids.join(", ")}` : " · cites no source"}
            </em>
          </li>
        );
      })}
    </ul>
  );
}

function Part({ c, csp, device }: { c: ComponentSpec; csp: RecordedCsp; device: Device }): ReactElement | null {
  const p = c.props;
  switch (c.kind) {
    case "BannerPill":
    case "HudStatusBadge":
      return (
        <div className="v-pill" style={{ color: colour(p.colour), borderColor: colour(p.colour) }}>
          <span className="dot" style={{ background: colour(p.colour) }} />
          {String(p.label)}
        </div>
      );
    case "SubtitleBar":
    case "HudCaption":
      return <p className="v-headline">{String(p.text)}</p>;
    case "CalloutBox":
    case "ExecutiveBanner":
      return <p className="v-headline big">{String(p.text)}</p>;
    case "TelemetryHeader":
      return (
        <div className="v-telemetry" style={{ borderColor: colour(p.colour) }}>
          <div className="v-pill" style={{ color: colour(p.colour), borderColor: colour(p.colour) }}>
            <span className="dot" style={{ background: colour(p.colour) }} />
            {csp.epistemic_summary.has_unresolved_conflict ? "CONFLICT" : String(p.dominant ?? "").replace(/_/g, " ")}
          </div>
          <span className="muted">Claims by how they are known</span>
        </div>
      );
    case "HeaderSummaryBar":
      return (
        <div className="v-telemetry">
          <span className="muted">{csp.epistemic_summary.has_unresolved_conflict ? "Conflict found" : "Summary"}</span>
        </div>
      );
    case "PrunedStackTD":
    case "PrunedFlowLR":
      return <Graph props={p} vertical={c.kind === "PrunedStackTD"} />;
    case "InteractiveCanvasLR":
    case "FoldedDagTD": {
      const nodes = csp.visual_topology?.nodes ?? [];
      const shown = c.kind === "FoldedDagTD" ? ((p.nodes as Array<{ id: string }> | undefined) ?? []).map((x) => x.id) : nodes.map((n) => n.id);
      const graph = { nodes: nodes.filter((n) => shown.includes(n.id)), edges: [] };
      const colours = Object.fromEntries(nodes.map((n) => [n.id, n.epistemic_type === "CONFLICT_DETECTED" ? "red" : "green"]));
      return (
        <>
          <Graph props={{ graph, nodeColours: colours }} vertical={c.kind === "FoldedDagTD"} />
          {p.nominalPill ? <span className="v-chip">{String(p.nominalPill)}</span> : null}
        </>
      );
    }
    case "SourceCountBadge":
    case "SourceTitleBadge":
      return <span className="v-chip ok">{String(p.text)}</span>;
    case "EpistemicChips":
      return <Claims csp={csp} compact />;
    case "SplitInspector":
      return (
        <>
          <Claims csp={csp} compact={false} />
          <Spans csp={csp} />
        </>
      );
    case "ThumbDock":
    case "HudActionBar":
      return (
        <div className="v-dock">
          {((p.controls as string[] | undefined) ?? ["Approve"]).map((x) => (
            <span key={x} className="v-btn">{x.replace(/([a-z])([A-Z])/g, "$1 $2")}</span>
          ))}
          {p.voicePrompt ? <small>{String(p.voicePrompt)}</small> : null}
        </div>
      );
    case "InlineDiffCard":
    case "SplitDiffModal":
      return <div className="v-diff">{String(p.rationale ?? "")}</div>;
    case "PinForDesk":
      return <span className="v-chip">{device === "PHONE" ? "Pinned for the desk" : "Pin"}</span>;
    case "HeroKpiCard":
    case "DualKpiDeltaCards":
    case "SortableMatrix":
    case "EntityDeck":
      return <span className="v-chip">{c.kind}</span>;
    default:
      return null;
  }
}

export function Kinetic({ csp }: { csp: RecordedCsp }): ReactElement {
  return (
    <div className="v-kinetic">
      <div className="wave" aria-hidden="true">
        {Array.from({ length: 18 }, (_, i) => (
          <i key={i} style={{ animationDelay: `${String((i % 6) * 0.11)}s` }} />
        ))}
      </div>
      <p className="muted">No screen to read. CAPME speaks (here, in your browser’s voice):</p>
      <p className="v-headline big">“{csp.spoken_projection.bluf_headline}”</p>
      {csp.spoken_projection.voice_options_prompt ? <p className="v-headline">“{csp.spoken_projection.voice_options_prompt}”</p> : null}
    </div>
  );
}

export function PlanView({ csp, cell, device }: { csp: RecordedCsp; cell: Cell; device: Device }): ReactElement {
  if (cell === "KINETIC") return <Kinetic csp={csp} />;
  const plan = planFor(csp, cell, device);
  return (
    <div className={`v-plan dev-${device.toLowerCase()} cell-${cell.toLowerCase()}`} data-cell={plan.cell}>
      {plan.components.map((c) => (
        <Part key={c.key} c={c} csp={csp} device={device} />
      ))}
    </div>
  );
}
