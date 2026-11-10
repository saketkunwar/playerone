import type { ReactElement } from "react";
import type { Component, RenderPlan } from "../compiler/compile";
import { ActionBarView, KpiCardView, NodeBadge, StatusPill } from "../components";

function view(c: Component, i: number, speaking: boolean): ReactElement | null {
  switch (c.kind) {
    case "STATUS_BADGE":
      return (
        <div key={i} className="hud-badge" style={{ position: "fixed", top: 8, right: 8 }}>
          <StatusPill label={c.label} colour={c.colour} />
        </div>
      );
    case "CAPTION":
      return <p key={i} className="hud-caption">{c.text}</p>;
    case "PRUNED_FLOW":
      return (
        <div key={i} className="pruned-flow" data-layout="LR">
          {c.graph.nodes.map((n) => (
            <NodeBadge key={n.id} id={n.id} label={n.label} epistemicType={n.epistemic_type} status={n.status} pulsing={speaking && n.id === c.pulseNodeId} />
          ))}
          {c.graph.edges.map((e) => (
            <span key={`${e.source}>${e.target}`} className="edge" data-kind={e.kind ?? "DEFAULT"}>
              {e.label ?? ""}
            </span>
          ))}
        </div>
      );
    case "KPI_CARDS":
      return (
        <div key={i} className="kpi-cards">
          {c.cards.map((card) => (
            <KpiCardView key={card.entityId} card={card} />
          ))}
        </div>
      );
    case "SOURCE_BADGE":
      return <span key={i} className="source-badge">{c.sourceTitle}</span>;
    case "ACTION_BAR":
      return <ActionBarView key={i} bar={c.bar} />;
    default:
      return null;
  }
}

/** `speaking`: the headline of this plan's CSP is being spoken, so its primary node pulses (Req 10.5). */
export function GlanceableDesktop({ plan, speaking = false }: { plan: RenderPlan; speaking?: boolean }): ReactElement {
  return (
    <div className="cell-glanceable-desktop" data-cell={plan.cell}>
      {plan.components.map((c, i) => view(c, i, speaking))}
    </div>
  );
}
