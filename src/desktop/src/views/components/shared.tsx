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

/**
 * A titled view section. With a title it folds open and closed at will (native details); `startOpen` sets
 * how it starts and `count` is shown next to the title so a closed section still says how much is in it.
 */
export function Frame({ spec, children, startOpen = true, count }: { spec: ViewComponentSpec; children: ReactNode; startOpen?: boolean; count?: number }) {
  const title = prop<string>(spec, "title");
  const cut = prop<boolean>(spec, "truncated") ? <small>Showing a cut of the data.</small> : null;
  if (!title) {
    return (
      <section data-view-kind={spec.kind} data-view-key={spec.key} style={{ margin: "8px 0" }}>
        {children}
        {cut}
      </section>
    );
  }
  return (
    <details className="view-fold" data-view-kind={spec.kind} data-view-key={spec.key} open={startOpen} style={{ margin: "8px 0" }}>
      <summary>
        <strong>{title}</strong>
        {count !== undefined ? <span className="fold-count"> ({String(count)}{prop<boolean>(spec, "truncated") ? "+" : ""})</span> : null}
      </summary>
      {children}
      {cut}
    </details>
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
