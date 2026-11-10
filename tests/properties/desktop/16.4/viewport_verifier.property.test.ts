import { describe, it, expect } from "vitest";
import * as fc from "fast-check";
import { checkProperty } from "./_telemetry";
import * as viewport from "../../../../src/desktop/src/viewport";

type Interval = { start: number; end: number };
type Rect = { x: Interval; y: Interval };
type Overlay = { rect: Rect; anchor: "TOP" | "BOTTOM" };
type Viewport = { widthPx: number; heightPx: number; density: number };
type CheckedNode = {
  id: string;
  rect: Rect;
  status: "NOMINAL" | "WARNING" | "CRITICAL" | "CONFLICT";
  criticality_weight: number;
  epistemic_type:
    | "DIRECT_EXTRACTION"
    | "MULTI_HOP_INFERENCE"
    | "CONFLICT_DETECTED"
    | "SPECULATIVE_EXTRAPOLATION";
};
type TapTarget = { id: string; rect: Rect };

const disjoint = new Set(["<", ">", "m", "mi"]);
const intervalRelation = (a: Interval, b: Interval): string => {
  if (a.end < b.start) return "<";
  if (a.end === b.start) return "m";
  if (a.start > b.end) return ">";
  if (a.start === b.end) return "mi";
  if (a.start === b.start && a.end === b.end) return "=";
  if (a.start === b.start) return a.end < b.end ? "s" : "si";
  if (a.end === b.end) return a.start > b.start ? "f" : "fi";
  if (a.start > b.start && a.end < b.end) return "d";
  if (a.start < b.start && a.end > b.end) return "di";
  return a.start < b.start ? "o" : "oi";
};

const rectArb = (width: number, height: number, padding = 100): fc.Arbitrary<Rect> =>
  fc.integer({ min: -padding, max: width + padding }).chain((x) =>
    fc.integer({ min: x, max: width + padding }).chain((xEnd) =>
      fc.integer({ min: -padding, max: height + padding }).chain((y) =>
        fc.integer({ min: y, max: height + padding }).map((yEnd) => ({
          x: { start: x, end: xEnd },
          y: { start: y, end: yEnd },
        })),
      ),
    ),
  );

const viewportCaseArb = fc
  .integer({ min: 160, max: 640 })
  .chain((width) =>
    fc.integer({ min: 160, max: 640 }).chain((height) =>
      fc.record({
        viewport: fc.constant({ widthPx: width, heightPx: height, density: 1 }),
        nodes: fc.array(
          fc.record({
            rect: rectArb(width, height),
            status: fc.constantFrom<CheckedNode["status"]>("NOMINAL", "CRITICAL", "CONFLICT"),
            criticality_weight: fc.integer({ min: 0, max: 100 }).map((n) => n / 100),
            epistemic_type: fc.constantFrom<CheckedNode["epistemic_type"]>(
              "DIRECT_EXTRACTION",
              "CONFLICT_DETECTED",
              "SPECULATIVE_EXTRAPOLATION",
            ),
          }),
          { maxLength: 12 },
        ),
        overlays: fc.array(
          fc.record({
            rect: rectArb(width, height),
            anchor: fc.constantFrom<Overlay["anchor"]>("TOP", "BOTTOM"),
          }),
          { maxLength: 5 },
        ),
      }).map(({ viewport: vp, nodes, overlays }) => ({
        viewport: vp,
        nodes: nodes
          .map((node, index) => ({ ...node, id: `node-${index}` }))
          .sort((a, b) => {
            const ac = a.status === "CONFLICT" || a.epistemic_type === "CONFLICT_DETECTED" ? 0 : 1;
            const bc = b.status === "CONFLICT" || b.epistemic_type === "CONFLICT_DETECTED" ? 0 : 1;
            return ac - bc || b.criticality_weight - a.criticality_weight || a.id.localeCompare(b.id);
          }),
        overlays,
      })),
    ),
  );

function shifted(rect: Rect, dy: number): Rect {
  return { x: rect.x, y: { start: rect.y.start + dy, end: rect.y.end + dy } };
}

function clear(node: CheckedNode, overlays: Overlay[], vp: Viewport, dy: number): boolean {
  const rect = shifted(node.rect, dy);
  const inside = rect.x.start >= 0 && rect.y.start >= 0 && rect.x.end <= vp.widthPx && rect.y.end <= vp.heightPx;
  return inside && overlays.every((overlay) => !isOccludedReference(rect, overlay.rect));
}

