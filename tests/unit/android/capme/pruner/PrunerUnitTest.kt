package com.example.capme.pruner

import com.example.capme.allen.ALL_ALLEN_RELATIONS
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

class PrunerUnitTest : FunSpec({
    fun node(id: String, w: Double, status: String = "NOMINAL", type: String = "DIRECT_EXTRACTION") =
        TopologyNode(id, status, w, type)
    fun edge(s: String, t: String, w: Double) = TopologyEdge(s, t, w)
    val M = "MOBILE_PORTRAIT_TOUCH"
    val D = "DESKTOP_LANDSCAPE"

    test("layout is TD on mobile and LR on desktop") {
        val topo = VisualTopology(nodes = listOf(node("a", 0.9)), edges = emptyList())
        prune(topo, M).layout shouldBe "TD"
        prune(topo, D).layout shouldBe "LR"
    }

    test("cap is 3 on mobile and 4 on desktop; conflicts first then weight") {
        val topo = VisualTopology(
            nodes = listOf(node("c1", 0.5, "CONFLICT"), node("a", 0.9), node("b", 0.8), node("d", 0.76), node("e", 0.1)),
            edges = emptyList(),
        )
        prune(topo, M).nodes.map { it.id } shouldBe listOf("c1", "a", "b")
        prune(topo, D).nodes.map { it.id } shouldBe listOf("c1", "a", "b", "d")
    }

    test("equal weights break ties by ascending id") {
        val topo = VisualTopology(nodes = listOf(node("d", 0.8), node("c", 0.8), node("b", 0.8), node("a", 0.8)), edges = emptyList())
        prune(topo, M).nodes.map { it.id } shouldBe listOf("a", "b", "c")
    }

    test("more conflicts than the cap keeps exactly the conflicts") {
        val topo = VisualTopology(
            nodes = listOf(
                node("c1", 0.1, "CONFLICT"), node("c2", 0.2, "NOMINAL", "CONFLICT_DETECTED"),
                node("c3", 0.3, "CONFLICT"), node("c4", 0.4, "CONFLICT"), node("hi", 0.99),
            ),
            edges = emptyList(),
        )
        prune(topo, M).nodes.map { it.id }.toSet() shouldBe setOf("c1", "c2", "c3", "c4")
    }

    test("when nothing is retained the highest weight node is kept, ties by id") {
        val topo = VisualTopology(nodes = listOf(node("b", 0.4), node("a", 0.4), node("c", 0.2)), edges = emptyList())
        prune(topo, M).nodes.map { it.id } shouldBe listOf("a")
    }

    test("empty topology prunes to an empty graph") {
        prune(VisualTopology(nodes = emptyList(), edges = emptyList()), M).nodes shouldBe emptyList()
    }

    test("kept-kept edge survives unchanged") {
        val topo = VisualTopology(nodes = listOf(node("x", 0.9, "CRITICAL"), node("y", 0.9, "CRITICAL")), edges = listOf(edge("x", "y", 0.7)))
        prune(topo, M).edges shouldBe listOf(PrunedEdge("x", "y", 0.7))
    }

    test("a path through an unkept node becomes a bridge edge") {
        val topo = VisualTopology(
            nodes = listOf(node("x", 0.9, "CRITICAL"), node("m", 0.1), node("y", 0.9, "CRITICAL")),
            edges = listOf(edge("x", "m", 0.5), edge("m", "y", 0.3)),
        )
        val e = prune(topo, M).edges.single()
        e.kind shouldBe "BRIDGE"
        e.label shouldBe "via +1 steps"
        e.weight shouldBe 0.3
        e.k shouldBe 1
        e.viaIds shouldBe listOf("m")
        e.allenRelations shouldBe null
    }

    test("bridge picks the path with the highest bottleneck") {
        val topo = VisualTopology(
            nodes = listOf(
                node("x", 0.9, "CRITICAL"), node("y", 0.9, "CRITICAL"),
                node("m1", 0.1), node("m2", 0.1), node("m3", 0.1),
            ),
            edges = listOf(
                edge("x", "m1", 0.9), edge("m1", "y", 0.2),
                edge("x", "m2", 0.6), edge("m2", "m3", 0.6), edge("m3", "y", 0.6),
            ),
        )
        val e = prune(topo, M).edges.single()
        e.weight shouldBe 0.6
        e.viaIds shouldBe listOf("m2", "m3")
        e.label shouldBe "via +2 steps"
    }

    test("equal bottleneck prefers fewer intermediates") {
        val topo = VisualTopology(
            nodes = listOf(node("x", 0.9, "CRITICAL"), node("y", 0.9, "CRITICAL"), node("a", 0.1), node("b", 0.1), node("c", 0.1)),
            edges = listOf(edge("x", "a", 0.5), edge("a", "b", 0.5), edge("b", "y", 0.5), edge("x", "c", 0.5), edge("c", "y", 0.5)),
        )
        prune(topo, M).edges.single().viaIds shouldBe listOf("c")
    }

    test("temporal bridge without timestamps carries all 13 Allen relations") {
        val topo = VisualTopology(
            topologyKind = "TEMPORAL_TIMELINE",
            nodes = listOf(node("x", 0.9, "CRITICAL"), node("m", 0.1), node("y", 0.9, "CRITICAL")),
            edges = listOf(edge("x", "m", 0.5), edge("m", "y", 0.5)),
        )
        prune(topo, M).edges.single().allenRelations shouldBe ALL_ALLEN_RELATIONS
    }

    test("pruning is deterministic") {
        val topo = VisualTopology(
            nodes = listOf(node("c", 0.5, "CONFLICT"), node("a", 0.9), node("b", 0.8), node("m", 0.1)),
            edges = listOf(edge("a", "m", 0.4), edge("m", "b", 0.4)),
        )
        prune(topo, D) shouldBe prune(topo, D)
    }
})
