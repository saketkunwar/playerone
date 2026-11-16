import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  DoctorPage,
  MetricsPage,
  formatMetric,
  makeProjectApi,
  parseDoctor,
  parseMetrics,
} from "../../../src/desktop/src/projects";

describe("parseMetrics and MetricsPage", () => {
  const raw = {
    window: 100,
    backends: {
      KIRO_ACP: {
        turns: 2,
        metrics: {
          duration_ms: { count: 2, p50: 120, p95: 450.5 },
          presenter_ms: { count: 0, p50: null, p95: null },
        },
      },
    },
  };

  it("parses the backend answer and ignores malformed parts", () => {
    const m = parseMetrics(raw);
    expect(m.window).toBe(100);
    expect(m.backends).toHaveLength(1);
    expect(m.backends[0]?.metrics.duration_ms).toEqual({ count: 2, p50: 120, p95: 450.5 });
    expect(parseMetrics(null)).toEqual({ window: 100, backends: [] });
    expect(parseMetrics({ backends: { X: 5 } }).backends).toEqual([]);
  });

  it("formats values and shows p50 and p95 per backend", () => {
    expect(formatMetric(null, "ms")).toBe("none");
    expect(formatMetric(450.5, "ms")).toBe("450.50 ms");
    expect(formatMetric(3, "")).toBe("3");
    const html = renderToStaticMarkup(createElement(MetricsPage, { projectName: "P", metrics: parseMetrics(raw) }));
    expect(html).toContain("KIRO_ACP");
    expect(html).toContain("120 ms");
    expect(html).toContain("450.50 ms");
    expect(html).toContain("Presenter latency");
    expect(html).toContain("none");
  });

  it("says so when no turn exists", () => {
    const html = renderToStaticMarkup(createElement(MetricsPage, { projectName: "P", metrics: parseMetrics({}) }));
    expect(html).toContain("No turns recorded yet.");
  });
});

describe("parseDoctor and DoctorPage", () => {
  it("shows a fix hint only for a failed check", () => {
    const report = parseDoctor({
      checks: [
        { name: "Disk", status: "PASS", detail: "6 GiB free", fix: "" },
        { name: "Memory", status: "FAIL", detail: "1 GiB available", fix: "unload tev1" },
        { status: "PASS" },
      ],
    });
    expect(report.ok).toBe(false);
    expect(report.checks).toHaveLength(2);
    const html = renderToStaticMarkup(createElement(DoctorPage, { report }));
    expect(html).toContain("fix: unload tev1");
    expect(html).toContain("Some checks failed.");
    expect(html.match(/fix:/g)).toHaveLength(1);
    expect(parseDoctor({ checks: [{ name: "a", status: "PASS", detail: "" }] }).ok).toBe(true);
    expect(parseDoctor(undefined).ok).toBe(false);
  });
});

describe("the REST calls", () => {
  it("reads the metrics and the doctor with the bearer header", async () => {
    const calls: { url: string; headers: Record<string, string> }[] = [];
    const api = makeProjectApi(
      (url, init) => {
        calls.push({ url, headers: init.headers });
        const body = url.endsWith("/doctor")
          ? { ok: true, checks: [{ name: "Disk", status: "PASS", detail: "x", fix: "" }] }
          : { window: 100, backends: {} };
        return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
      },
      "cid",
      "tok",
    );
    expect((await api.getMetrics("p 1")).backends).toEqual([]);
    expect((await api.getDoctor()).ok).toBe(true);
    expect(calls.map((c) => c.url)).toEqual(["/api/projects/p%201/metrics", "/api/doctor"]);
    expect(calls[1]?.headers).toMatchObject({ Authorization: "Bearer tok" });
  });
});