function isOccludedReference(node: Rect, overlay: Rect): boolean {
  return !(
    disjoint.has(intervalRelation(node.x, overlay.x)) || disjoint.has(intervalRelation(node.y, overlay.y))
  );
}

function expectedCamera(
  nodes: CheckedNode[],
  overlays: Overlay[],
  vp: Viewport,
  margin: number,
): { dy: number; unresolved: string[] } {
  const candidates = new Set<number>([0]);
  for (const node of nodes) {
    for (const overlay of overlays) {
      if (!isOccludedReference(node.rect, overlay.rect)) continue;
      candidates.add(
        overlay.anchor === "BOTTOM"
          ? -(node.rect.y.end - overlay.rect.y.start + margin)
          : overlay.rect.y.end - node.rect.y.start + margin,
      );
    }
  }
  const candidateList = [...candidates];
  const all = candidateList.filter((dy) => nodes.every((node) => clear(node, overlays, vp, dy)));
  if (all.length) {
    all.sort((a, b) => Math.abs(a) - Math.abs(b) || a - b);
    return { dy: all[0], unresolved: [] };
  }
  const prefix = (dy: number): number => {
    let count = 0;
    for (const node of nodes) {
      if (!clear(node, overlays, vp, dy)) break;
      count += 1;
    }
    return count;
  };
  candidateList.sort((a, b) => prefix(b) - prefix(a) || Math.abs(a) - Math.abs(b) || b - a);
  const dy = candidateList[0];
  return { dy, unresolved: nodes.filter((node) => !clear(node, overlays, vp, dy)).map((node) => node.id) };
}

// Feature: capme-engine, Property 21: Viewport camera clears checked nodes and tap targets stay in the Thumb_Zone
// Validates: Requirements 8.1, 8.2, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9
// Oracle: RECTANGLE_ALGEBRA
// Classifier: none
// Property 21

describe("task 16.4 Viewport_Verifier", () => {
  it("uses Allen disjointness as the exact occlusion predicate", () => {
    checkProperty(
      "16.4.property.21.occlusion",
      fc.property(rectArb(800, 800, 200), rectArb(800, 800, 200), (node, overlay) => {
        expect((viewport.isOccluded as (a: Rect, b: Rect) => boolean)(node, overlay)).toBe(
          isOccludedReference(node, overlay),
        );
      }),
    );
  });

  it("chooses the specified camera candidate and unresolved prefix", () => {
    checkProperty(
      "16.4.property.21.camera",
      fc.property(viewportCaseArb, ({ viewport: vp, nodes, overlays }) => {
        const margin = 8;
        const actual = (viewport.resolveCamera as (
          checked: CheckedNode[],
          overlays: Overlay[],
          vp: Viewport,
          margin: number,
        ) => { dy: number; unresolved: string[] })(nodes, overlays, vp, margin);
        expect(actual).toEqual(expectedCamera(nodes, overlays, vp, margin));
      }),
    );
  });

  it("places both mobile approval targets entirely inside the thumb zone at usable size", () => {
    checkProperty(
      "16.4.property.21.tap-targets",
      fc.property(
        fc.integer({ min: 160, max: 800 }),
        fc.integer({ min: 160, max: 800 }),
        (width, height) => {
          const vp = { widthPx: width, heightPx: height, density: 1 };
          const targets: TapTarget[] = [
            { id: "approve", rect: { x: { start: -30, end: 10 }, y: { start: -20, end: 30 } } },
            { id: "pin-for-desk", rect: { x: { start: width - 20, end: width + 15 }, y: { start: height - 10, end: height + 20 } } },
          ];
          const output = (viewport.placeTapTargets as (items: TapTarget[], viewport: Viewport) => TapTarget[])(targets, vp);
          const zone = {
            x: { start: width * 0.05, end: width * 0.95 },
            y: { start: height * 0.45, end: height * 0.95 },
          };
          for (const target of output) {
            const w = target.rect.x.end - target.rect.x.start;
            const h = target.rect.y.end - target.rect.y.start;
            expect(w).toBeGreaterThanOrEqual(64);
            expect(h).toBeGreaterThanOrEqual(64);
            expect(target.rect.x.start).toBeGreaterThanOrEqual(zone.x.start);
            expect(target.rect.x.end).toBeLessThanOrEqual(zone.x.end);
            expect(target.rect.y.start).toBeGreaterThanOrEqual(zone.y.start);
            expect(target.rect.y.end).toBeLessThanOrEqual(zone.y.end);
          }
        },
      ),
    );
  });
});
