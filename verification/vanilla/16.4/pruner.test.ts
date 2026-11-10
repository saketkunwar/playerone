import fc from "fast-check";
import { describe, expect, it } from "vitest";
import { prune } from "@desktop/pruner";
import type { BridgeEdge, DeviceClass, TopologyEdge, TopologyNode, VisualTopology } from "@desktop/pruner";

const node = (id: string, w = 0.1, status = "OK", epistemic_type = "DERIVED", extra: Partial<TopologyNode> = {}): TopologyNode => ({
  id, status, criticality_weight: w, epistemic_type, ...extra,
});
const edge = (source: string, target: string, weight = 1): TopologyEdge => ({ source, target, weight });
const ids = (g: { nodes: TopologyNode[] }) => g.nodes.map((n) => n.id);
const bridges = (g: ReturnType<typeof prune>) => g.edges.filter((e): e is BridgeEdge => (e as BridgeEdge).kind === "BRIDGE");
const MOBILE: DeviceClass = "MOBILE_PORTRAIT_TOUCH";
const DESKTOP: DeviceClass = "DESKTOP_LANDSCAPE";

describe("Req 7.1 retention", () => {
  it.each(["CRITICAL", "CONFLICT", "WARNING"])("retains status %s", (status) => {
    const g = prune({ nodes: [node("a", 0.1, status), node("b", 0.1)], edges: [] }, DESKTOP);
    expect(ids(g)).toEqual(["a"]);
  });
  it("retains epistemic_type CONFLICT_DETECTED", () => {
    const g = prune({ nodes: [node("a", 0.1, "OK", "CONFLICT_DETECTED"), node("b", 0.1)], edges: [] }, DESKTOP);
    expect(ids(g)).toEqual(["a"]);
  });
  it("retains weight >= 0.75 and not weight just below", () => {
    const g = prune({ nodes: [node("a", 0.75), node("b", 0.7499), node("c", 0.2)], edges: [] }, DESKTOP);
    expect(ids(g)).toEqual(["a"]);
  });
});

describe("Req 7.2 cap and layout", () => {
  const many: VisualTopology = { nodes: ["a", "b", "c", "d", "e", "f"].map((i) => node(i, 0.9)), edges: [] };
  it("mobile keeps 3 with TD layout", () => {
    const g = prune(many, MOBILE);
    expect(g.nodes).toHaveLength(3);
    expect(g.layout).toBe("TD");
  });
  it("desktop keeps 4 with LR layout", () => {
    const g = prune(many, DESKTOP);
    expect(g.nodes).toHaveLength(4);
    expect(g.layout).toBe("LR");
  });
  it("does not pad when fewer retained than the cap", () => {
    expect(prune({ nodes: [node("a", 0.9), node("b", 0.1), node("c", 0.1)], edges: [] }, DESKTOP).nodes).toHaveLength(1);
  });
});

describe("Req 7.3 selection when over cap", () => {
  it("keeps conflicts first, then descending weight, ties by ascending id", () => {
    const nodes = [
      node("w1", 0.8), node("w2", 0.9), node("tieB", 0.85), node("tieA", 0.85),
      node("c", 0.1, "CONFLICT"),
    ];
    expect(ids(prune({ nodes, edges: [] }, DESKTOP))).toEqual(["c", "w2", "tieA", "tieB"]);
    expect(ids(prune({ nodes, edges: [] }, MOBILE))).toEqual(["c", "w2", "tieA"]);
  });
  it("conflict with low weight outranks heavy non-conflict", () => {
    const nodes = [node("x", 0.99), node("y", 0.98), node("z", 0.97), node("c", 0.0, "OK", "CONFLICT_DETECTED")];
    expect(ids(prune({ nodes, edges: [] }, MOBILE))).toContain("c");
  });
});

describe("Req 7.4 conflict overflow", () => {
  const nodes = [
    ...["c1", "c2", "c3", "c4", "c5"].map((i) => node(i, 0.1, "CONFLICT")),
    node("hot", 1, "CRITICAL"),
  ];
  it.each([MOBILE, DESKTOP])("keeps exactly the conflicts on %s", (d) => {
    expect(ids(prune({ nodes, edges: [] }, d)).sort()).toEqual(["c1", "c2", "c3", "c4", "c5"]);
  });
  it("exactly K_max conflicts keeps only conflicts", () => {
    const g = prune({ nodes: [node("c1", 0.1, "CONFLICT"), node("c2", 0.1, "CONFLICT"), node("c3", 0.1, "CONFLICT"), node("hot", 1)], edges: [] }, MOBILE);
    expect(ids(g).sort()).toEqual(["c1", "c2", "c3"]);
  });
});

