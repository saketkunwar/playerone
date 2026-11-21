import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ClaimPage, CspAudit, parseCsp } from "../../../src/desktop/src/audit";
import type { AuditApi } from "../../../src/desktop/src/audit";
import { compileView, hasModelNarrative, parseReportDoc, reportDocument, targetOfAction } from "../../../src/desktop/src/views";
import { ViewPlanView } from "../../../src/desktop/src/views/components";

const MID = "44444444-4444-4444-8444-444444444444";

const stored = {
  message_id: MID,
  audit_claims: [
    { statement: "The command pytest -q ran.", derivation: "DIRECT_EXTRACTION", cited_span_ids: ["s1"] },
    { statement: "The check passed.", derivation: "CONFLICT_DETECTED", cited_span_ids: ["s1"] },
  ],
  claims: [
    { statement: "The command pytest -q ran.", cited_span_ids: ["s1"] },
    { statement: "The check passed.", cited_span_ids: ["s1"] },
  ],
  spans: [{ span_id: "s1", source_id: "a".repeat(64), source_title: "report/p/x", start: 0, end: 20, text: "ran pytest -q (exit 1)" }],
};

const api: AuditApi = {
  index: () => Promise.reject(new Error("unused")),
  turn: () => Promise.reject(new Error("unused")),
  checkRun: () => Promise.reject(new Error("unused")),
  csp: () => Promise.resolve(parseCsp(stored)),
  bytes: () => Promise.resolve("ran pytest -q (exit 1)"),
  exportSession: () => Promise.reject(new Error("unused")),
  deleteSession: () => Promise.reject(new Error("unused")),
  download: () => Promise.reject(new Error("unused")),
};

describe("claims of a stored narrative", () => {
  it("keeps the derivation of each claim, in order", () => {
    const csp = parseCsp(stored);
    expect(csp.claims.map((c) => c.derivation)).toEqual(["DIRECT_EXTRACTION", "CONFLICT_DETECTED"]);
    expect(parseCsp({ claims: [{ statement: "x", cited_span_ids: [] }] }).claims[0]?.derivation).toBeNull();
  });

  it("marks the claim a link named and shows each derivation", () => {
    const html = renderToStaticMarkup(createElement(CspAudit, { csp: parseCsp(stored), api, focus: 1 }));
    expect(html).toContain('data-testid="audit-claim" data-target="true"');
    expect(html.match(/data-target="true"/g)).toHaveLength(1);
    expect(html).toContain("(CONFLICT_DETECTED)");
    expect(html).toContain("Span s1");
  });

  it("renders the claim page before its data arrives", () => {
    const html = renderToStaticMarkup(createElement(ClaimPage, { messageId: MID, index: 0, api, onBack: () => undefined }));
    expect(html).toContain("Claim 1");
    expect(html).toContain("Loading.");
  });
});

describe("a report with a checked narrative", () => {
  const item = (text: string, status: string, index: number): unknown => ({ text, status, ref: { kind: "CSP", id: `${MID}#${String(index)}` } });
  const list = (items: unknown[]): unknown => ({ shape: "list", truncated: false, value: { items } });
  const report = parseReportDoc({
    report_id: "r1",
    template_id: "catch_up",
    layout: "DEFAULT",
    spec: {
      schema_version: "1",
      template_id: "catch_up",
      root: {
        kind: "stack",
        key: "root",
        children: [
          {
            kind: "section",
            key: "narrative",
            title: "In words",
            children: [
              { kind: "item_list", key: "narrative_summary", title: "Check", bind: "narrative.summary" },
              { kind: "item_list", key: "narrative_verified", title: "Verified against the records", bind: "narrative.verified" },
              { kind: "item_list", key: "narrative_model_checked", title: "Supported by a model check (not calibrated)", bind: "narrative.model_checked" },
              { kind: "item_list", key: "narrative_contradicted", title: "Contradicted by the records", bind: "narrative.contradicted" },
            ],
          },
        ],
      },
    },
    data: {
      "narrative.summary": list([{ text: "Checked against stored records. 3 kept, 1 statement removed.", status: "ok" }, { text: "The model check was unavailable, so only statements verified by the records are shown.", status: "warn" }]),
      "narrative.verified": list([item("The command pytest -q ran.", "ok", 0)]),
      "narrative.model_checked": list([item("The user asked to fix the build.", "warn", 1)]),
      "narrative.contradicted": list([item("The check passed.", "fail", 2)]),
    },
  });
  const html = renderToStaticMarkup(
    createElement(ViewPlanView, { plan: compileView(reportDocument(report), "DEEP_AUDIT_DESKTOP", { tz: "UTC" }), onAction: () => undefined }),
  );

  it("shows the three groups under their labels, with the count of removed statements", () => {
    for (const text of [
      "Verified against the records",
      "Supported by a model check (not calibrated)",
      "Contradicted by the records",
      "Checked against stored records. 3 kept, 1 statement removed.",
      "The model check was unavailable",
      "The command pytest -q ran.",
    ]) {
      expect(html).toContain(text);
    }
  });

  it("links every claim to its place in the stored CSP", () => {
    expect(html.match(/Open claim/g)).toHaveLength(3);
    expect(targetOfAction({ kind: "OPEN_CLAIM", ref: `${MID}#2` })).toEqual({ kind: "claim", messageId: MID, index: 2 });
  });

  it("does not use the label of unverified model text", () => {
    expect(hasModelNarrative(report)).toBe(false);
  });
});
