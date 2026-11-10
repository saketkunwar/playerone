import fc from "fast-check";
import { describe, expect, it } from "vitest";
import { ALL_ALLEN_RELATIONS, allenRelation, compose, composeRelation } from "@desktop/allen";
import type { Interval } from "@desktop/allen";
import {
  DEFAULT_MARGIN, MIN_TAP_TARGET, defaultMargin, ensureTapTargets, isInThumbZone, isOccluded, overlayForLayout,
  placeTapTargets, resolveCamera, selectCheckedNodes, tapTargetViolations, thumbZone,
} from "@desktop/viewport";
import type { CheckedNode, Overlay, Rect, Viewport } from "@desktop/viewport";

const iv = (start: number, end: number): Interval => ({ start, end });
const rect = (x0: number, x1: number, y0: number, y1: number): Rect => ({ x: iv(x0, x1), y: iv(y0, y1) });
const vp: Viewport = { widthPx: 400, heightPx: 800, density: 1 };
const sheet: Overlay = { rect: rect(0, 400, 400, 800), anchor: "BOTTOM" };
const badge: Overlay = { rect: rect(0, 400, 0, 50), anchor: "TOP" };
const cn = (id: string, r: Rect): CheckedNode => ({ id, rect: r });

describe("Allen relations", () => {
  const cases: Array<[Interval, Interval, string]> = [
    [iv(0, 1), iv(2, 3), "<"], [iv(2, 3), iv(0, 1), ">"], [iv(0, 2), iv(2, 4), "m"], [iv(2, 4), iv(0, 2), "mi"],
    [iv(0, 3), iv(2, 5), "o"], [iv(2, 5), iv(0, 3), "oi"], [iv(0, 2), iv(0, 5), "s"], [iv(0, 5), iv(0, 2), "si"],
    [iv(2, 3), iv(0, 5), "d"], [iv(0, 5), iv(2, 3), "di"], [iv(3, 5), iv(0, 5), "f"], [iv(0, 5), iv(3, 5), "fi"],
    [iv(1, 4), iv(1, 4), "="],
  ];
  it.each(cases)("%j vs %j is %s", (a, b, r) => expect(allenRelation(a, b)).toBe(r));
  it("composition: < o < = <", () => expect(composeRelation("<", "<")).toEqual(["<"]));
  it("composition: = is the identity", () => {
    for (const r of ALL_ALLEN_RELATIONS) expect(composeRelation("=", r)).toEqual([r]);
  });
  it("compose of sets is the union", () => {
    expect(compose(["<", "="], ["<"])).toEqual(["<"]);
    expect(compose([], ["<"])).toEqual([]);
  });
});

describe("Req 8.1/8.2 occlusion", () => {
  it("overlapping rectangles are occluded", () => expect(isOccluded(rect(10, 50, 350, 450), sheet.rect)).toBe(true));
  it("node fully above overlay (y '<') is not occluded", () => expect(isOccluded(rect(10, 50, 100, 300), sheet.rect)).toBe(false));
  it("node touching overlay top edge (y 'm') is not occluded", () => expect(isOccluded(rect(10, 50, 300, 400), sheet.rect)).toBe(false));
  it("node touching on the bottom edge (y 'mi') is not occluded", () => expect(isOccluded(rect(10, 50, 50, 100), badge.rect)).toBe(false));
  it("disjoint on x only is not occluded", () => {
    expect(isOccluded(rect(0, 10, 0, 100), rect(20, 30, 0, 100))).toBe(false);
    expect(isOccluded(rect(0, 20, 0, 100), rect(20, 30, 0, 100))).toBe(false);
    expect(isOccluded(rect(40, 50, 0, 100), rect(20, 30, 0, 100))).toBe(false);
  });
  it("containment either way is occluded", () => {
    expect(isOccluded(rect(10, 20, 410, 420), sheet.rect)).toBe(true);
    expect(isOccluded(rect(-10, 500, 300, 900), sheet.rect)).toBe(true);
  });
  it("identical rectangles are occluded", () => expect(isOccluded(sheet.rect, sheet.rect)).toBe(true));
  it("property: equals 'neither axis relation is disjoint'", () => {
    const arbIv = fc.tuple(fc.integer({ min: 0, max: 20 }), fc.integer({ min: 1, max: 10 })).map(([s, l]) => iv(s, s + l));
    fc.assert(fc.property(arbIv, arbIv, arbIv, arbIv, (nx, ny, ox, oy) => {
      const dis = (r: string) => ["<", ">", "m", "mi"].includes(r);
      expect(isOccluded({ x: nx, y: ny }, { x: ox, y: oy })).toBe(!(dis(allenRelation(nx, ox)) || dis(allenRelation(ny, oy))));
    }), { numRuns: 300 });
  });
});