describe("Req 7.5 fallback", () => {
  it("keeps only the highest-weight node", () => {
    expect(ids(prune({ nodes: [node("a", 0.2), node("b", 0.5), node("c", 0.3)], edges: [] }, DESKTOP))).toEqual(["b"]);
  });
  it("breaks ties by ascending id", () => {
    expect(ids(prune({ nodes: [node("b", 0.5), node("a", 0.5)], edges: [] }, DESKTOP))).toEqual(["a"]);
  });
  it("empty graph yields empty output", () => {
    const g = prune({ nodes: [], edges: [] }, MOBILE);
    expect(g.nodes).toEqual([]);
    expect(g.edges).toEqual([]);
  });
});

describe("Req 7.6 / 7.7 bridges", () => {
  const kept = (id: string) => node(id, 0.9);
  it("keeps direct edges between kept nodes unchanged", () => {
    const g = prune({ nodes: [kept("a"), kept("b")], edges: [edge("a", "b", 0.4)] }, DESKTOP);
    expect(g.edges).toEqual([edge("a", "b", 0.4)]);
  });
  it("replaces a chain through unkept nodes with a labelled bridge at the bottleneck weight", () => {
    const g = prune({
      nodes: [kept("a"), node("m1"), node("m2"), kept("b")],
      edges: [edge("a", "m1", 0.9), edge("m1", "m2", 0.3), edge("m2", "b", 0.8)],
    }, DESKTOP);
    const [br] = bridges(g);
    expect(bridges(g)).toHaveLength(1);
    expect(br).toMatchObject({ source: "a", target: "b", label: "via +2 steps", k: 2, weight: 0.3, viaIds: ["m1", "m2"] });
    expect(g.edges.some((e) => e.source === "a" && e.target === "m1")).toBe(false);
  });
  it("single intermediate: via +1 steps", () => {
    const g = prune({ nodes: [kept("a"), node("m"), kept("b")], edges: [edge("a", "m", 1), edge("m", "b", 1)] }, DESKTOP);
    expect(bridges(g)[0]?.label).toBe("via +1 steps");
  });
  it("is directed: no reverse bridge", () => {
    const g = prune({ nodes: [kept("a"), node("m"), kept("b")], edges: [edge("a", "m", 1), edge("m", "b", 1)] }, DESKTOP);
    expect(bridges(g).map((b) => `${b.source}>${b.target}`)).toEqual(["a>b"]);
  });
  it("prefers the larger bottleneck over fewer steps", () => {
    const g = prune({
      nodes: [kept("a"), node("s"), node("p"), node("q"), kept("b")],
      edges: [edge("a", "s", 0.2), edge("s", "b", 0.2), edge("a", "p", 0.7), edge("p", "q", 0.6), edge("q", "b", 0.9)],
    }, DESKTOP);
    expect(bridges(g)[0]).toMatchObject({ weight: 0.6, viaIds: ["p", "q"] });
  });
  it("on equal bottleneck prefers fewer intermediates", () => {
    const g = prune({
      nodes: [kept("a"), node("p"), node("q"), node("s"), kept("b")],
      edges: [edge("a", "p", 0.5), edge("p", "q", 0.5), edge("q", "b", 0.5), edge("a", "s", 0.5), edge("s", "b", 0.5)],
    }, DESKTOP);
    expect(bridges(g)[0]?.viaIds).toEqual(["s"]);
  });
  it("on full tie picks the lexicographically smaller id sequence", () => {
    const g = prune({
      nodes: [kept("a"), node("y"), node("x"), kept("b")],
      edges: [edge("a", "y", 0.5), edge("y", "b", 0.5), edge("a", "x", 0.5), edge("x", "b", 0.5)],
    }, DESKTOP);
    expect(bridges(g)[0]?.viaIds).toEqual(["x"]);
  });
  it("handles cycles among unkept nodes", () => {
    const g = prune({
      nodes: [kept("a"), node("m"), node("n"), kept("b")],
      edges: [edge("a", "m", 1), edge("m", "n", 1), edge("n", "m", 1), edge("n", "b", 1)],
    }, DESKTOP);
    expect(bridges(g)[0]?.viaIds).toEqual(["m", "n"]);
  });
  it("does not route through another kept node", () => {
    const g = prune({ nodes: [kept("a"), kept("c"), kept("b")], edges: [edge("a", "c", 1), edge("c", "b", 1)] }, DESKTOP);
    expect(bridges(g)).toHaveLength(0);
  });
  it("ignores edges with unknown endpoints", () => {
    const g = prune({ nodes: [kept("a"), kept("b")], edges: [edge("a", "ghost", 1), edge("ghost", "b", 1)] }, DESKTOP);
    expect(bridges(g)).toHaveLength(0);
  });
  it("omits allenRelations for non-temporal graphs", () => {
    const g = prune({ nodes: [kept("a"), node("m"), kept("b")], edges: [edge("a", "m", 1), edge("m", "b", 1)] }, DESKTOP);
    expect(bridges(g)[0]?.allenRelations).toBeUndefined();
  });
});

