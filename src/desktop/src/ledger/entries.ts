// Continuity_Ledger view state on the desktop (Req 14.15, 22.8).

export type LedgerStatus = "PINNED_UNRESOLVED" | "RESOLVED" | "SUPERSEDED" | "DECLINED";
const STATUSES: readonly string[] = ["PINNED_UNRESOLVED", "RESOLVED", "SUPERSEDED", "DECLINED"];

export type DeferReason =
  | "USER_PIN"
  | "HIGH_CRITICAL_DEFERRED"
  | "APPROVAL_TIMEOUT"
  | "GATE_UNAVAILABLE"
  | "CALIBRATION_QUESTION"
  | "UNGATED_ACTION";

export interface LedgerEntryView {
  entry_id: string;
  message_id: string | null;
  proposal_id: string | null;
  /** Set for agent entries, whose message_id and csp_ref are null. */
  agent_session_id: string | null;
  bluf_headline: string;
  status: LedgerStatus;
  defer_reason: string | null;
  created_at: number;
  resolved_at: number | null;
}

const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

/** Validate a `ledger.update` entry object; null when malformed. */
export function parseLedgerEntry(raw: unknown): LedgerEntryView | null {
  if (typeof raw !== "object" || raw === null) return null;
  const r = raw as Record<string, unknown>;
  const entryId = str(r["entry_id"]);
  const status = str(r["status"]);
  if (entryId === null || status === null || !STATUSES.includes(status)) return null;
  const created = r["created_at"];
  const resolved = r["resolved_at"];
  return {
    entry_id: entryId,
    message_id: str(r["message_id"]),
    proposal_id: str(r["proposal_id"]),
    agent_session_id: str(r["agent_session_id"]),
    bluf_headline: str(r["bluf_headline"]) ?? "",
    status: status as LedgerStatus,
    defer_reason: str(r["defer_reason"]),
    created_at: typeof created === "number" ? created : 0,
    resolved_at: typeof resolved === "number" ? resolved : null,
  };
}

/**
 * Apply one `ledger.update` entry. Entries keep the order in which they were first received
 * (Req 22.8); an update for a known entry replaces it in place, so the hydrated order is stable.
 */
export function applyLedgerUpdate(list: readonly LedgerEntryView[], raw: unknown): LedgerEntryView[] {
  const entry = parseLedgerEntry(raw);
  if (entry === null) return [...list];
  const i = list.findIndex((e) => e.entry_id === entry.entry_id);
  if (i < 0) return [...list, entry];
  const next = [...list];
  next[i] = entry;
  return next;
}