describe("Req 8.4 bottom-anchored camera", () => {
  it("no translation when nothing is occluded", () => {
    expect(resolveCamera([cn("a", rect(10, 50, 100, 200))], [sheet], vp, 8)).toEqual({ dy: 0, unresolved: [] });
  });
  it("moves content up by bottom - overlayTop + margin", () => {
    // node bottom 450, overlay top 400, margin 8 => content moves up by 58
    const r = resolveCamera([cn("a", rect(10, 50, 350, 450))], [sheet], vp, 8);
    expect(r).toEqual({ dy: -58, unresolved: [] });
  });
  it("margin is honoured (desktop 8px, custom values too)", () => {
    expect(resolveCamera([cn("a", rect(10, 50, 350, 450))], [sheet], vp, 0).dy).toBe(-50);
    expect(resolveCamera([cn("a", rect(10, 50, 350, 450))], [sheet], vp, 20).dy).toBe(-70);
  });
});

describe("Req 8.5 top-anchored camera", () => {
  it("moves content down by overlayBottom - nodeTop + margin", () => {
    // overlay bottom 50, node top 20, margin 8 => down by 38
    const r = resolveCamera([cn("a", rect(10, 50, 20, 100))], [badge], vp, 8);
    expect(r).toEqual({ dy: 38, unresolved: [] });
  });
});

