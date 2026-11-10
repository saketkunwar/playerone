package capme.vanilla.`25_4`

import com.example.capme.pruner.TopologyEdge
import com.example.capme.pruner.TopologyNode
import com.example.capme.pruner.VisualTopology
import com.example.capme.pruner.prune
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.collections.shouldContainAll
import io.kotest.matchers.collections.shouldHaveSize
import io.kotest.matchers.shouldBe
import io.kotest.property.Arb
import io.kotest.property.arbitrary.double
import io.kotest.property.arbitrary.int
import io.kotest.property.arbitrary.list
import io.kotest.property.arbitrary.element
import io.kotest.property.checkAll

private const val MOBILE = "MOBILE_PORTRAIT_TOUCH"
private const val DESKTOP = "DESKTOP_LANDSCAPE"

private fun node(id: String, status: String = "NOMINAL", w: Double = 0.1, type: String = "DIRECT_EXTRACTION") =
    TopologyNode(id = id, status = status, criticalityWeight = w, epistemicType = type)

private fun edge(s: String, t: String, w: Double = 1.0) = TopologyEdge(s, t, w)

private fun topo(nodes: List<TopologyNode>, edges: List<TopologyEdge> = emptyList(), kind: String? = null) =
    VisualTopology(topologyKind = kind, nodes = nodes, edges = edges)

