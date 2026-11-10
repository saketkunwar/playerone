import { describe, it, expect } from "vitest";
import * as fc from "fast-check";
import { checkProperty } from "./_telemetry";
import * as pruner from "../../../../src/desktop/src/pruner";

type Device = "MOBILE_PORTRAIT_TOUCH" | "DESKTOP_LANDSCAPE";
type Node = {
  id: string;
  status: "NOMINAL" | "WARNING" | "CRITICAL" | "CONFLICT";
  criticality_weight: number;
  epistemic_type:
    | "DIRECT_EXTRACTION"
    | "MULTI_HOP_INFERENCE"
    | "CONFLICT_DETECTED"
    | "SPECULATIVE_EXTRAPOLATION";
  provenance_span_ids: string[];
};
type Edge = { source: string; target: string; weight: number; kind: "DEFAULT"; label?: string };
type Topology = { topology_kind: "CAUSAL_CHAIN"; nodes: Node[]; edges: Edge[] };
type Pruned = { layout: "TD" | "LR"; nodes: Node[]; edges: Array<Record<string, unknown> & { source: string; target: string }> };

const statuses: Node["status"][] = ["NOMINAL", "WARNING", "CRITICAL", "CONFLICT"];
const epistemicTypes: Node["epistemic_type"][] = [
  "DIRECT_EXTRACTION",
  "MULTI_HOP_INFERENCE",
  "CONFLICT_DETECTED",
  "SPECULATIVE_EXTRAPOLATION",
];

const isConflict = (node: Node): boolean =>
  node.status === "CONFLICT" || node.epistemic_type === "CONFLICT_DETECTED";

const nodeArb = (id: string): fc.Arbitrary<Node> =>
  fc.record({
    status: fc.constantFrom(...statuses),
    criticality_weight: fc.integer({ min: 0, max: 100 }).map((n) => n / 100),
    epistemic_type: fc.constantFrom(...epistemicTypes),
  }).map((value) => ({ ...value, id, provenance_span_ids: [] }));

const topologyArb = (maxNodes: number): fc.Arbitrary<Topology> =>
  fc.integer({ min: 1, max: maxNodes }).chain((count) => {
    const ids = Array.from({ length: count }, (_, i) => `n${i}`);
    const edgeArb = fc
      .tuple(
        fc.integer({ min: 0, max: count - 1 }),
        fc.integer({ min: 0, max: count - 1 }),
        fc.integer({ min: 0, max: 100 }).map((n) => n / 100),
      )
      .filter(([source, target]) => source !== target)
      .map(([source, target, weight]) => ({
        source: ids[source],
        target: ids[target],
        weight,
        kind: "DEFAULT" as const,
      }));
    return fc.record({
      nodes: fc.array(nodeArb(""), { minLength: count, maxLength: count }).map((nodes) =>
        nodes.map((node, index) => ({ ...node, id: ids[index] })),
      ),
      edges: fc.array(edgeArb, { maxLength: Math.min(1000, count * (count - 1)) }),
    }).map(({ nodes, edges }) => {
      const seen = new Set<string>();
      return {
        topology_kind: "CAUSAL_CHAIN" as const,
        nodes,
        edges: edges.filter((edge) => {
          const key = `${edge.source}\u0000${edge.target}`;
          if (seen.has(key)) return false;
          seen.add(key);
          return true;
        }),
      };
    });
  });

const nodeOrder = (a: Node, b: Node): number => {
  const ac = isConflict(a) ? 0 : 1;
  const bc = isConflict(b) ? 0 : 1;
  if (ac !== bc) return ac - bc;
  if (a.criticality_weight !== b.criticality_weight) return b.criticality_weight - a.criticality_weight;
  return a.id.localeCompare(b.id);
};