describe("Req 8.6 unresolved handling", () => {
  it("clears the viewport boundary: shifting off-screen does not count as cleared", () => {
    // Node at top of viewport under the badge; moving down by 58 is fine.
    const ok = resolveCamera([cn("a", rect(10, 50, 0, 100))], [badge], vp, 8);
    expect(ok.unresolved).toEqual([]);
    expect(ok.dy).toBe(58);
  });
  it("reports unresolved nodes when no translation clears all", () => {
    // Two nodes pinned above and below the sheet that cannot both be cleared in a short viewport.
    const small: Viewport = { widthPx: 400, heightPx: 600, density: 1 };
    const o1: Overlay = { rect: rect(0, 400, 300, 600), anchor: "BOTTOM" };
    const o2: Overlay = { rect: rect(0, 400, 0, 100), anchor: "TOP" };
    const nodes = [cn("high", rect(10, 50, 50, 150)), cn("low", rect(10, 50, 250, 350))];
    const r = resolveCamera(nodes, [o1, o2], small, 8);
    expect(r.unresolved.length).toBeGreaterThan(0);
    // every id in unresolved is a checked node id
    expect(r.unresolved.every((id) => ["high", "low"].includes(id))).toBe(true);
  });
  describe("ordering: CONFLICT first, then descending criticality_weight, then ascending id", () => {
    const small: Viewport = { widthPx: 400, heightPx: 600, density: 1 };
    const o1: Overlay = { rect: rect(0, 400, 300, 600), anchor: "BOTTOM" };
    const o2: Overlay = { rect: rect(0, 400, 0, 100), anchor: "TOP" };
    // "top" can only be cleared by moving down, "bottom" only by moving up; never both.
    const top = (extra: Partial<CheckedNode>): CheckedNode => ({ id: "top", rect: rect(10, 50, 50, 150), ...extra });
    const bottom = (extra: Partial<CheckedNode>): CheckedNode => ({ id: "bottom", rect: rect(10, 50, 250, 350), ...extra });
    const both = (a: CheckedNode, b: CheckedNode) => [resolveCamera([a, b], [o1, o2], small, 8), resolveCamera([b, a], [o1, o2], small, 8)];

    it("higher criticality_weight is cleared first, whatever the caller order", () => {
      for (const r of both(top({ criticality_weight: 9 }), bottom({ criticality_weight: 1 }))) expect(r.unresolved).toEqual(["bottom"]);
      for (const r of both(top({ criticality_weight: 1 }), bottom({ criticality_weight: 9 }))) expect(r.unresolved).toEqual(["top"]);
    });
    it("a CONFLICT node goes before a heavier non-conflict node", () => {
      for (const r of both(top({ criticality_weight: 1, status: "CONFLICT" }), bottom({ criticality_weight: 9, status: "CRITICAL" })))
        expect(r.unresolved).toEqual(["bottom"]);
      for (const r of both(top({ criticality_weight: 9, status: "CRITICAL" }), bottom({ criticality_weight: 1, epistemic_type: "CONFLICT_DETECTED" })))
        expect(r.unresolved).toEqual(["top"]);
    });
    it("equal weights: ascending id decides", () => {
      const a = { id: "a", rect: rect(10, 50, 50, 150), criticality_weight: 3 };
      const b = { id: "b", rect: rect(10, 50, 250, 350), criticality_weight: 3 };
      for (const r of [resolveCamera([a, b], [o1, o2], small, 8), resolveCamera([b, a], [o1, o2], small, 8)]) expect(r.unresolved).toEqual(["b"]);
      const a2 = { ...b, id: "a" };
      const b2 = { ...a, id: "b" };
      for (const r of [resolveCamera([a2, b2], [o1, o2], small, 8), resolveCamera([b2, a2], [o1, o2], small, 8)]) expect(r.unresolved).toEqual(["b"]);
    });
    it("the result does not depend on the order the caller passes", () => {
      const x = top({ criticality_weight: 5 });
      const y = bottom({ criticality_weight: 2 });
      const [r1, r2] = both(x, y);
      expect(r1).toEqual(r2);
    });
  });
  describe("VIEWPORT_UNRESOLVED log event", () => {
    const small: Viewport = { widthPx: 400, heightPx: 600, density: 1 };
    const o1: Overlay = { rect: rect(0, 400, 300, 600), anchor: "BOTTOM" };
    const o2: Overlay = { rect: rect(0, 400, 0, 100), anchor: "TOP" };
    const high = { id: "high", rect: rect(10, 50, 50, 150), criticality_weight: 9 };
    const low = { id: "low", rect: rect(10, 50, 250, 350), criticality_weight: 1 };
    it("is emitted once, listing the still-occluded nodes", () => {
      const events: any[] = [];
      const r = resolveCamera([high, low], [o1, o2], small, 8, (e) => events.push(e));
      expect(events).toHaveLength(1);
      expect(events[0].event).toBe("VIEWPORT_UNRESOLVED");
      expect(events[0].unresolved).toEqual(r.unresolved);
      expect(events[0].unresolved).toEqual(["low"]);
    });
    it("is not emitted when every node is cleared", () => {
      const events: any[] = [];
      resolveCamera([cn("a", rect(10, 50, 350, 450))], [sheet], vp, 8, (e) => events.push(e));
      resolveCamera([], [sheet], vp, 8, (e) => events.push(e));
      expect(events).toEqual([]);
    });
    it("a missing sink is allowed", () => {
      expect(() => resolveCamera([high, low], [o1, o2], small, 8)).not.toThrow();
    });
  });
  it("empty checked list returns dy 0", () => {
    expect(resolveCamera([], [sheet], vp, 8)).toEqual({ dy: 0, unresolved: [] });
  });
  it("no overlays returns dy 0", () => {
    expect(resolveCamera([cn("a", rect(0, 10, 0, 10))], [], vp, 8)).toEqual({ dy: 0, unresolved: [] });
  });
  it("property: result either clears everything inside the viewport or lists exactly the uncleared nodes", () => {
    const arbNode = fc.record({
      x0: fc.integer({ min: 0, max: 300 }), w: fc.integer({ min: 10, max: 80 }),
      y0: fc.integer({ min: 0, max: 600 }), h: fc.integer({ min: 10, max: 80 }),
    });
    fc.assert(fc.property(fc.array(arbNode, { minLength: 1, maxLength: 6 }), (ns) => {
      const checked = ns.map((n, i) => cn(`n${i}`, rect(n.x0, n.x0 + n.w, n.y0, n.y0 + n.h)));
      const r = resolveCamera(checked, [sheet, badge], vp, 8);
      const stillBad = checked.filter((n) => {
        const s = rect(n.rect.x.start, n.rect.x.end, n.rect.y.start + r.dy, n.rect.y.end + r.dy);
        const inside = s.y.start >= 0 && s.y.end <= vp.heightPx && s.x.start >= 0 && s.x.end <= vp.widthPx;
        return !inside || isOccluded(s, sheet.rect) || isOccluded(s, badge.rect);
      }).map((n) => n.id);
      expect([...r.unresolved].sort()).toEqual(stillBad.sort());
    }), { numRuns: 300 });
  });
});

