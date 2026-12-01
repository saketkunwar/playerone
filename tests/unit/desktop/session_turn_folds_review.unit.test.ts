import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { TimelineView, groupByTurn } from "../../../src/desktop/src/agent/SessionView";
import { SessionReviewPanel, openUngatedBySession } from "../../../src/desktop/src/projects/UngatedReview";
import { StatusBadge } from "../../../src/desktop/src/projects/StatusBadge";
import type { LedgerEntryView } from "../../../src/desktop/src/ledger/entries";

const items = [
  { type: "Prompt", turn_id: "t1", text: "first prompt" },
  { type: "ToolCall", turn_id: "t1", title: "read a.py", status: "ok", output: "" },
  { type: "AgentText", turn_id: "t1", label: "Agent", text: "first answer" },
  { type: "Prompt", turn_id: "t2", text: "second prompt" },
  { type: "AgentText", turn_id: "t2", label: "Agent", text: "second answer" },
];

function entry(id: string, sid: string | null, status = "PINNED_UNRESOLVED", at = 1): LedgerEntryView {
  return {
    entry_id: id, message_id: null, proposal_id: null, agent_session_id: sid, bluf_headline: "Unapproved execute tool call",
    status: status as LedgerEntryView["status"], defer_reason: "UNGATED_ACTION", created_at: at, resolved_at: null,
  };
}

describe("turn folds", () => {
  it("groups timeline items by turn and keeps the prompt", () => {
    const g = groupByTurn(items);
    expect(g.map((x) => [x.turnId, x.prompt, x.items.length])).toEqual([["t1", "first prompt", 3], ["t2", "second prompt", 2]]);
  });

  it("opens only the latest turn at first and shows a header for every turn", () => {
    const html = renderToStaticMarkup(createElement(TimelineView, { items }));
    expect(html).toContain("Turn 1: first prompt");
    expect(html).toContain("Turn 2: second prompt");
    expect(html).not.toContain("first answer");
    expect(html).toContain("second answer");
    expect(html).toContain("Expand all");
  });
});

describe("review needed", () => {
  it("groups open ungated entries by session and skips resolved ones", () => {
    const m = openUngatedBySession([entry("a", "s1", "PINNED_UNRESOLVED", 2), entry("b", "s1", "PINNED_UNRESOLVED", 1), entry("c", "s1", "RESOLVED"), entry("d", null)]);
    expect([...m.keys()]).toEqual(["s1"]);
    expect(m.get("s1")?.map((e) => e.entry_id)).toEqual(["b", "a"]);
  });

  it("the session panel lists the commands and resolves every entry with one button", () => {
    const onResolve = vi.fn();
    const el = SessionReviewPanel({ entries: [entry("a", "s1"), entry("b", "s1")], commands: ["ls | wc -l"], onResolve });
    expect(el).not.toBeNull();
    const html = renderToStaticMarkup(el!);
    expect(html).toContain("Review needed");
    expect(html).toContain("ls | wc -l");
    expect(html).toContain("It is fine, carry on");
    const find = (n: unknown): { props: { onClick?: () => void; [k: string]: unknown } } | null => {
      if (n === null || typeof n !== "object") return null;
      const node = n as { props?: { children?: unknown; [k: string]: unknown } };
      if (node.props?.["data-action"] === "resolve-all") return node as never;
      const kids = node.props?.children;
      for (const k of Array.isArray(kids) ? kids : [kids]) {
        const hit = find(k);
        if (hit !== null) return hit;
      }
      return null;
    };
    find(el)?.props.onClick?.();
    expect(onResolve.mock.calls.map((c) => c[0])).toEqual(["a", "b"]);
  });

  it("the panel is empty when nothing is open", () => {
    expect(SessionReviewPanel({ entries: [], commands: [], onResolve: vi.fn() })).toBeNull();
  });

  it("the badge becomes a button only when a review is needed", () => {
    const html = renderToStaticMarkup(createElement(StatusBadge, { status: "IDLE", hold: 2, onReview: vi.fn() }));
    expect(html).toContain("<button");
    expect(html).toContain("Review needed: open");
    const plain = renderToStaticMarkup(createElement(StatusBadge, { status: "IDLE", hold: 0, onReview: vi.fn() }));
    expect(plain).not.toContain("<button");
  });
});

describe("folding view sections", () => {
  it("a long file list starts closed and shows its count; a short one starts open", async () => {
    const { FileListView } = await import("../../../src/desktop/src/views/components/FileListView");
    const spec = (n: number) => ({
      kind: "file_list", key: "files", props: { title: "Changed in the last turn", files: Array.from({ length: n }, (_, i) => ({ path: `f${String(i)}`, change: "ADDED" })) },
    });
    const long = renderToStaticMarkup(createElement(FileListView, { spec: spec(200) as never }));
    expect(long).toContain("<details");
    expect(long).not.toContain("open=\"\"");
    expect(long).toContain("(200)");
    const short = renderToStaticMarkup(createElement(FileListView, { spec: spec(3) as never }));
    expect(short).toContain("open=\"\"");
  });

  it("the undo prompt names each command", async () => {
    const { undoPrompt } = await import("../../../src/desktop/src/projects/UngatedReview");
    expect(undoPrompt(["ls | wc -l"])).toContain("- ls | wc -l");
  });
});
