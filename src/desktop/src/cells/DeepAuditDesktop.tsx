import { useState } from "react";
import type { ReactElement } from "react";
import type { Component, RenderPlan } from "../compiler/compile";
import type { ComparativeMatrix, Derivation, ProvenanceSpan } from "../compiler/csp";
import { derivationColour } from "../compiler/registry";
import { NodeBadge, StatusPill } from "../components";
import type { VisualTopology } from "../pruner";

function Canvas({ topology, hidden }: { topology: VisualTopology; hidden: ReadonlySet<Derivation> }): ReactElement {
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const nodes = topology.nodes.filter((n) => !hidden.has(n.epistemic_type as Derivation));
  const ids = new Set(nodes.map((n) => n.id));
  return (
    <div className="canvas" data-layout="LR" data-zoom={zoom}>
      <button type="button" onClick={() => setZoom((z) => z * 1.25)}>Zoom in</button>
      <button type="button" onClick={() => setZoom((z) => z / 1.25)}>Zoom out</button>
      <button type="button" onClick={() => setPan((p) => ({ x: p.x - 40, y: p.y }))}>Pan</button>
      <div style={{ transform: `translate(${String(pan.x)}px, ${String(pan.y)}px) scale(${String(zoom)})` }}>
        {nodes.map((n) => (
          <NodeBadge key={n.id} id={n.id} label={n.label} epistemicType={n.epistemic_type} status={n.status} />
        ))}
        {topology.edges
          .filter((e) => ids.has(e.source) && ids.has(e.target))
          .map((e) => (
            <span key={`${e.source}>${e.target}`} className="edge">
              {`${e.source} → ${e.target} (${String(e.weight)})${e.label ? ` ${e.label}` : ""}`}
            </span>
          ))}
      </div>
    </div>
  );
}

function Matrix({ matrix }: { matrix: ComparativeMatrix }): ReactElement {
  const [sortBy, setSortBy] = useState<string | null>(null);
  const attrs = [...matrix.attributes].sort((a, b) => a.priority_rank - b.priority_rank);
  const cell = (e: string, a: string): string | number | null =>
    (matrix.cells ?? []).find((c) => c.entity_id === e && c.attribute_id === a)?.value ?? null;
  const rows = [...matrix.entities];
  if (sortBy !== null) {
    rows.sort((x, y) => {
      const a = cell(x.entity_id, sortBy);
      const b = cell(y.entity_id, sortBy);
      if (a === b) return 0;
      if (a === null) return 1;
      if (b === null) return -1;
      return a < b ? -1 : 1;
    });
  }
  return (
    <table className="matrix">
      <thead>
        <tr>
          <th>Entity</th>
          {attrs.map((a) => (
            <th key={a.attribute_id}>
              <button type="button" onClick={() => setSortBy(a.attribute_id)}>{a.label}</button>
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((e) => (
          <tr key={e.entity_id} data-anomalous={e.is_anomalous === true}>
            <td>{e.label}</td>
            {attrs.map((a) => {
              const v = cell(e.entity_id, a.attribute_id);
              return <td key={a.attribute_id}>{v === null ? "" : String(v)}</td>;
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Inspector({ spans }: { spans: ProvenanceSpan[] }): ReactElement {
  const [active, setActive] = useState<string | null>(null);
  const current = spans.find((s) => s.span_id === active);
  return (
    <div className="inspector">
      <ul>
        {spans.map((s) => (
          <li key={s.span_id} data-span-id={s.span_id} onMouseEnter={() => setActive(s.span_id)} onMouseLeave={() => setActive(null)}>
            {s.source_title}
          </li>
        ))}
      </ul>
      <pre className="verbatim" data-active={active ?? ""}>{current?.text ?? ""}</pre>
    </div>
  );
}

function Diff(props: { before: unknown; after: unknown }): ReactElement {
  const show = (v: unknown): string => JSON.stringify(v, null, 2);
  return (
    <div className="diff-split">
      <pre className="diff-before">{show(props.before)}</pre>
      <pre className="diff-after">{show(props.after)}</pre>
    </div>
  );
}

export function DeepAuditDesktop({ plan }: { plan: RenderPlan }): ReactElement {
  const [hidden, setHidden] = useState<ReadonlySet<Derivation>>(new Set());
  const toggle = (d: Derivation): void => {
    setHidden((h) => {
      const next = new Set(h);
      if (next.has(d)) next.delete(d);
      else next.add(d);
      return next;
    });
  };
  const view = (c: Component, i: number): ReactElement | null => {
    switch (c.kind) {
      case "TELEMETRY_HEADER":
        return (
          <header key={i} className="telemetry-header" data-colour={c.colour} style={{ borderBottom: `4px solid ${c.colour}` }}>
            <StatusPill label={(c.dominant ?? "SYSTEM ERROR").replace(/_/g, " ")} colour={c.colour} />
            {c.toggles.map((d) => (
              <label key={d} data-derivation={d}>
                <input type="checkbox" checked={!hidden.has(d)} onChange={() => toggle(d)} />
                <span style={{ color: derivationColour(d) }}>{d}</span>
              </label>
            ))}
          </header>
        );
      case "BLUF_BANNER":
        return <div key={i} className="bluf-banner" role="note">{c.text}</div>;
      case "CANVAS":
        return <Canvas key={i} topology={c.topology} hidden={hidden} />;
      case "MATRIX":
        return <Matrix key={i} matrix={c.matrix} />;
      case "INSPECTOR":
        return <Inspector key={i} spans={c.spans} />;
      case "DIFF_MODAL":
        return (
          <div key={i} className="diff-modal" role="dialog">
            <p>{c.proposal.human_rationale}</p>
            <Diff before={c.proposal.state_before} after={c.proposal.state_after} />
            {c.approve ? <button type="button" data-action="approve">Approve</button> : null}
          </div>
        );
      case "PIN_CONTROL":
        return <button key={i} type="button" data-action="pin">Pin for Desk</button>;
      default:
        return null;
    }
  };
  return <div className="cell-deep-audit-desktop" data-cell={plan.cell} data-muted="true">{plan.components.map(view)}</div>;
}