describe("Req 8.7-8.9 thumb zone and tap targets", () => {
  const phone: Viewport = { widthPx: 400, heightPx: 800, density: 2.75 };
  const zoneOk = (r: Rect, v: Viewport) =>
    r.x.start >= 0.05 * v.widthPx && r.x.end <= 0.95 * v.widthPx && r.y.start >= 0.45 * v.heightPx && r.y.end <= 0.95 * v.heightPx;

  it("leaves an already compliant target untouched", () => {
    const t = { id: "approve", rect: rect(100, 200, 500, 600) };
    expect(placeTapTargets([t], phone)).toEqual([t]);
  });
  it("moves a target from the top of the screen into the zone", () => {
    const [p] = placeTapTargets([{ id: "approve", rect: rect(100, 200, 10, 110) }], phone);
    expect(zoneOk(p!.rect, phone)).toBe(true);
  });
  it("moves a target hanging off the right/bottom edge into the zone", () => {
    const [p] = placeTapTargets([{ id: "pin", rect: rect(380, 480, 750, 850) }], phone);
    expect(zoneOk(p!.rect, phone)).toBe(true);
  });
  it("moves a target hanging off the left edge into the zone", () => {
    const [p] = placeTapTargets([{ id: "pin", rect: rect(-50, 50, 500, 600) }], phone);
    expect(zoneOk(p!.rect, phone)).toBe(true);
  });
  it("grows a too-small target to at least 64", () => {
    const [p] = placeTapTargets([{ id: "approve", rect: rect(100, 120, 500, 510) }], phone);
    expect(p!.rect.x.end - p!.rect.x.start).toBeGreaterThanOrEqual(MIN_TAP_TARGET);
    expect(p!.rect.y.end - p!.rect.y.start).toBeGreaterThanOrEqual(MIN_TAP_TARGET);
    expect(zoneOk(p!.rect, phone)).toBe(true);
  });
  it("keeps a bigger-than-64 target's size", () => {
    const [p] = placeTapTargets([{ id: "approve", rect: rect(100, 250, 10, 130) }], phone);
    expect(p!.rect.x.end - p!.rect.x.start).toBe(150);
    expect(p!.rect.y.end - p!.rect.y.start).toBe(120);
  });
  it("preserves ids and order, returns one result per target", () => {
    const out = placeTapTargets([{ id: "approve", rect: rect(0, 10, 0, 10) }, { id: "pin", rect: rect(0, 10, 0, 10) }], phone);
    expect(out.map((t) => t.id)).toEqual(["approve", "pin"]);
  });
  it("does not mutate its input", () => {
    const t = { id: "approve", rect: rect(0, 10, 0, 10) };
    const copy = JSON.stringify(t);
    placeTapTargets([t], phone);
    expect(JSON.stringify(t)).toBe(copy);
  });
  it("property: any tap target lands inside the zone and is >= 64", () => {
    const arbV = fc.record({ widthPx: fc.integer({ min: 320, max: 900 }), heightPx: fc.integer({ min: 560, max: 2000 }), density: fc.constant(2) });
    const arbT = fc.record({
      x0: fc.integer({ min: -200, max: 1000 }), w: fc.integer({ min: 1, max: 200 }),
      y0: fc.integer({ min: -200, max: 2100 }), h: fc.integer({ min: 1, max: 200 }),
    });
    fc.assert(fc.property(arbV, fc.array(arbT, { minLength: 1, maxLength: 3 }), (v, ts) => {
      const out = placeTapTargets(ts.map((t, i) => ({ id: `t${i}`, rect: rect(t.x0, t.x0 + t.w, t.y0, t.y0 + t.h) })), v);
      for (const p of out) {
        expect(zoneOk(p.rect, v)).toBe(true);
        expect(p.rect.x.end - p.rect.x.start).toBeGreaterThanOrEqual(MIN_TAP_TARGET);
        expect(p.rect.y.end - p.rect.y.start).toBeGreaterThanOrEqual(MIN_TAP_TARGET);
      }
    }), { numRuns: 300 });
  });
});