function referenceKeep(topology: Topology, device: Device): Node[] {
  const k = device === "MOBILE_PORTRAIT_TOUCH" ? 3 : 4;
  const retained = topology.nodes.filter(
    (node) =>
      node.status === "CRITICAL" ||
      node.status === "CONFLICT" ||
      node.status === "WARNING" ||
      node.epistemic_type === "CONFLICT_DETECTED" ||
      node.criticality_weight >= 0.75,
  );
  let keep: Node[];
  if (retained.length === 0) {
    keep = [
      [...topology.nodes].sort(
        (a, b) => b.criticality_weight - a.criticality_weight || a.id.localeCompare(b.id),
      )[0],
    ];
  } else {
    const conflicts = retained.filter(isConflict);
    if (conflicts.length >= k) keep = conflicts;
    else if (retained.length <= k) keep = retained;
    else {
      const others = retained.filter((node) => !isConflict(node)).sort(nodeOrder);
      keep = [...conflicts, ...others.slice(0, k - conflicts.length)];
    }
  }
  return keep.sort(nodeOrder);
}

type Path = { ids: string[]; intermediates: string[]; bottleneck: number };

function bestBridge(topology: Topology, keepIds: Set<string>, source: string, target: string): Path | undefined {
  const outgoing = new Map<string, Edge[]>();
  for (const edge of topology.edges) {
    const list = outgoing.get(edge.source) ?? [];
    list.push(edge);
    outgoing.set(edge.source, list);
  }
  const paths: Path[] = [];
  const visit = (current: string, ids: string[], weights: number[], visited: Set<string>): void => {
    for (const edge of outgoing.get(current) ?? []) {
      if (edge.target === target) {
        if (ids.length > 1) {
          paths.push({
            ids: [...ids, target],
            intermediates: ids.slice(1),
            bottleneck: Math.min(...weights, edge.weight),
          });
        }
        continue;
      }
      if (keepIds.has(edge.target) || visited.has(edge.target)) continue;
      visit(edge.target, [...ids, edge.target], [...weights, edge.weight], new Set(visited).add(edge.target));
    }
  };
  visit(source, [source], [], new Set([source]));
  paths.sort((a, b) => {
    if (a.bottleneck !== b.bottleneck) return b.bottleneck - a.bottleneck;
    if (a.intermediates.length !== b.intermediates.length) return a.intermediates.length - b.intermediates.length;
    return a.intermediates.join("\u0000").localeCompare(b.intermediates.join("\u0000"));
  });
  return paths[0];
}

function referencePrune(topology: Topology, device: Device): Pruned {
  const nodes = referenceKeep(topology, device);
  const keepIds = new Set(nodes.map((node) => node.id));
  const edges: Array<Record<string, unknown> & { source: string; target: string }> = topology.edges
    .filter((edge) => keepIds.has(edge.source) && keepIds.has(edge.target))
    .map((edge) => ({ ...edge }));
  for (const source of [...keepIds].sort()) {
    for (const target of [...keepIds].sort()) {
      if (source === target) continue;
      const path = bestBridge(topology, keepIds, source, target);
      if (!path) continue;
      edges.push({
        source,
        target,
        kind: "BRIDGE",
        label: `via +${path.intermediates.length} steps`,
        k: path.intermediates.length,
        weight: path.bottleneck,
        viaIds: path.intermediates,
      });
    }
  }
  return { layout: device === "MOBILE_PORTRAIT_TOUCH" ? "TD" : "LR", nodes, edges };
}

function reachability(graph: { nodes: Node[]; edges: Array<{ source: string; target: string }> }, source: string): Set<string> {
  const result = new Set<string>();
  const outgoing = new Map<string, string[]>();
  for (const edge of graph.edges) {
    const list = outgoing.get(edge.source) ?? [];
    list.push(edge.target);
    outgoing.set(edge.source, list);
  }
  const pending = [...(outgoing.get(source) ?? [])];
  while (pending.length) {
    const current = pending.pop()!;
    if (result.has(current)) continue;
    result.add(current);
    pending.push(...(outgoing.get(current) ?? []));
  }
  return result;
}

const devicesArb = fc.constantFrom<Device>("MOBILE_PORTRAIT_TOUCH", "DESKTOP_LANDSCAPE");

