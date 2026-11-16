import { describe, expect, it } from "vitest";
import {
  hasModelNarrative,
  parseReportDoc,
  parseUnseen,
  requestFor,
  sessionOfRef,
  toInstant,
} from "../../../src/desktop/src/views/reportApi";

describe("report page helpers", () => {
  it("takes the session from a link ref", () => {
    expect(sessionOfRef("abc:3")).toBe("abc");
    expect(sessionOfRef("abc:3:src/a.py")).toBe("abc");
    expect(sessionOfRef("abc")).toBe("abc");
  });

  it("reads a datetime-local value as UTC", () => {
    expect(toInstant("2026-01-02T03:04")).toBe("2026-01-02T03:04:00.000Z");
    expect(toInstant("")).toBeNull();
  });

  it("builds a request and rejects a bad range", () => {
    expect(requestFor("since_marker", "catch_up", "", "")).toEqual({ window: "since_marker", template_id: "catch_up" });
    expect(requestFor("range", "cost", "", "")).toBe("Pick a start and an end.");
    expect(requestFor("range", "cost", "2026-01-02T00:00", "2026-01-01T00:00")).toBe("The start must be before the end.");
    expect(requestFor("range", "cost", "2026-01-01T00:00", "2026-01-02T00:00")).toMatchObject({ window: "range" });
  });

  it("parses unseen counts defensively", () => {
    expect(parseUnseen({ counts: { turn: 2, bad: "x" }, open_items: 1 }).counts).toEqual({ turn: 2 });
    expect(parseUnseen(null).open_items).toBe(0);
  });

  it("flags model narratives", () => {
    const base = { report_id: "r", spec: { root: {} }, data: {} };
    expect(hasModelNarrative(parseReportDoc(base))).toBe(false);
    const withText = { ...base, data: { "narrative.x": { shape: "text", value: { markdown: "m", author: "MODEL" } } } };
    expect(hasModelNarrative(parseReportDoc(withText))).toBe(true);
    expect(() => parseReportDoc({})).toThrow();
  });
});