describe("Req 8.1 selectCheckedNodes", () => {
  const nodes: CheckedNode[] = [
    { id: "crit", rect: rect(0, 1, 0, 1), status: "CRITICAL" },
    { id: "conf", rect: rect(0, 1, 0, 1), status: "CONFLICT" },
    { id: "cd", rect: rect(0, 1, 0, 1), epistemic_type: "CONFLICT_DETECTED" },
    { id: "pulsed", rect: rect(0, 1, 0, 1), status: "OK" },
    { id: "plain", rect: rect(0, 1, 0, 1), status: "OK", epistemic_type: "VERIFIED" },
    { id: "bare", rect: rect(0, 1, 0, 1) },
  ];
  const ids = (xs: CheckedNode[]) => xs.map((n) => n.id).sort();
  it("selects CRITICAL, CONFLICT, CONFLICT_DETECTED and pulsed nodes only", () => {
    expect(ids(selectCheckedNodes(nodes, new Set(["pulsed"])))).toEqual(["cd", "conf", "crit", "pulsed"]);
  });
  it("without pulsed nodes, the pulsed one is excluded", () => {
    expect(ids(selectCheckedNodes(nodes, new Set()))).toEqual(["cd", "conf", "crit"]);
  });
  it("ignores pulsed ids that match no node", () => {
    expect(ids(selectCheckedNodes(nodes, new Set(["ghost"])))).toEqual(["cd", "conf", "crit"]);
  });
  it("returns nothing for an empty list", () => expect(selectCheckedNodes([], new Set(["x"]))).toEqual([]));
  it("does not mutate its input", () => {
    const copy = JSON.stringify(nodes);
    selectCheckedNodes(nodes, new Set(["pulsed"]));
    expect(JSON.stringify(nodes)).toBe(copy);
  });
});