// Feature: capme-engine, Property 18: Graph_Pruner preserves every CONFLICT node
// Validates: Requirements 7.1, 7.4, 7.11
// Oracle: PBT_INVARIANT
// Classifier: none
// Property 18

describe("task 16.4 Graph_Pruner", () => {
  it("preserves conflicts for every device class, including conflict overflow", () => {
    checkProperty(
      "16.4.property.18",
      fc.property(topologyArb(200), devicesArb, (topology, device) => {
        const output = (pruner.prune as (t: Topology, d: Device) => Pruned)(topology, device);
        const inputConflicts = topology.nodes.filter(isConflict).map((node) => node.id).sort();
        const outputIds = output.nodes.map((node) => node.id).sort();
        expect(outputIds.filter((id) => inputConflicts.includes(id))).toEqual(inputConflicts);
        const expectedLength = referenceKeep(topology, device).length;
        expect(output.nodes.length).toBe(expectedLength);
      }),
    );
  });

  // Feature: capme-engine, Property 19: Pruned size, determinism, and bottleneck-optimal bridges
  // Validates: Requirements 7.2, 7.3, 7.4, 7.6, 7.7, 7.10
  // Oracle: BOTTLENECK_SEMIRING
  // Classifier: none
  // Property 19
  it("is deterministic, applies the cap, and emits bottleneck-optimal bridges", () => {
    checkProperty(
      "16.4.property.19",
      fc.property(topologyArb(10), devicesArb, (topology, device) => {
        const first = (pruner.prune as (t: Topology, d: Device) => Pruned)(topology, device);
        const second = (pruner.prune as (t: Topology, d: Device) => Pruned)(topology, device);
        expect(second).toEqual(first);
        const expected = referencePrune(topology, device);
        for (const edge of first.edges.filter((candidate) => candidate.kind === "BRIDGE")) {
          const via = edge.viaIds as string[];
          expect(via.length).toBeGreaterThanOrEqual(1);
          expect(edge.label).toBe(`via +${via.length} steps`);
          expect(edge.k).toBe(via.length);
          expect(edge.weight).toBe(Math.min(...[edge.source, ...via, edge.target].slice(1).map((id, i) => {
            const from = [edge.source, ...via][i];
            return topology.edges.find((candidate) => candidate.source === from && candidate.target === id)!.weight;
          })));
          const matching = expected.edges.find(
            (candidate) => candidate.kind === "BRIDGE" && candidate.source === edge.source && candidate.target === edge.target,
          );
          expect(edge).toEqual(matching);
        }
      }),
    );
  });

  // Feature: capme-engine, Property 20: Graph_Pruner matches a naive reference
  // Validates: Requirements 7.1, 7.3, 7.5, 7.6, 7.7, 7.9
  // Oracle: METAMORPHIC/DIFFERENTIAL
  // Classifier: none
  // Property 20
  it("matches the naive kept-node and bridge reference and preserves reachability", () => {
    checkProperty(
      "16.4.property.20",
      fc.property(topologyArb(8), devicesArb, (topology, device) => {
        const actual = (pruner.prune as (t: Topology, d: Device) => Pruned)(topology, device);
        const expected = referencePrune(topology, device);
        expect(actual).toEqual(expected);
        const input = { nodes: topology.nodes, edges: topology.edges };
        for (const node of actual.nodes) {
          const inputReachable = reachability(input, node.id);
          const outputReachable = reachability(actual, node.id);
          for (const other of actual.nodes) {
            // Req 7.6 bridges only simple paths between two distinct kept nodes (design component 7:
            // "for v in keep, v != u"), so Req 7.9 is checked for ordered pairs u != v. A kept node
            // reaches itself trivially (zero-length path) in both graphs. See DISPUTE_RESOLUTION.md, task 16.4.
            if (other.id === node.id) continue;
            expect(outputReachable.has(other.id)).toBe(inputReachable.has(other.id));
          }
        }
      }),
    );
  });
});