describe("Req 7.8 temporal bridges", () => {
  const t = (id: string, from: string, to: string, w = 0.1) => node(id, w, "OK", "DERIVED", { valid_from: from, valid_to: to });
  it("labels bridge with the composed Allen relation set", () => {
    const g = prune({
      topology_kind: "TEMPORAL_TIMELINE",
      nodes: [t("a", "2024-01-01T00:00:00Z", "2024-01-02T00:00:00Z", 0.9), t("m", "2024-01-03T00:00:00Z", "2024-01-04T00:00:00Z"), t("b", "2024-01-05T00:00:00Z", "2024-01-06T00:00:00Z", 0.9)],
      edges: [edge("a", "m"), edge("m", "b")],
    }, DESKTOP);
    // a < m and m < b compose to {<}
    expect(bridges(g)[0]?.allenRelations).toEqual(["<"]);
  });
  it("composition of < then > is the full set of 13", () => {
    const g = prune({
      topology_kind: "TEMPORAL_TIMELINE",
      nodes: [t("a", "2024-01-01T00:00:00Z", "2024-01-02T00:00:00Z", 0.9), t("m", "2024-01-05T00:00:00Z", "2024-01-06T00:00:00Z"), t("b", "2024-01-03T00:00:00Z", "2024-01-04T00:00:00Z", 0.9)],
      edges: [edge("a", "m"), edge("m", "b")],
    }, DESKTOP);
    expect(bridges(g)[0]?.allenRelations).toHaveLength(13);
  });
  it("uses the full 13-relation set when an interval is missing", () => {
    const g = prune({
      topology_kind: "TEMPORAL_TIMELINE",
      nodes: [t("a", "2024-01-01T00:00:00Z", "2024-01-02T00:00:00Z", 0.9), node("m"), t("b", "2024-01-05T00:00:00Z", "2024-01-06T00:00:00Z", 0.9)],
      edges: [edge("a", "m"), edge("m", "b")],
    }, DESKTOP);
    expect(new Set(bridges(g)[0]?.allenRelations).size).toBe(13);
  });
  it("uses the full set when a timestamp is unparsable", () => {
    const g = prune({
      topology_kind: "TEMPORAL_TIMELINE",
      nodes: [t("a", "2024-01-01T00:00:00Z", "2024-01-02T00:00:00Z", 0.9), t("m", "garbage", "2024-01-04T00:00:00Z"), t("b", "2024-01-05T00:00:00Z", "2024-01-06T00:00:00Z", 0.9)],
      edges: [edge("a", "m"), edge("m", "b")],
    }, DESKTOP);
    expect(bridges(g)[0]?.allenRelations).toHaveLength(13);
  });
});

// ---- properties -------------------------------------------------------------------------------

const STATUSES = ["OK", "CRITICAL", "CONFLICT", "WARNING", "INFO"];
const ETYPES = ["DERIVED", "CONFLICT_DETECTED", "INFERRED"];
const arbTopology = (maxNodes: number): fc.Arbitrary<VisualTopology> =>
  fc.integer({ min: 0, max: maxNodes }).chain((n) => {
    const idArb = n === 0 ? fc.constant("x") : fc.integer({ min: 0, max: n - 1 }).map((i) => `n${i}`);
    return fc.record({
      nodes: fc.tuple(...Array.from({ length: n }, (_, i) =>
        fc.record({
          id: fc.constant(`n${i}`),
          status: fc.constantFrom(...STATUSES),
          criticality_weight: fc.constantFrom(0, 0.2, 0.5, 0.75, 0.9, 1),
          epistemic_type: fc.constantFrom(...ETYPES),
        }))) as fc.Arbitrary<TopologyNode[]>,
      edges: n === 0 ? fc.constant([]) : fc.array(fc.record({ source: idArb, target: idArb, weight: fc.constantFrom(0.1, 0.3, 0.5, 0.8, 1) }), { maxLength: 3 * n }),
    });
  });