describe("Req 8.3 overlay per layout", () => {
  const v: Viewport = { widthPx: 400, heightPx: 800, density: 1 };
  it("DEEP_AUDIT_MOBILE: the 50% bottom sheet, bottom anchored", () => {
    const o = overlayForLayout("DEEP_AUDIT_MOBILE", v);
    expect(o.anchor).toBe("BOTTOM");
    expect(o.rect.y.start).toBe(400);
    expect(o.rect.y.end).toBe(800);
    expect(o.rect.x.start).toBe(0);
    expect(o.rect.x.end).toBe(400);
  });
  it("DEEP_AUDIT_MOBILE: scales with the viewport", () => {
    const o = overlayForLayout("DEEP_AUDIT_MOBILE", { widthPx: 360, heightPx: 640, density: 3 });
    expect(o.rect.y.start).toBe(320);
    expect(o.rect.y.end).toBe(640);
  });
  it("GLANCEABLE_DESKTOP: a top-anchored badge in the top-right corner, inside the viewport", () => {
    const desk: Viewport = { widthPx: 1280, heightPx: 720, density: 1 };
    const o = overlayForLayout("GLANCEABLE_DESKTOP", desk);
    expect(o.anchor).toBe("TOP");
    expect(o.rect.x.end).toBeLessThanOrEqual(desk.widthPx);
    expect(o.rect.x.end).toBeGreaterThan(desk.widthPx * 0.75);
    expect(o.rect.x.start).toBeGreaterThan(desk.widthPx / 2);
    expect(o.rect.y.start).toBeGreaterThanOrEqual(0);
    expect(o.rect.y.end).toBeLessThan(desk.heightPx / 2);
    expect(o.rect.x.end).toBeGreaterThan(o.rect.x.start);
    expect(o.rect.y.end).toBeGreaterThan(o.rect.y.start);
  });
  it("the sheet occludes a node in the lower half, the badge does not occlude one at the left", () => {
    const sheetO = overlayForLayout("DEEP_AUDIT_MOBILE", v);
    expect(isOccluded(rect(10, 50, 500, 560), sheetO.rect)).toBe(true);
    expect(isOccluded(rect(10, 50, 100, 160), sheetO.rect)).toBe(false);
    const badgeO = overlayForLayout("GLANCEABLE_DESKTOP", { widthPx: 1280, heightPx: 720, density: 1 });
    expect(isOccluded(rect(0, 20, 0, 20), badgeO.rect)).toBe(false);
  });
  it("the sheet drives the camera up (bottom anchored)", () => {
    const o = overlayForLayout("DEEP_AUDIT_MOBILE", v);
    expect(resolveCamera([cn("a", rect(10, 50, 350, 450))], [o], v, 8).dy).toBe(-58);
  });
  it("the badge drives the camera down (top anchored)", () => {
    const desk: Viewport = { widthPx: 1280, heightPx: 720, density: 1 };
    const o = overlayForLayout("GLANCEABLE_DESKTOP", desk);
    const node = cn("a", rect(o.rect.x.start, o.rect.x.end, 0, o.rect.y.end + 10));
    const r = resolveCamera([node], [o], desk, 8);
    expect(r.unresolved).toEqual([]);
    expect(r.dy).toBe(o.rect.y.end - 0 + 8);
  });
});

describe("Req 8.4/8.5 margin", () => {
  it("is 8 on MOBILE_PORTRAIT_TOUCH (dp) and on DESKTOP_LANDSCAPE (px)", () => {
    expect(defaultMargin("MOBILE_PORTRAIT_TOUCH")).toBe(8);
    expect(defaultMargin("DESKTOP_LANDSCAPE")).toBe(8);
    expect(DEFAULT_MARGIN).toBe(8);
  });
  it("is used when the margin argument is omitted (bottom anchored)", () => {
    expect(resolveCamera([cn("a", rect(10, 50, 350, 450))], [sheet], vp)).toEqual({ dy: -58, unresolved: [] });
  });
  it("is used when the margin argument is omitted (top anchored)", () => {
    expect(resolveCamera([cn("a", rect(10, 50, 20, 100))], [badge], vp)).toEqual({ dy: 38, unresolved: [] });
  });
  it("an explicit margin overrides the default", () => {
    expect(resolveCamera([cn("a", rect(10, 50, 350, 450))], [sheet], vp, 0).dy).toBe(-50);
    expect(resolveCamera([cn("a", rect(10, 50, 20, 100))], [badge], vp, 0).dy).toBe(30);
  });
  it("after the shift the node is exactly margin away from the overlay edge", () => {
    const r = resolveCamera([cn("a", rect(10, 50, 350, 450))], [sheet], vp);
    expect(sheet.rect.y.start - (450 + r.dy)).toBe(defaultMargin("MOBILE_PORTRAIT_TOUCH"));
  });
});

