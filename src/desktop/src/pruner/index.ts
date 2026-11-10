// Graph_Pruner (Req 7). Pure and deterministic; see design component 7.
import { ALL_ALLEN_RELATIONS, allenRelation, compose } from "../allen";
import type { AllenRelation, Interval } from "../allen";

export type DeviceClass = "MOBILE_PORTRAIT_TOUCH" | "DESKTOP_LANDSCAPE";

export interface TopologyNode {
  id: string;
  status: string;
  criticality_weight: number;
  epistemic_type: string;
  provenance_span_ids?: string[];
  label?: string;
  concept_key?: string;
  valid_from?: string | null;
  valid_to?: string | null;
}

export interface TopologyEdge {
  source: string;
  target: string;
  weight: number;
  kind?: string;
  label?: string;
}

export interface VisualTopology {
  topology_kind?: string;
  nodes: TopologyNode[];
  edges: TopologyEdge[];
}

export interface BridgeEdge {
  source: string;
  target: string;
  kind: "BRIDGE";
  label: string;
  k: number;
  weight: number;
  viaIds: string[];
  allenRelations?: AllenRelation[];
}

export interface PrunedGraph {
  layout: "TD" | "LR";
  nodes: TopologyNode[];
  edges: Array<TopologyEdge | BridgeEdge>;
}

const cmp = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

export function isConflict(n: TopologyNode): boolean {
  return n.status === "CONFLICT" || n.epistemic_type === "CONFLICT_DETECTED";
}

export function nodeOrder(a: TopologyNode, b: TopologyNode): number {
  const ac = isConflict(a) ? 0 : 1;
  const bc = isConflict(b) ? 0 : 1;
  if (ac !== bc) return ac - bc;
  if (a.criticality_weight !== b.criticality_weight) return b.criticality_weight - a.criticality_weight;
  return cmp(a.id, b.id);
}

const byWeightThenId = (a: TopologyNode, b: TopologyNode): number =>
  b.criticality_weight - a.criticality_weight || cmp(a.id, b.id);

function selectKept(nodes: TopologyNode[], k: number): TopologyNode[] {
  const retained = nodes.filter(
    (n) =>
      n.status === "CRITICAL" ||
      n.status === "CONFLICT" ||
      n.status === "WARNING" ||
      n.epistemic_type === "CONFLICT_DETECTED" ||
      n.criticality_weight >= 0.75,
  );
  if (retained.length === 0) {
    const first = [...nodes].sort(byWeightThenId)[0];
    return first === undefined ? [] : [first];
  }
  const conflicts = retained.filter(isConflict);
  if (conflicts.length >= k) return conflicts;
  if (retained.length <= k) return retained;
  const others = retained.filter((n) => !isConflict(n)).sort(byWeightThenId);
  return [...conflicts, ...others.slice(0, k - conflicts.length)];
}

interface Out {
  to: number;
  w: number;
}

function intervalOf(n: TopologyNode | undefined): Interval | undefined {
  if (n === undefined || (n.valid_from == null && n.valid_to == null)) return undefined;
  const start = n.valid_from == null ? -Infinity : Date.parse(n.valid_from);
  const end = n.valid_to == null ? Infinity : Date.parse(n.valid_to);
  if (Number.isNaN(start) || Number.isNaN(end)) return undefined;
  return { start, end };
}

