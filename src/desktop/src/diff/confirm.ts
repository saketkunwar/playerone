// Confirm-delay controller for the side-by-side split diff modal (Req 22.6, 22.7).
import { diffApproval, type SendFn } from "../wire/answers";

/** Both panes must be displayed continuously this long before confirm is enabled (Req 22.6). */
export const CONFIRM_DELAY_MS = 2000;

export interface DiffConfirmOptions {
  proposalId: string | null;
  send: SendFn;
  now?: () => number;
  delayMs?: number;
}

export class DiffConfirmController {
  private openedAt: number;
  /** Start of the current continuous display of both panes, or null while not displayed. */
  private shownSince: number | null = null;
  private sent = false;
  private readonly now: () => number;
  private readonly delay: number;

  constructor(private readonly opts: DiffConfirmOptions) {
    this.now = opts.now ?? (() => Date.now());
    this.delay = opts.delayMs ?? CONFIRM_DELAY_MS;
    this.openedAt = this.now();
  }

  /** (Re)open the modal: restarts the delay (Req 22.6 "most recently opened"). Allows a new confirmation. */
  open(): void {
    this.openedAt = this.now();
    this.shownSince = null;
    this.sent = false;
  }

  /** Report whether both state_before and state_after panes are currently displayed. */
  setPanesDisplayed(displayed: boolean): void {
    if (displayed) {
      if (this.shownSince === null) this.shownSince = Math.max(this.now(), this.openedAt);
    } else {
      this.shownSince = null;
    }
  }

  /** Milliseconds until confirm becomes enabled; 0 when enabled, null when panes are not displayed. */
  remainingMs(): number | null {
    if (this.shownSince === null) return null;
    return Math.max(0, this.shownSince + this.delay - this.now());
  }

  get confirmEnabled(): boolean {
    return this.remainingMs() === 0 && !this.sent && this.opts.proposalId !== null;
  }

  get confirmed(): boolean {
    return this.sent;
  }

  /** Activate the confirm control. Returns true only for the single send; later calls send nothing. */
  confirm(): boolean {
    if (!this.confirmEnabled || this.opts.proposalId === null) return false;
    this.sent = true;
    void this.opts.send("hitl.answer", diffApproval(this.opts.proposalId)).catch(() => {
      /* journaled by the session; delivery retries on reconnect */
    });
    return true;
  }
}