function reach(g: { nodes: Array<{ id: string }>; edges: Array<{ source: string; target: string }> }, from: string): Set<string> {
  const seen = new Set<string>([from]);
  const stack = [from];
  while (stack.length > 0) {
    const c = stack.pop() as string;
    for (const e of g.edges) if (e.source === c && !seen.has(e.target)) { seen.add(e.target); stack.push(e.target); }
  }
  return seen;
}

describe("properties", () => {
  const isC = (n: TopologyNode) => n.status === "CONFLICT" || n.epistemic_type === "CONFLICT_DETECTED";
  it("7.11 every conflict node is preserved", () => {
    fc.assert(fc.property(arbTopology(20), fc.constantFrom(MOBILE, DESKTOP), (topo, d) => {
      const out = new Set(ids(prune(topo, d)));
      return topo.nodes.filter(isC).every((n) => out.has(n.id));
    }), { numRuns: 200 });
  });
  it("7.2/7.4 size bound unless conflicts overflow, and output ids are unique input nodes", () => {
    fc.assert(fc.property(arbTopology(20), fc.constantFrom(MOBILE, DESKTOP), (topo, d) => {
      const k = d === MOBILE ? 3 : 4;
      const out = prune(topo, d);
      const nc = topo.nodes.filter(isC).length;
      const inputIds = new Set(topo.nodes.map((n) => n.id));
      expect(new Set(ids(out)).size).toBe(out.nodes.length);
      expect(ids(out).every((i) => inputIds.has(i))).toBe(true);
      if (nc > k) expect(out.nodes).toHaveLength(nc); else expect(out.nodes.length).toBeLessThanOrEqual(k);
      if (topo.nodes.length > 0) expect(out.nodes.length).toBeGreaterThan(0);
    }), { numRuns: 200 });
  });
  it("7.10 determinism and no input mutation", () => {
    fc.assert(fc.property(arbTopology(15), fc.constantFrom(MOBILE, DESKTOP), (topo, d) => {
      const before = JSON.stringify(topo);
      const a = prune(topo, d);
      const b = prune(topo, d);
      expect(JSON.stringify(a)).toBe(JSON.stringify(b));
      expect(JSON.stringify(topo)).toBe(before);
    }), { numRuns: 100 });
  });
  it("7.9 reachability among kept nodes is preserved both ways", () => {
    fc.assert(fc.property(arbTopology(12), fc.constantFrom(MOBILE, DESKTOP), (topo, d) => {
      const out = prune(topo, d);
      const keptIds = ids(out);
      for (const u of keptIds) {
        const rin = reach(topo, u);
        const rout = reach(out, u);
        for (const v of keptIds) expect(rout.has(v)).toBe(rin.has(v));
      }
    }), { numRuns: 200 });
  });
  it("7.6 bridge invariants: k equals via length, weight is min along via path", () => {
    fc.assert(fc.property(arbTopology(12), fc.constantFrom(MOBILE, DESKTOP), (topo, d) => {
      const out = prune(topo, d);
      const keptSet = new Set(ids(out));
      for (const b of bridges(out)) {
        expect(b.k).toBe(b.viaIds.length);
        expect(b.k).toBeGreaterThanOrEqual(1);
        expect(b.label).toBe(`via +${b.k} steps`);
        expect(b.viaIds.some((v) => keptSet.has(v))).toBe(false);
        const chain = [b.source, ...b.viaIds, b.target];
        let min = Infinity;
        for (let i = 0; i + 1 < chain.length; i += 1) {
          const ws = topo.edges.filter((e) => e.source === chain[i] && e.target === chain[i + 1]).map((e) => e.weight);
          expect(ws.length).toBeGreaterThan(0);
          min = Math.min(min, Math.max(...ws));
        }
        expect(b.weight).toBeLessThanOrEqual(min + 1e-12);
      }
    }), { numRuns: 200 });
  });
});
