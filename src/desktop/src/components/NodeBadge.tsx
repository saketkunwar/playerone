import type { ReactElement } from "react";
import { derivationColour } from "../compiler/registry";

export function NodeBadge(props: { id: string; label?: string; epistemicType: string; status: string; pulsing?: boolean }): ReactElement {
  const colour = derivationColour(props.epistemicType);
  return (
    <span className="node-badge" data-node-id={props.id} data-status={props.status} data-colour={colour} data-pulse={props.pulsing === true ? "true" : "false"} style={{ borderLeft: `6px solid ${colour}`, padding: "2px 8px", ...(props.pulsing === true ? { animation: "capme-pulse 0.8s ease-in-out infinite" } : {}) }}>
      {props.label ?? props.id}
    </span>
  );
}
