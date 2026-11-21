import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  ReportApiError,
  ReportPage,
  isEmptyReport,
  parseReportDoc,
  safePlan,
  sanitizeNode,
} from "../../../src/desktop/src/views";
import type { ReportApi } from "../../../src/desktop/src/views";

const good = {
  report_id: "r1",
  project_id: "p1",
  template_id: "catch_up",
  window_start: "2026-01-01T00:00:00.000Z",
  window_end: "2026-01-02T00:00:00.000Z",
  layout: "DEFAULT",
  data_sha256: "x",
  created_at: "2026-01-02T00:00:00.000Z",
  spec: {
    schema_version: "1",
    template_id: "catch_up",
    root: {
      kind: "stack",
      key: "root",
      children: [{ kind: "section", key: "s", title: "S", children: [{ kind: "metric_tiles", key: "t", bind: "a.b" }] }],
    },
  },
  data: { "a.b": { shape: "metrics", truncated: false, value: { tiles: [{ label: "Turns", value: 2 }] } } },
};

describe("parseReportDoc", () => {
  it("accepts a well-formed report", () => {
    const doc = parseReportDoc(good);
    expect(doc.report_id).toBe("r1");
    expect(doc.data["a.b"]?.shape).toBe("metrics");
  });

  it("throws a ReportApiError when the layout is unreadable", () => {
    expect(() => parseReportDoc({ ...good, spec: { root: 5 } })).toThrow(ReportApiError);
    expect(() => parseReportDoc(null)).toThrow(ReportApiError);
  });

  it("turns a malformed data entry into an unavailable binding instead of throwing later", () => {
    const doc = parseReportDoc({
      ...good,
      data: { "a.b": { shape: "metrics", value: {} }, "c.d": { shape: "nope", value: {} }, "e.f": null },
    });
    expect(doc.data["a.b"]).toBeNull();
    expect(doc.data["c.d"]).toBeNull();
    const drawn = safePlan(doc, "UTC");
    expect("plan" in drawn).toBe(true);
  });

  it("fills a missing kind and key so the compiler can read the node", () => {
    expect(sanitizeNode({ children: [{}] })).toMatchObject({ kind: "stack", key: "root", children: [{ key: "root.0" }] });
  });

  it("drops children that are not nodes", () => {
    const node = sanitizeNode({ kind: "stack", key: "r", children: [7, null, { kind: "text", key: "t" }, "x"] });
    expect(node?.children?.map((c) => c.key)).toEqual(["t"]);
  });
});

describe("safePlan", () => {
  it("returns an error and does not throw when compiling fails", () => {
    const doc = parseReportDoc(good);
    // A spec the sanitizer cannot see through: force a throw in the compiler.
    const broken = { ...doc, spec: { ...doc.spec, root: null as never } };
    const drawn = safePlan(broken, "UTC");
    expect("error" in drawn).toBe(true);
  });
});

describe("isEmptyReport", () => {
  it("is true when the root has no sections", () => {
    const doc = parseReportDoc({ ...good, spec: { ...good.spec, root: { kind: "stack", key: "root", children: [] } } });
    expect(isEmptyReport(doc)).toBe(true);
    expect(isEmptyReport(parseReportDoc(good))).toBe(false);
  });
});

describe("ReportPage", () => {
  it("renders its controls before any report exists", () => {
    const api: ReportApi = {
      unseen: () => Promise.reject(new Error("unused")),
      generate: () => Promise.reject(new Error("unused")),
      list: () => Promise.resolve([]),
      open: () => Promise.reject(new Error("unused")),
      markSeen: () => Promise.resolve(),
    };
    const html = renderToStaticMarkup(
      createElement(ReportPage, { projectId: "p1", projectName: "Demo", api, onOpenTarget: () => undefined }),
    );
    expect(html).toContain("Catch-up report: Demo");
    expect(html).toContain("generate-report");
    expect(html).not.toContain("report-error");
  });
});
