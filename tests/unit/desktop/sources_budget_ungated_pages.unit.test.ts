import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BudgetPage, SourcesPage, UngatedReview, budgetPercent, ungatedEntries } from "../../../src/desktop/src/projects";
import type { LedgerEntryView } from "../../../src/desktop/src/ledger/entries";

const entry = (id: string, status: LedgerEntryView["status"], reason: string | null): LedgerEntryView => ({
  entry_id: id, message_id: null, proposal_id: null, agent_session_id: "s", bluf_headline: `h-${id}`,
  status, defer_reason: reason, created_at: 1, resolved_at: null,
});

describe("SourcesPage", () => {
  it("lists skipped files with reasons", () => {
    const html = renderToStaticMarkup(createElement(SourcesPage, {
      projectName: "P", sources: [{ source_id: "a", title: "a.md", byte_length: 5 }],
      skipped: [{ path: "big.bin", reason: "exceeds 20 MiB" }],
    }));
    expect(html).toContain("a.md");
    expect(html).toContain("big.bin");
    expect(html).toContain("exceeds 20 MiB");
  });
});

describe("BudgetPage", () => {
  it("shows usage, limits, the overrun note and thresholds", () => {
    expect(budgetPercent(40, 50)).toBe(80);
    expect(budgetPercent(1, null)).toBeNull();
    const html = renderToStaticMarkup(createElement(BudgetPage, {
      projectName: "P",
      budgets: [
        { key: "kiro", label: "Kiro credits", used: 50, limit: 50 },
        { key: "muse", label: "Muse tokens", used: 10, limit: null },
      ],
    }));
    expect(html).toContain("50 of 50 (100%)");
    expect(html).toContain("10 of unlimited");
    expect(html).toContain("Exhausted");
    expect(html).toContain("can overrun");
  });
});

describe("UngatedReview", () => {
  it("shows only UNGATED_ACTION entries and a resolve button for open ones", () => {
    const entries = [entry("1", "PINNED_UNRESOLVED", "UNGATED_ACTION"), entry("2", "RESOLVED", "UNGATED_ACTION"), entry("3", "PINNED_UNRESOLVED", "USER_PIN")];
    expect(ungatedEntries(entries).map((e) => e.entry_id)).toEqual(["1", "2"]);
    const html = renderToStaticMarkup(createElement(UngatedReview, { entries, onResolve: () => undefined }));
    expect(html).toContain("1 unresolved");
    expect(html).toContain("h-1");
    expect(html).not.toContain("h-3");
    expect(html.match(/data-action="resolve"/g)).toHaveLength(1);
  });
});
