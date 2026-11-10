import type { ReactElement } from "react";
import type { KpiCard } from "../compiler/compile";

export function KpiCardView({ card }: { card: KpiCard }): ReactElement {
  return (
    <section className="kpi-card" data-entity-id={card.entityId} data-anomalous={card.anomalous}>
      <h3>{card.label}</h3>
      <ul>
        {card.rows.map((r) => (
          <li key={r.attributeId} data-attribute-id={r.attributeId}>
            <span>{r.label}</span>: <strong>{r.value === null ? "n/a" : String(r.value)}</strong>
            {r.unit ? ` ${r.unit}` : ""}
            {r.delta === null ? null : <em className="delta">{` (${r.delta > 0 ? "+" : ""}${String(r.delta)})`}</em>}
          </li>
        ))}
      </ul>
    </section>
  );
}
