/** Vanilla tests for the View_Compiler (task 25.9; Req 26.5, 26.6, 26.8). */
import { describe, expect, it } from "vitest";
import { compileView, actionFor } from "../../../../src/desktop/src/views/compile";
import { formatNumber, formatTime } from "../../../../src/desktop/src/views/format";
import type { ViewData, ViewDocument, ViewNode, ViewComponentSpec } from "../../../../src/desktop/src/views/types";

const S = { tz: "UTC" };
function doc(root: ViewNode, data: Record<string, ViewData | null>): ViewDocument {
  return { spec: { schema_version: "1", template_id: "t1", root }, data, data_sha256: "x", computed_at: "2026-01-01T00:00:00Z" };
}
const leaf = (kind: string, bind: string | null, extra: Partial<ViewNode> = {}): ViewNode => ({ kind, key: "k", bind, ...extra });
const one = (n: ViewNode, d: Record<string, ViewData | null>, cell: "DEEP_AUDIT_DESKTOP" | "GLANCEABLE_DESKTOP" = "DEEP_AUDIT_DESKTOP") =>
  compileView(doc(n, d), cell, S).components[0] as ViewComponentSpec;

describe("compileView", () => {
  it("is deterministic and does not mutate input", () => {
    const d = doc(leaf("metric", "a.b"), { "a.b": { shape: "scalar", value: { value: 1234.5 } } });
    const before = JSON.stringify(d);
    expect(compileView(d, "DEEP_AUDIT_DESKTOP", S)).toEqual(compileView(d, "DEEP_AUDIT_DESKTOP", S));
    expect(JSON.stringify(d)).toBe(before);
  });

  it("returns plan header", () => {
    const p = compileView(doc(leaf("metric", "a.b"), {}), "DEEP_AUDIT_DESKTOP", S);
    expect(p.cell).toBe("DEEP_AUDIT_DESKTOP");
    expect(p.template_id).toBe("t1");
    expect(p.components).toHaveLength(1);
  });

  it("formats scalar via formatNumber", () => {
    const c = one(leaf("metric", "a.b"), { "a.b": { shape: "scalar", value: { value: 1234.567, unit: "ms", status: "ok" } } });
    expect(c.kind).toBe("metric");
    expect(c.props.value).toBe(formatNumber(1234.567));
    expect(c.props.unit).toBe("ms");
    expect(c.props.status).toBe("ok");
  });

  it("shows string scalar unchanged", () => {
    const c = one(leaf("metric", "a.b"), { "a.b": { shape: "scalar", value: { value: "hello" } } });
    expect(c.props.value).toBe("hello");
  });

  it("marks unresolved binding unavailable with the binding name, no value", () => {
    const c = one(leaf("metric", "a.missing", { title: "T" }), { "a.missing": null });
    expect(c.kind).toBe("unavailable");
    expect(c.props.bind).toBe("a.missing");
    expect(c.props).not.toHaveProperty("value");
  });

  it("treats absent binding key as unavailable", () => {
    const c = one(leaf("table", "x.y"), {});
    expect(c.kind).toBe("unavailable");
    expect(c.props.bind).toBe("x.y");
  });

  it("falls back to generic table for unknown kind", () => {
    const c = one(leaf("hologram", "a.b"), { "a.b": { shape: "metrics", value: { tiles: [{ label: "L", value: 3 }] } } });
    expect(c.kind).toBe("fallback");
    expect(c.props.rows).toEqual([{ cells: { name: "L", value: "3" } }]);
    expect(c.props.bind).toBe("a.b");
  });

  it("falls back when kind does not accept the shape", () => {
    const c = one(leaf("metric", "a.b"), { "a.b": { shape: "list", value: { items: [{ text: "i" }] } } });
    expect(c.kind).toBe("fallback");
  });

  it("falls back for table shape with unknown kind, keeping cell text", () => {
    const c = one(leaf("zzz", "a.b"), {
      "a.b": { shape: "table", value: { columns: [{ key: "n", label: "N", type: "number" }], rows: [{ cells: { n: 1500 } }] } },
    });
    expect(c.kind).toBe("fallback");
    expect((c.props.rows as { cells: Record<string, string> }[])[0].cells.n).toBe(formatNumber(1500));
  });

  it("compiles table with max_rows and formatted cells", () => {
    const rows = [1, 2, 3].map((n) => ({ cells: { n, t: "2026-01-01T10:00:00Z" } }));
    const c = one(leaf("table", "a.b", { props: { max_rows: 2 } }), {
      "a.b": { shape: "table", truncated: true, value: { columns: [{ key: "n", label: "N", type: "number" }, { key: "t", label: "T", type: "time" }], rows } },
    });
    expect(c.kind).toBe("table");
    const out = c.props.rows as { cells: Record<string, string> }[];
    expect(out).toHaveLength(2);
    expect(out[0].cells.t).toBe(formatTime("2026-01-01T10:00:00Z", "UTC"));
    expect(c.props.truncated).toBe(true);
  });

  it("applies time zone setting", () => {
    const mk = (tz: string) =>
      compileView(
        doc(leaf("timeline", "a.b"), { "a.b": { shape: "timeline", value: { items: [{ at: "2026-01-01T23:30:00Z", kind: "k", text: "x" }] } } }),
        "DEEP_AUDIT_DESKTOP",
        { tz },
      ).components[0].props.items as { at: string }[];
    expect(mk("UTC")[0].at).not.toBe(mk("Asia/Tokyo")[0].at);
  });

  it("limits timeline and metric tiles", () => {
    const items = Array.from({ length: 5 }, (_, i) => ({ at: "2026-01-01T00:00:00Z", kind: "k", text: `t${i}` }));
    const t = one(leaf("timeline", "a.b", { props: { max_items: 3 } }), { "a.b": { shape: "timeline", value: { items } } });
    expect(t.props.items).toHaveLength(3);
    const tiles = Array.from({ length: 4 }, (_, i) => ({ label: `l${i}`, value: i }));
    const m = one(leaf("metric_tiles", "a.b", { props: { max_tiles: 2 } }), { "a.b": { shape: "metrics", value: { tiles } } });
    expect(m.props.tiles).toHaveLength(2);
  });

  it("drops layout props not allowed for the kind", () => {
    const c = one(leaf("metric", "a.b", { props: { max_rows: 1, evil: "x" } }), { "a.b": { shape: "scalar", value: { value: 1 } } });
    expect(c.props).not.toHaveProperty("max_rows");
    expect(c.props).not.toHaveProperty("evil");
  });

  it("compiles series, list, file_changes, graph, text", () => {
    const series = one(leaf("bar_chart", "a.b"), { "a.b": { shape: "series", value: { x_kind: "category", points: [{ x: "a", y: 1.234 }] } } });
    expect(series.props.points).toEqual([{ x: "a", y: 1.234, yLabel: formatNumber(1.234) }]);
    const list = one(leaf("item_list", "a.b"), { "a.b": { shape: "list", value: { items: [{ text: "i", status: "warn" }] } } });
    expect(list.props.items).toEqual([{ text: "i", status: "warn" }]);
    const fc = one(leaf("file_list", "a.b"), { "a.b": { shape: "file_changes", value: { files: [{ path: "p", change: "ADDED", after_sha256: "h" }] } } });
    expect(fc.props.files).toEqual([{ path: "p", change: "ADDED", after: "h" }]);
    const g = one(leaf("graph", "a.b"), { "a.b": { shape: "graph", value: { nodes: [{ id: "1", label: "n" }], edges: [{ from: "1", to: "1" }] } } });
    expect(g.props.edges).toEqual([{ from: "1", to: "1" }]);
    const tx = one(leaf("text", "a.b"), { "a.b": { shape: "text", value: { markdown: "m", author: "AGENT" } } });
    expect(tx.props.authorLabel).toBe("Agent says (unverified)");
    const tc = one(leaf("text", "a.b"), { "a.b": { shape: "text", value: { markdown: "m", author: "CAPME" } } });
    expect(tc.props.authorLabel).toBe("CAPME");
  });

  it("compiles containers with children", () => {
    const root: ViewNode = { kind: "grid", key: "g", props: { columns: 2 }, children: [leaf("metric", "a.b", { key: "c1" }), leaf("metric", "a.c", { key: "c2" })] };
    const c = one(root, { "a.b": { shape: "scalar", value: { value: 1 } }, "a.c": null });
    expect(c.kind).toBe("grid");
    expect(c.props.columns).toBe(2);
    expect(c.children?.map((x) => x.kind)).toEqual(["metric", "unavailable"]);
  });

  it("collapses full-density components in GLANCEABLE_DESKTOP, not compact ones", () => {
    const d = { "a.b": { shape: "scalar", value: { value: 1 } } } as Record<string, ViewData>;
    const full = one(leaf("metric", "a.b"), d, "GLANCEABLE_DESKTOP");
    expect(full.props.collapsed).toBe(true);
    const compact = one(leaf("metric", "a.b", { density: "compact" }), d, "GLANCEABLE_DESKTOP");
    expect(compact.props.collapsed).toBeUndefined();
  });
});

