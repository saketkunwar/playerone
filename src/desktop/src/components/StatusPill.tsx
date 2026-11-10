import type { ReactElement } from "react";

export function StatusPill({ label, colour }: { label: string; colour: string }): ReactElement {
  return (
    <span className="status-pill" data-colour={colour} style={{ background: colour, color: "#fff", borderRadius: 12, padding: "2px 10px" }}>
      {label}
    </span>
  );
}
