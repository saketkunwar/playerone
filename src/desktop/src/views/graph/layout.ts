// Layered graph layout: longest-path layers, nodes ordered by id inside a layer, straight edges.
export interface LayoutNode {
  id: string;
  label: string;
  status?: string;
}
export interface LayoutEdge {
  from: string;
  to: string;
  label?: string;
}
export interface PlacedNode extends LayoutNode {
  layer: number;
  x: number;
  y: number;
}
export interface PlacedEdge extends LayoutEdge {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}
export interface GraphLayout {
  nodes: PlacedNode[];
  edges: PlacedEdge[];
  width: number;
  height: number;
}

const NODE_W = 120;
const NODE_H = 32;
const GAP_X = 48;
const GAP_Y = 24;

export function layoutGraph(
  nodes: readonly LayoutNode[],
  edges: readonly LayoutEdge[],
  direction: "LR" | "TB" = "LR",
): GraphLayout {
  const ids = new Set(nodes.map((n) => n.id));
  const valid = edges.filter((e) => ids.has(e.from) && ids.has(e.to) && e.from !== e.to);
  const layer = new Map<string, number>();
  for (const n of nodes) layer.set(n.id, 0);
  // Relax edges up to node-count times; cycles stop growing at that bound.
  for (let pass = 0; pass < nodes.length; pass += 1) {
    let changed = false;
    for (const e of valid) {
      const next = (layer.get(e.from) ?? 0) + 1;
      if (next > (layer.get(e.to) ?? 0) && next < nodes.length) {
        layer.set(e.to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const byLayer = new Map<number, LayoutNode[]>();
  for (const n of [...nodes].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))) {
    const l = layer.get(n.id) ?? 0;
    const list = byLayer.get(l) ?? [];
    list.push(n);
    byLayer.set(l, list);
  }
  const placed = new Map<string, PlacedNode>();
  let maxLayer = 0;
  let maxIndex = 0;
  for (const [l, list] of byLayer) {
    maxLayer = Math.max(maxLayer, l);
    list.forEach((n, i) => {
      maxIndex = Math.max(maxIndex, i);
      const along = l * (direction === "LR" ? NODE_W + GAP_X : NODE_H + GAP_Y);
      const across = i * (direction === "LR" ? NODE_H + GAP_Y : NODE_W + GAP_X);
      placed.set(n.id, { ...n, layer: l, x: direction === "LR" ? along : across, y: direction === "LR" ? across : along });
    });
  }
  const centre = (p: PlacedNode) => ({ x: p.x + NODE_W / 2, y: p.y + NODE_H / 2 });
  const placedEdges: PlacedEdge[] = valid.map((e) => {
    const a = centre(placed.get(e.from) as PlacedNode);
    const b = centre(placed.get(e.to) as PlacedNode);
    return { ...e, x1: a.x, y1: a.y, x2: b.x, y2: b.y };
  });
  const width = direction === "LR" ? (maxLayer + 1) * (NODE_W + GAP_X) - GAP_X : (maxIndex + 1) * (NODE_W + GAP_X) - GAP_X;
  const height = direction === "LR" ? (maxIndex + 1) * (NODE_H + GAP_Y) - GAP_Y : (maxLayer + 1) * (NODE_H + GAP_Y) - GAP_Y;
  return {
    nodes: [...placed.values()],
    edges: placedEdges,
    width: nodes.length === 0 ? 0 : width,
    height: nodes.length === 0 ? 0 : height,
  };
}

export const GRAPH_NODE_SIZE = { width: NODE_W, height: NODE_H };
