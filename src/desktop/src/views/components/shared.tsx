import type { ReactNode } from "react";
import type { ViewAction, ViewComponentSpec } from "../types";

export type ViewActionHandler = (action: ViewAction) => void;

export interface ComponentProps {
  spec: ViewComponentSpec;
  onAction?: ViewActionHandler;
  renderChild?: (child: ViewComponentSpec) => ReactNode;
}

export const STATUS_COLOURS: Record<string, string> = {
  ok: "#2e7d32",
  warn: "#b26a00",
  fail: "#c62828",
  stale: "#6d6d6d",
  none: "#9e9e9e",
};

export const ACTION_LABELS: Record<ViewAction["kind"], string> = {
  OPEN_TURN: "Open turn",
  OPEN_SPAN: "Open source span",
  OPEN_DIFF: "Open diff",
  RUN_CHECK: "Run check",
  OPEN_LEDGER: "Open ledger entry",
  OPEN_CLAIM: "Open claim",
};

export function prop<T>(spec: ViewComponentSpec, name: string): T | undefined {
  return spec.props[name] as T | undefined;
}

export function Frame({ spec, children }: { spec: ViewComponentSpec; children: ReactNode }) {
  const title = prop<string>(spec, "title");
  return (
    <section data-view-kind={spec.kind} data-view-key={spec.key} style={{ margin: "8px 0" }}>
      {title ? <h3 style={{ margin: "0 0 4px" }}>{title}</h3> : null}
      {children}
      {prop<boolean>(spec, "truncated") ? <small>Showing a cut of the data.</small> : null}
    </section>
  );
}

export function ActionButton({ action, onAction }: { action?: ViewAction; onAction?: ViewActionHandler }) {
  if (!action || !onAction) return null;
  return (
    <button type="button" onClick={() => onAction(action)} style={{ marginLeft: 8 }}>
      {ACTION_LABELS[action.kind]}
    </button>
  );
}

/** Collapsed GLANCEABLE view: title and item count only. */
export function Collapsed({ spec }: { spec: ViewComponentSpec }) {
  return (
    <section data-view-kind={spec.kind} data-view-key={spec.key} data-collapsed="true">
      <strong>{prop<string>(spec, "title")}</strong> <span>({prop<number>(spec, "count")})</span>
    </section>
  );
}
