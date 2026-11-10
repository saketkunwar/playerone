// Viewport_Verifier (Req 8). Pure rectangle algebra; y grows downward.
import { allenRelation } from "../allen";
import type { AllenRelation, Interval } from "../allen";

export interface Rect {
  x: Interval;
  y: Interval;
}
export interface Overlay {
  rect: Rect;
  anchor: "TOP" | "BOTTOM";
}
export interface Viewport {
  widthPx: number;
  heightPx: number;
  density: number;
}
export interface CheckedNode {
  id: string;
  rect: Rect;
  status?: string;
  criticality_weight?: number;
  epistemic_type?: string;
}
export interface TapTarget {
  id: string;
  rect: Rect;
}

const DISJOINT: ReadonlySet<AllenRelation> = new Set<AllenRelation>(["<", ">", "m", "mi"]);

export const MIN_TAP_TARGET = 64;
const SIZE_EPSILON = 1e-9;

export function isOccluded(node: Rect, overlay: Rect): boolean {
  return !(
    DISJOINT.has(allenRelation(node.x, overlay.x)) || DISJOINT.has(allenRelation(node.y, overlay.y))
  );
}

function cleared(n: CheckedNode, overlays: readonly Overlay[], vp: Viewport, dy: number): boolean {
  const r: Rect = { x: n.rect.x, y: { start: n.rect.y.start + dy, end: n.rect.y.end + dy } };
  if (r.x.start < 0 || r.y.start < 0 || r.x.end > vp.widthPx || r.y.end > vp.heightPx) return false;
  for (const o of overlays) {
    if (isOccluded(r, o.rect)) return false;
  }
  return true;
}

export type DeviceClass = "MOBILE_PORTRAIT_TOUCH" | "DESKTOP_LANDSCAPE";
export type LayoutKind = "DEEP_AUDIT_MOBILE" | "GLANCEABLE_DESKTOP";

export interface ViewportUnresolvedEvent {
  event: "VIEWPORT_UNRESOLVED";
  dy: number;
  unresolved: string[];
}
export type ViewportLogSink = (event: ViewportUnresolvedEvent) => void;

/** Req 8.4/8.5: 8 dp on MOBILE_PORTRAIT_TOUCH, 8 px on DESKTOP_LANDSCAPE (viewport units). */
export const DEFAULT_MARGIN = 8;
export function defaultMargin(device: DeviceClass): number {
  return device === "MOBILE_PORTRAIT_TOUCH" ? DEFAULT_MARGIN : DEFAULT_MARGIN;
}

/** Req 8.1: CRITICAL / CONFLICT status, CONFLICT_DETECTED, or currently pulsed. */
export function selectCheckedNodes(
  nodes: readonly CheckedNode[],
  pulsedIds: ReadonlySet<string> | readonly string[] = [],
): CheckedNode[] {
  const pulsed = new Set<string>(pulsedIds);
  return nodes.filter(
    (n) =>
      n.status === "CRITICAL" ||
      n.status === "CONFLICT" ||
      n.epistemic_type === "CONFLICT_DETECTED" ||
      pulsed.has(n.id),
  );
}

const isConflict = (n: CheckedNode): boolean =>
  n.status === "CONFLICT" || n.epistemic_type === "CONFLICT_DETECTED";