class PrunerVanillaTest : FunSpec({

    // Req 7.2
    test("mobile uses TD layout and desktop uses LR") {
        val t = topo(listOf(node("a", "CRITICAL")))
        prune(t, MOBILE).layout shouldBe "TD"
        prune(t, DESKTOP).layout shouldBe "LR"
    }

    // Req 7.1
    test("retains CRITICAL, WARNING, CONFLICT, CONFLICT_DETECTED and weight >= 0.75 nodes, drops others") {
        val t = topo(
            listOf(
                node("c", "CRITICAL"), node("w", "WARNING"), node("h", w = 0.75),
                node("low1", w = 0.74), node("low2", w = 0.1),
            ),
        )
        prune(t, DESKTOP).nodes.map { it.id }.toSet() shouldBe setOf("c", "w", "h")
    }

    test("epistemic_type CONFLICT_DETECTED node is retained") {
        val t = topo(listOf(node("x", type = "CONFLICT_DETECTED"), node("y"), node("z")))
        prune(t, MOBILE).nodes.map { it.id } shouldBe listOf("x")
    }

    // Req 7.2, 7.3
    test("mobile caps at 3 and desktop at 4 kept nodes") {
        val nodes = (1..8).map { node("n$it", "WARNING", w = it / 10.0) }
        prune(topo(nodes), MOBILE).nodes shouldHaveSize 3
        prune(topo(nodes), DESKTOP).nodes shouldHaveSize 4
    }

    // Req 7.3
    test("over the cap: highest criticality_weight wins, ties by ascending id") {
        val nodes = listOf(
            node("d", "WARNING", 0.5), node("b", "WARNING", 0.9), node("a", "WARNING", 0.9),
            node("c", "WARNING", 0.9), node("e", "WARNING", 0.1),
        )
        prune(topo(nodes), MOBILE).nodes.map { it.id }.toSet() shouldBe setOf("a", "b", "c")
    }

    test("over the cap: conflict nodes are kept first even with low weight") {
        val nodes = listOf(
            node("k", "CONFLICT", 0.01),
            node("a", "WARNING", 0.9), node("b", "WARNING", 0.8), node("c", "WARNING", 0.7),
        )
        val kept = prune(topo(nodes), MOBILE).nodes.map { it.id }
        kept shouldHaveSize 3
        kept.contains("k") shouldBe true
        kept.contains("a") shouldBe true
        kept.contains("b") shouldBe true
    }

    // Req 7.4
    test("more conflicts than K_max keeps exactly the conflict nodes") {
        val nodes = (1..5).map { node("c$it", "CONFLICT", 0.2) } + node("hi", "CRITICAL", 1.0)
        val kept = prune(topo(nodes), MOBILE).nodes.map { it.id }
        kept.toSet() shouldBe (1..5).map { "c$it" }.toSet()
    }

    // Req 7.5
    test("no retained node keeps only the highest weight node, tie by ascending id") {
        val t = topo(listOf(node("z", w = 0.5), node("b", w = 0.6), node("a", w = 0.6), node("q", w = 0.1)))
        prune(t, DESKTOP).nodes.map { it.id } shouldBe listOf("a")
    }

    test("empty topology prunes to empty graph") {
        val g = prune(topo(emptyList()), MOBILE)
        g.nodes shouldHaveSize 0
        g.edges shouldHaveSize 0
    }

    // Req 7.6
    test("original edge between kept nodes is preserved without bridge") {
        val t = topo(listOf(node("a", "CRITICAL"), node("b", "CRITICAL")), listOf(edge("a", "b", 0.4)))
        val g = prune(t, MOBILE)
        g.edges shouldHaveSize 1
        g.edges[0].kind shouldBe null
        g.edges[0].weight shouldBe 0.4
    }

    test("path through unkept nodes becomes a single bridge labelled via +k steps with min weight") {
        val t = topo(
            listOf(node("a", "CRITICAL"), node("m1"), node("m2"), node("b", "CRITICAL")),
            listOf(edge("a", "m1", 0.9), edge("m1", "m2", 0.3), edge("m2", "b", 0.8)),
        )
        val g = prune(t, MOBILE)
        g.edges shouldHaveSize 1
        val e = g.edges[0]
        e.source shouldBe "a"
        e.target shouldBe "b"
        e.kind shouldBe "BRIDGE"
        e.label shouldBe "via +2 steps"
        e.k shouldBe 2
        e.viaIds shouldBe listOf("m1", "m2")
        e.weight shouldBe 0.3
    }

    // Req 7.7
    test("bridge picks the path with the largest bottleneck") {
        val t = topo(
            listOf(node("a", "CRITICAL"), node("p"), node("q"), node("b", "CRITICAL")),
            listOf(edge("a", "p", 0.9), edge("p", "b", 0.2), edge("a", "q", 0.6), edge("q", "b", 0.7)),
        )
        val e = prune(t, MOBILE).edges.single()
        e.weight shouldBe 0.6
        e.viaIds shouldBe listOf("q")
    }

    test("equal bottleneck: fewest intermediates wins") {
        val t = topo(
            listOf(node("a", "CRITICAL"), node("x"), node("y"), node("z"), node("b", "CRITICAL")),
            listOf(edge("a", "x", 0.5), edge("x", "y", 0.5), edge("y", "b", 0.5), edge("a", "z", 0.5), edge("z", "b", 0.5)),
        )
        val e = prune(t, MOBILE).edges.single()
        e.viaIds shouldBe listOf("z")
        e.k shouldBe 1
        e.label shouldBe "via +1 steps"
    }

    test("equal bottleneck and length: lexicographically smaller id sequence wins") {
        val t = topo(
            listOf(node("a", "CRITICAL"), node("n2"), node("n1"), node("b", "CRITICAL")),
            listOf(edge("a", "n2", 0.5), edge("n2", "b", 0.5), edge("a", "n1", 0.5), edge("n1", "b", 0.5)),
        )
        prune(t, MOBILE).edges.single().viaIds shouldBe listOf("n1")
    }

    // Req 7.8
    test("temporal timeline bridge carries Allen relations; non temporal does not") {
        val a = node("a", "CRITICAL").copy(validFrom = "2024-01-01T00:00:00Z", validTo = "2024-01-02T00:00:00Z")
        val m = node("m").copy(validFrom = "2024-01-03T00:00:00Z", validTo = "2024-01-04T00:00:00Z")
        val b = node("b", "CRITICAL").copy(validFrom = "2024-01-05T00:00:00Z", validTo = "2024-01-06T00:00:00Z")
        val edges = listOf(edge("a", "m"), edge("m", "b"))
        val timeline = prune(topo(listOf(a, m, b), edges, "TEMPORAL_TIMELINE"), MOBILE).edges.single()
        timeline.allenRelations shouldBe listOf("<")
        prune(topo(listOf(a, m, b), edges, "CAUSAL_DAG"), MOBILE).edges.single().allenRelations shouldBe null
    }

    test("temporal bridge with missing intervals falls back to all 13 relations") {
        val t = topo(
            listOf(node("a", "CRITICAL"), node("m"), node("b", "CRITICAL")),
            listOf(edge("a", "m"), edge("m", "b")),
            "TEMPORAL_TIMELINE",
        )
        prune(t, MOBILE).edges.single().allenRelations!! shouldHaveSize 13
    }

    // Req 7.9
    test("reachability between kept nodes is preserved") {
        val t = topo(
            listOf(node("a", "CRITICAL"), node("m"), node("b", "CRITICAL"), node("c", "CRITICAL")),
            listOf(edge("a", "m"), edge("m", "b")),
        )
        val g = prune(t, MOBILE)
        g.edges.any { it.source == "a" && it.target == "b" } shouldBe true
        g.edges.any { it.target == "c" || it.source == "c" } shouldBe false
    }

    // Req 7.10
    test("pruning twice gives identical output") {
        val nodes = (1..10).map { node("n$it", if (it % 3 == 0) "WARNING" else "NOMINAL", it / 10.0) }
        val edges = (1..9).map { edge("n$it", "n${it + 1}", it / 10.0) }
        val t = topo(nodes, edges)
        prune(t, MOBILE) shouldBe prune(t, MOBILE)
        prune(t, DESKTOP) shouldBe prune(t, DESKTOP)
    }

    // Req 7.11 conflict preservation (property)
    test("every CONFLICT node survives pruning on both devices") {
        val statuses = listOf("NOMINAL", "WARNING", "CRITICAL", "CONFLICT")
        val types = listOf("DIRECT_EXTRACTION", "MULTI_HOP_INFERENCE", "CONFLICT_DETECTED", "SPECULATIVE_EXTRAPOLATION")
        checkAll(
            Arb.list(Arb.element(statuses), 0..20),
            Arb.list(Arb.element(types), 20..20),
            Arb.list(Arb.double(0.0, 1.0), 20..20),
            Arb.list(Arb.int(0..19), 0..40),
        ) { st, ty, wt, es ->
            val nodes = st.mapIndexed { i, s -> node("n$i", s, wt[i], ty[i]) }
            val edges = es.zipWithNext().map { (a, b) -> edge("n$a", "n$b", 0.5) }
            val conflicts = nodes.filter { it.status == "CONFLICT" || it.epistemicType == "CONFLICT_DETECTED" }.map { it.id }
            for (d in listOf(MOBILE, DESKTOP)) {
                prune(topo(nodes, edges), d).nodes.map { it.id } shouldContainAll conflicts
            }
        }
    }

    test("size cap holds unless conflicts exceed it (property)") {
        checkAll(Arb.list(Arb.element(listOf("NOMINAL", "WARNING", "CRITICAL", "CONFLICT")), 1..30)) { st ->
            val nodes = st.mapIndexed { i, s -> node("n$i", s, (i % 10) / 10.0) }
            val conflicts = nodes.count { it.status == "CONFLICT" }
            val m = prune(topo(nodes), MOBILE).nodes.size
            val d = prune(topo(nodes), DESKTOP).nodes.size
            if (conflicts > 3) m shouldBe conflicts else (m <= 3) shouldBe true
            if (conflicts > 4) d shouldBe conflicts else (d <= 4) shouldBe true
        }
    }
})