describe("actions (Req 26.8)", () => {
  it("maps the four allowed refs", () => {
    expect(actionFor({ kind: "TURN", id: "1" })).toEqual({ kind: "OPEN_TURN", ref: "1" });
    expect(actionFor({ kind: "SPAN", id: "2" })).toEqual({ kind: "OPEN_SPAN", ref: "2" });
    expect(actionFor({ kind: "WORK_DIFF", id: "3" })).toEqual({ kind: "OPEN_DIFF", ref: "3" });
    expect(actionFor({ kind: "CHECK_RUN", id: "4" })).toEqual({ kind: "RUN_CHECK", ref: "4" });
  });
  it("gives no action for LEDGER or missing ref", () => {
    expect(actionFor({ kind: "LEDGER", id: "5" })).toBeUndefined();
    expect(actionFor(undefined)).toBeUndefined();
  });
  it("never emits approve, decline or pin", () => {
    const d: ViewData = {
      shape: "table",
      value: { columns: [{ key: "a", label: "A", type: "text" }], rows: ["TURN", "SPAN", "WORK_DIFF", "CHECK_RUN", "LEDGER"].map((k) => ({ cells: { a: "x" }, ref: { kind: k as "TURN", id: "i" } })) },
    };
    const json = JSON.stringify(one(leaf("table", "a.b"), { "a.b": d }));
    expect(json).not.toMatch(/APPROVE|DECLINE|PIN/);
  });
});