describe("Req 8.7 thumb zone", () => {
  const phone: Viewport = { widthPx: 400, heightPx: 800, density: 2.75 };
  it("Z_thumb is [0.05W, 0.95W] x [0.45H, 0.95H]", () => {
    const z = thumbZone(phone);
    expect(z.x.start).toBeCloseTo(20);
    expect(z.x.end).toBeCloseTo(380);
    expect(z.y.start).toBeCloseTo(360);
    expect(z.y.end).toBeCloseTo(760);
  });
  it("isInThumbZone: inside is true", () => expect(isInThumbZone(rect(100, 200, 400, 500), phone)).toBe(true));
  it("isInThumbZone: the zone itself counts as inside", () => expect(isInThumbZone(thumbZone(phone), phone)).toBe(true));
  it("isInThumbZone: partly outside on any side is false", () => {
    expect(isInThumbZone(rect(10, 100, 400, 500), phone)).toBe(false);
    expect(isInThumbZone(rect(300, 390, 400, 500), phone)).toBe(false);
    expect(isInThumbZone(rect(100, 200, 300, 400), phone)).toBe(false);
    expect(isInThumbZone(rect(100, 200, 700, 780), phone)).toBe(false);
  });
  it("isInThumbZone: wholly outside is false", () => expect(isInThumbZone(rect(100, 200, 10, 80), phone)).toBe(false));
  it("tapTargetViolations lists targets outside the zone", () => {
    const ts = [{ id: "approve", rect: rect(100, 200, 500, 600) }, { id: "pin", rect: rect(100, 200, 10, 110) }];
    expect(tapTargetViolations(ts, phone)).toEqual(["pin"]);
  });
  it("tapTargetViolations lists targets smaller than 64 in either dimension", () => {
    const ts = [
      { id: "narrow", rect: rect(100, 150, 500, 600) },
      { id: "short", rect: rect(100, 200, 500, 550) },
      { id: "ok", rect: rect(100, 164, 500, 564) },
    ];
    expect(tapTargetViolations(ts, phone).sort()).toEqual(["narrow", "short"]);
  });
  it("tapTargetViolations is empty when everything complies", () => {
    expect(tapTargetViolations([{ id: "approve", rect: rect(100, 200, 500, 600) }], phone)).toEqual([]);
    expect(tapTargetViolations([], phone)).toEqual([]);
  });
  it("ensureTapTargets leaves compliant targets as they are and fixes the others", () => {
    const good = { id: "approve", rect: rect(100, 200, 500, 600) };
    const bad = { id: "pin", rect: rect(380, 400, 790, 800) };
    const out = ensureTapTargets([good, bad], phone);
    expect(out.map((t) => t.id)).toEqual(["approve", "pin"]);
    expect(out[0]).toEqual(good);
    expect(isInThumbZone(out[1]!.rect, phone)).toBe(true);
    expect(tapTargetViolations(out, phone)).toEqual([]);
  });
  it("ensureTapTargets does not mutate its input", () => {
    const bad = { id: "pin", rect: rect(0, 10, 0, 10) };
    const copy = JSON.stringify(bad);
    ensureTapTargets([bad], phone);
    expect(JSON.stringify(bad)).toBe(copy);
  });
  it("property: ensureTapTargets leaves no violations", () => {
    const arbV = fc.record({ widthPx: fc.integer({ min: 320, max: 900 }), heightPx: fc.integer({ min: 560, max: 2000 }), density: fc.constant(2) });
    const arbT = fc.record({
      x0: fc.integer({ min: -200, max: 1000 }), w: fc.integer({ min: 1, max: 200 }),
      y0: fc.integer({ min: -200, max: 2100 }), h: fc.integer({ min: 1, max: 200 }),
    });
    fc.assert(fc.property(arbV, fc.array(arbT, { minLength: 1, maxLength: 3 }), (v, ts) => {
      const out = ensureTapTargets(ts.map((t, i) => ({ id: `t${i}`, rect: rect(t.x0, t.x0 + t.w, t.y0, t.y0 + t.h) })), v);
      expect(tapTargetViolations(out, v)).toEqual([]);
    }), { numRuns: 200 });
  });
});