/** Req 8.6 order: CONFLICT first, then descending criticality_weight, then ascending id. */
export function orderCheckedNodes(checked: readonly CheckedNode[]): CheckedNode[] {
  return [...checked].sort(
    (a, b) =>
      Number(isConflict(b)) - Number(isConflict(a)) ||
      (b.criticality_weight ?? 0) - (a.criticality_weight ?? 0) ||
      (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
  );
}

/**
 * Req 8.3: DEEP_AUDIT_MOBILE uses the 50% bottom sheet (bottom-anchored); GLANCEABLE_DESKTOP uses
 * the HUD corner status badge (top-right, top-anchored). Badge size is not fixed by the spec.
 */
export function overlayForLayout(
  layout: LayoutKind,
  vp: Viewport,
  badge: { width: number; height: number; inset: number } = { width: 160, height: 48, inset: 8 },
): Overlay {
  if (layout === "DEEP_AUDIT_MOBILE") {
    return {
      anchor: "BOTTOM",
      rect: { x: { start: 0, end: vp.widthPx }, y: { start: vp.heightPx / 2, end: vp.heightPx } },
    };
  }
  return {
    anchor: "TOP",
    rect: {
      x: { start: vp.widthPx - badge.inset - badge.width, end: vp.widthPx - badge.inset },
      y: { start: badge.inset, end: badge.inset + badge.height },
    },
  };
}

export function resolveCamera(
  checkedInput: readonly CheckedNode[],
  overlays: readonly Overlay[],
  vp: Viewport,
  margin: number = DEFAULT_MARGIN,
  log?: ViewportLogSink,
): { dy: number; unresolved: string[] } {
  const checked = orderCheckedNodes(checkedInput);
  const candidates = new Set<number>([0]);
  for (const n of checked) {
    for (const o of overlays) {
      if (!isOccluded(n.rect, o.rect)) continue;
      candidates.add(
        o.anchor === "BOTTOM"
          ? -(n.rect.y.end - o.rect.y.start + margin)
          : o.rect.y.end - n.rect.y.start + margin,
      );
    }
  }
  const list = [...candidates];
  const full = list
    .filter((dy) => checked.every((n) => cleared(n, overlays, vp, dy)))
    .sort((a, b) => Math.abs(a) - Math.abs(b) || a - b);
  const first = full[0];
  if (first !== undefined) return { dy: first, unresolved: [] };

  const prefix = (dy: number): number => {
    let count = 0;
    for (const n of checked) {
      if (!cleared(n, overlays, vp, dy)) break;
      count += 1;
    }
    return count;
  };
  const scored = list.map((dy) => ({ dy, p: prefix(dy) }));
  scored.sort((a, b) => b.p - a.p || Math.abs(a.dy) - Math.abs(b.dy) || b.dy - a.dy);
  const best = (scored[0] as { dy: number }).dy;
  const unresolved = checked.filter((n) => !cleared(n, overlays, vp, best)).map((n) => n.id);
  if (unresolved.length > 0) log?.({ event: "VIEWPORT_UNRESOLVED", dy: best, unresolved });
  return { dy: best, unresolved };
}

const clamp = (v: number, lo: number, hi: number): number => Math.min(Math.max(v, lo), hi);

function place(iv: Interval, lo: number, hi: number): Interval {
  const w = Math.max(iv.end - iv.start, MIN_TAP_TARGET + SIZE_EPSILON);
  const inside = iv.start >= lo && iv.start + w <= hi && iv.end - iv.start >= MIN_TAP_TARGET;
  if (inside) return iv;
  // Leave a hair of slack so rounding cannot push the end outside the zone.
  const start = clamp(iv.start, lo, hi - w - SIZE_EPSILON);
  return { start, end: start + w };
}

export function placeTapTargets(targets: readonly TapTarget[], vp: Viewport): TapTarget[] {
  const W = vp.widthPx;
  const H = vp.heightPx;
  return targets.map((t) => ({
    ...t,
    rect: {
      x: place(t.rect.x, 0.05 * W, 0.95 * W),
      y: place(t.rect.y, 0.45 * H, 0.95 * H),
    },
  }));
}

/** Z_thumb = [0.05W, 0.95W] x [0.45H, 0.95H] (Req 8.7). */
export function thumbZone(vp: Viewport): Rect {
  return {
    x: { start: 0.05 * vp.widthPx, end: 0.95 * vp.widthPx },
    y: { start: 0.45 * vp.heightPx, end: 0.95 * vp.heightPx },
  };
}

/** Req 8.7: true when the target lies entirely inside the Thumb_Zone. */
export function isInThumbZone(rect: Rect, vp: Viewport): boolean {
  const z = thumbZone(vp);
  return (
    rect.x.start >= z.x.start && rect.x.end <= z.x.end && rect.y.start >= z.y.start && rect.y.end <= z.y.end
  );
}

/** Ids of tap targets that are outside the Thumb_Zone or smaller than 64 in either dimension. */
export function tapTargetViolations(targets: readonly TapTarget[], vp: Viewport): string[] {
  return targets
    .filter(
      (t) =>
        !isInThumbZone(t.rect, vp) ||
        t.rect.x.end - t.rect.x.start < MIN_TAP_TARGET ||
        t.rect.y.end - t.rect.y.start < MIN_TAP_TARGET,
    )
    .map((t) => t.id);
}

/** Like placeTapTargets, but compliant targets are returned untouched (same object). */
export function ensureTapTargets(targets: readonly TapTarget[], vp: Viewport): TapTarget[] {
  const bad = new Set(tapTargetViolations(targets, vp));
  const moved = placeTapTargets(targets.filter((t) => bad.has(t.id)), vp);
  const byId = new Map(moved.map((t) => [t.id, t]));
  return targets.map((t) => byId.get(t.id) ?? t);
}
