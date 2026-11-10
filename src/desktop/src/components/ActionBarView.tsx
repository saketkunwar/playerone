import type { ReactElement } from "react";
import type { ActionBar } from "../compiler/compile";

export function ActionBarView({ bar }: { bar: ActionBar }): ReactElement {
  return (
    <div className="action-bar" role="toolbar">
      {bar.approve ? (
        <button type="button" data-action="approve" data-key={bar.approve.key}>
          Approve (Space)
        </button>
      ) : null}
      <button type="button" data-action="pin" data-key={bar.pin.key}>
        Pin for Desk (P)
      </button>
    </div>
  );
}
