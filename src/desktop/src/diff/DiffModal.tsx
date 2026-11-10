import { useEffect, useMemo, useReducer } from "react";
import type { ReactElement } from "react";
import type { HitlProposal } from "../compiler/csp";
import type { SendFn } from "../wire/answers";
import { DiffConfirmController } from "./confirm";

export function DiffModalView(props: {
  proposal: HitlProposal;
  confirmEnabled: boolean;
  confirmed: boolean;
  onConfirm: () => void;
}): ReactElement {
  const show = (v: unknown): string => JSON.stringify(v, null, 2);
  const { proposal } = props;
  return (
    <div className="diff-modal" role="dialog" data-target={proposal.target_resource}>
      <p>{proposal.human_rationale}</p>
      <div className="diff-split">
        <pre className="diff-before">{show(proposal.state_before)}</pre>
        <pre className="diff-after">{show(proposal.state_after)}</pre>
      </div>
      <button
        type="button"
        data-action="confirm"
        disabled={!props.confirmEnabled}
        aria-disabled={!props.confirmEnabled}
        onClick={props.onConfirm}
      >
        {props.confirmed ? "Approved" : "Confirm"}
      </button>
    </div>
  );
}

/** Stateful modal: panes count as displayed while mounted; confirm enables after the delay. */
export function DiffModal(props: {
  proposal: HitlProposal;
  send: SendFn;
  now?: () => number;
  delayMs?: number;
}): ReactElement {
  const { proposal, send, now, delayMs } = props;
  const proposalId = proposal.proposal_id ?? null;
  const ctl = useMemo(
    () => new DiffConfirmController({ proposalId, send, ...(now ? { now } : {}), ...(delayMs !== undefined ? { delayMs } : {}) }),
    [proposalId, send, now, delayMs],
  );
  const [, bump] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    ctl.open();
    ctl.setPanesDisplayed(true);
    const remaining = ctl.remainingMs();
    const handle = setTimeout(() => {
      bump();
    }, remaining ?? 0);
    bump();
    return () => {
      clearTimeout(handle);
      ctl.setPanesDisplayed(false);
    };
  }, [ctl]);
  return (
    <DiffModalView
      proposal={proposal}
      confirmEnabled={ctl.confirmEnabled}
      confirmed={ctl.confirmed}
      onConfirm={() => {
        ctl.confirm();
        bump();
      }}
    />
  );
}