export function prune(topology: VisualTopology, device: DeviceClass): PrunedGraph {
  const mobile = device === "MOBILE_PORTRAIT_TOUCH";
  const layout = mobile ? "TD" : "LR";
  const keep = selectKept(topology.nodes, mobile ? 3 : 4).sort(nodeOrder);
  const keepIds = new Set(keep.map((n) => n.id));

  const all = topology.nodes;
  const index = new Map<string, number>();
  all.forEach((n, i) => index.set(n.id, i));
  const isKept = all.map((n) => keepIds.has(n.id));
  const out: Out[][] = all.map(() => []);
  const inc: Out[][] = all.map(() => []);
  for (const e of topology.edges) {
    const s = index.get(e.source);
    const t = index.get(e.target);
    if (s === undefined || t === undefined) continue;
    out[s]?.push({ to: t, w: e.weight });
    inc[t]?.push({ to: s, w: e.weight });
  }

  const edges: Array<TopologyEdge | BridgeEdge> = topology.edges.filter(
    (e) => keepIds.has(e.source) && keepIds.has(e.target),
  );
  const temporal = topology.topology_kind === "TEMPORAL_TIMELINE";
  const sortedKept = [...keepIds].sort(cmp);

  for (const uId of sortedKept) {
    const u = index.get(uId) as number;
    // Step 1: widest path from u through unkept nodes only.
    const width = new Array<number>(all.length).fill(-Infinity);
    const done = new Array<boolean>(all.length).fill(false);
    for (const o of out[u] ?? []) {
      if (!isKept[o.to] && o.w > (width[o.to] as number)) width[o.to] = o.w;
    }
    for (;;) {
      let best = -1;
      let bw = -Infinity;
      for (let i = 0; i < all.length; i += 1) {
        if (!done[i] && !isKept[i] && (width[i] as number) > bw) {
          bw = width[i] as number;
          best = i;
        }
      }
      if (best < 0) break;
      done[best] = true;
      for (const o of out[best] ?? []) {
        if (isKept[o.to]) continue;
        const nw = Math.min(bw, o.w);
        if (nw > (width[o.to] as number)) width[o.to] = nw;
      }
    }
    for (const vId of sortedKept) {
      if (vId === uId) continue;
      const v = index.get(vId) as number;
      let bStar = -Infinity;
      for (const i of inc[v] ?? []) {
        if (isKept[i.to] || (width[i.to] as number) === -Infinity) continue;
        bStar = Math.max(bStar, Math.min(width[i.to] as number, i.w));
      }
      if (bStar === -Infinity) continue;
      // Steps 2-3: reverse BFS from v over edges with weight >= bStar.
      const dist = new Array<number>(all.length).fill(-1);
      let frontier: number[] = [];
      for (const i of inc[v] ?? []) {
        if (!isKept[i.to] && i.w >= bStar && dist[i.to] === -1) {
          dist[i.to] = 1;
          frontier.push(i.to);
        }
      }
      while (frontier.length > 0) {
        const next: number[] = [];
        for (const x of frontier) {
          for (const i of inc[x] ?? []) {
            if (!isKept[i.to] && i.w >= bStar && dist[i.to] === -1) {
              dist[i.to] = (dist[x] as number) + 1;
              next.push(i.to);
            }
          }
        }
        frontier = next;
      }
      // Step 4: greedy walk choosing the smallest id at each step.
      const pick = (from: number, want: number | null): number => {
        let chosen = -1;
        for (const o of out[from] ?? []) {
          if (isKept[o.to] || o.w < bStar) continue;
          const d = dist[o.to] as number;
          if (d < 1 || (want !== null && d !== want)) continue;
          if (
            chosen < 0 ||
            d < (dist[chosen] as number) ||
            (d === (dist[chosen] as number) &&
              cmp((all[o.to] as TopologyNode).id, (all[chosen] as TopologyNode).id) < 0)
          ) {
            chosen = o.to;
          }
        }
        return chosen;
      };
      let cur = pick(u, null);
      if (cur < 0) continue;
      const path: number[] = [cur];
      while ((dist[cur] as number) > 1) {
        cur = pick(cur, (dist[cur] as number) - 1);
        path.push(cur);
      }
      const viaIds = path.map((i) => (all[i] as TopologyNode).id);
      const bridge: BridgeEdge = {
        source: uId,
        target: vId,
        kind: "BRIDGE",
        label: `via +${viaIds.length} steps`,
        k: viaIds.length,
        weight: bStar,
        viaIds,
      };
      if (temporal) bridge.allenRelations = bridgeAllen([uId, ...viaIds, vId], all, index);
      edges.push(bridge);
    }
  }
  return { layout, nodes: keep, edges };
}

function bridgeAllen(
  chain: string[],
  all: TopologyNode[],
  index: Map<string, number>,
): AllenRelation[] {
  let acc: AllenRelation[] | undefined;
  for (let i = 0; i + 1 < chain.length; i += 1) {
    const a = intervalOf(all[index.get(chain[i] as string) as number]);
    const b = intervalOf(all[index.get(chain[i + 1] as string) as number]);
    if (a === undefined || b === undefined) return [...ALL_ALLEN_RELATIONS];
    const rel = allenRelation(a, b);
    acc = acc === undefined ? [rel] : compose(acc, [rel]);
  }
  return acc ?? [...ALL_ALLEN_RELATIONS];
}
