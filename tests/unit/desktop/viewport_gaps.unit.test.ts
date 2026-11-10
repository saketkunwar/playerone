import { describe, expect, it } from "vitest";
import {
  defaultMargin, ensureTapTargets, isInThumbZone, orderCheckedNodes, overlayForLayout,
  resolveCamera, selectCheckedNodes, tapTargetViolations,
} from "../../../src/desktop/src/viewport";
import type { CheckedNode, ViewportUnresolvedEvent } from "../../../src/desktop/src/viewport";

const vp = { widthPx: 400, heightPx: 800, density: 1 };
const node = (id: string, y0: number, y1: number, extra: Partial<CheckedNode> = {}): CheckedNode => ({
  id, rect: { x: { start: 10, end: 50 }, y: { start: y0, end: y1 } }, ...extra,
});

describe("viewport gaps", () => {
  it("selects checked nodes", () => {
    const ns = [node("a", 0, 1, { status: "OK" }), node("b", 0, 1, { status: "CRITICAL" }),
      node("c", 0, 1, { epistemic_type: "CONFLICT_DETECTED" }), node("d", 0, 1)];
    expect(selectCheckedNodes(ns, ["d"]).map((n) => n.id)).toEqual(["b", "c", "d"]);
  });
  it("orders conflict, weight, id", () => {
    const ns = [node("z", 0, 1, { criticality_weight: 0.9 }), node("b", 0, 1, { criticality_weight: 0.5 }),
      node("a", 0, 1, { criticality_weight: 0.5 }), node("c", 0, 1, { status: "CONFLICT", criticality_weight: 0.1 })];
    expect(orderCheckedNodes(ns).map((n) => n.id)).toEqual(["c", "z", "a", "b"]);
  });
  it("chooses overlay per layout and default margin", () => {
    expect(overlayForLayout("DEEP_AUDIT_MOBILE", vp).anchor).toBe("BOTTOM");
    expect(overlayForLayout("DEEP_AUDIT_MOBILE", vp).rect.y.start).toBe(400);
    expect(overlayForLayout("GLANCEABLE_DESKTOP", vp).anchor).toBe("TOP");
    expect(defaultMargin("MOBILE_PORTRAIT_TOUCH")).toBe(8);
  });
  it("logs VIEWPORT_UNRESOLVED", () => {
    const o = overlayForLayout("DEEP_AUDIT_MOBILE", vp);
    const events: ViewportUnresolvedEvent[] = [];
    const tall = node("t", 100, 780, { status: "CRITICAL" });
    const r = resolveCamera([tall], [o], vp, 8, (e) => events.push(e));
    expect(r.unresolved).toEqual(["t"]);
    expect(events).toHaveLength(1);
    expect(events[0]?.unresolved).toEqual(["t"]);
  });
  it("checks thumb zone and leaves compliant targets alone", () => {
    const ok = { id: "approve", rect: { x: { start: 100, end: 200 }, y: { start: 500, end: 600 } } };
    const bad = { id: "pin", rect: { x: { start: 0, end: 30 }, y: { start: 0, end: 30 } } };
    expect(isInThumbZone(ok.rect, vp)).toBe(true);
    expect(tapTargetViolations([ok, bad], vp)).toEqual(["pin"]);
    const out = ensureTapTargets([ok, bad], vp);
    expect(out[0]).toBe(ok);
    expect(isInThumbZone(out[1]?.rect ?? bad.rect, vp)).toBe(true);
  });
});
