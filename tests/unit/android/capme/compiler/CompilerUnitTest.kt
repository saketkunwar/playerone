package com.example.capme.compiler

import com.example.capme.pruner.TopologyEdge
import com.example.capme.pruner.TopologyNode
import com.example.capme.pruner.VisualTopology
import com.example.capme.viewport.Viewport
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import org.junit.jupiter.api.Assertions.assertThrows

class CompilerUnitTest : FunSpec({
    val vp = Viewport(360.0, 780.0, 1.0)
    val cells = listOf(
        "KINETIC_MOBILE", "KINETIC_DESKTOP", "GLANCEABLE_MOBILE", "GLANCEABLE_DESKTOP",
        "DEEP_AUDIT_MOBILE", "DEEP_AUDIT_DESKTOP",
    )

    fun topo() = VisualTopology(
        nodes = listOf(
            TopologyNode("n1", "CRITICAL", 0.9, "DIRECT_EXTRACTION"),
            TopologyNode("n2", "NOMINAL", 0.1, "DIRECT_EXTRACTION"),
        ),
        edges = listOf(TopologyEdge("n1", "n2", 0.5)),
    )

    fun csp(hitl: Boolean = false, withTopo: Boolean = true, derivation: String? = "DIRECT_EXTRACTION") = Csp(
        epistemicSummary = EpistemicSummary(dominantDerivation = derivation),
        spokenProjection = SpokenProjection("Headline", "Say approve"),
        provenanceLedger = listOf(ProvenanceSpan("s1", "Title A", 1.0), ProvenanceSpan("s2", "Title B", 2.0)),
        visualTopology = if (withTopo) topo() else null,
        comparativeMatrix = ComparativeMatrix(
            entities = listOf(MatrixEntity("e1", "E1"), MatrixEntity("e2", "E2", true)),
            attributes = listOf(MatrixAttribute("a1", "A1", 2.0), MatrixAttribute("a2", "A2", 1.0, "ms")),
            cells = listOf(MatrixCell("e2", "a2", 42.0), MatrixCell("e2", "a1", 1.0)),
        ),
        hitlProposal = if (hitl) HitlProposal("why") else null,
    )

    fun kinds(p: RenderPlan) = p.components.map { it.kind }

    test("registry maps all six pairs") {
        RenderCells.of("MODE_1_KINETIC", "MOBILE_PORTRAIT_TOUCH") shouldBe "KINETIC_MOBILE"
        RenderCells.of("MODE_1_KINETIC", "DESKTOP_LANDSCAPE") shouldBe "KINETIC_DESKTOP"
        RenderCells.of("MODE_2_GLANCEABLE", "MOBILE_PORTRAIT_TOUCH") shouldBe "GLANCEABLE_MOBILE"
        RenderCells.of("MODE_2_GLANCEABLE", "DESKTOP_LANDSCAPE") shouldBe "GLANCEABLE_DESKTOP"
        RenderCells.of("MODE_3_DEEP_AUDIT", "MOBILE_PORTRAIT_TOUCH") shouldBe "DEEP_AUDIT_MOBILE"
        RenderCells.of("MODE_3_DEEP_AUDIT", "DESKTOP_LANDSCAPE") shouldBe "DEEP_AUDIT_DESKTOP"
        assertThrows(IllegalArgumentException::class.java) { RenderCells.of("X", "Y") }
    }

    test("active surfaces per cell") {
        activeSurfaces("KINETIC_MOBILE").toList() shouldBe listOf("VOICE")
        activeSurfaces("KINETIC_DESKTOP").toList() shouldBe listOf("VOICE")
        activeSurfaces("GLANCEABLE_MOBILE").toList() shouldBe listOf("VOICE", "TAP")
        activeSurfaces("GLANCEABLE_DESKTOP").toList() shouldBe listOf("VOICE", "TAP")
        activeSurfaces("DEEP_AUDIT_MOBILE").toList() shouldBe listOf("TAP")
        activeSurfaces("DEEP_AUDIT_DESKTOP").toList() shouldBe listOf("DESKTOP_DIFF")
    }

    test("statusColour") {
        statusColour("DIRECT_EXTRACTION") shouldBe "green"
        statusColour("MULTI_HOP_INFERENCE") shouldBe "amber"
        statusColour("SPECULATIVE_EXTRAPOLATION") shouldBe "amber"
        statusColour("CONFLICT_DETECTED") shouldBe "red"
        statusColour(null) shouldBe "grey"
    }

    test("KINETIC cells render an empty plan with no pulse") {
        for (c in listOf("KINETIC_MOBILE", "KINETIC_DESKTOP")) {
            val p = compile(csp(hitl = true), c, vp, CompilerSettings(listOf("VOICE")))
            p shouldBe RenderPlan(c, emptyList(), null, Camera(0.0))
        }
    }

    test("GLANCEABLE_MOBILE components") {
        val p = compile(csp(hitl = true), "GLANCEABLE_MOBILE", vp, CompilerSettings(listOf("VOICE", "TAP")))
        kinds(p) shouldBe listOf("BannerPill", "SubtitleBar", "PrunedStackTD", "HeroKpiCard", "SourceCountBadge", "ThumbDock")
        p.components[0].props["label"] shouldBe "DIRECT EXTRACTION"
        p.components[0].props["colour"] shouldBe "green"
        p.components[3].props["entityId"] shouldBe "e2"
        p.components[3].props["attributeId"] shouldBe "a2"
        p.components[3].props["value"] shouldBe 42.0
        p.components[4].props["text"] shouldBe "[2 Sources Verified]"
        p.components[5].props["controls"] shouldBe listOf("SwipeToApprove", "PinForDesk")
        p.components[5].props["band"] shouldBe mapOf("start" to 0.75, "end" to 0.95)
        p.pulseNodeId shouldBe "n1"
    }

    test("GLANCEABLE_MOBILE with no allowed surface shows only Pin for Desk") {
        val p = compile(csp(hitl = true), "GLANCEABLE_MOBILE", vp, CompilerSettings(emptyList()))
        p.components.last().props["controls"] shouldBe listOf("PinForDesk")
        p.components.last().props["voicePrompt"] shouldBe null
    }

    test("absent optional fields are omitted") {
        val c = csp(withTopo = false).copy(comparativeMatrix = null, provenanceLedger = emptyList())
        val p = compile(c, "GLANCEABLE_MOBILE", vp, CompilerSettings())
        kinds(p) shouldBe listOf("BannerPill", "SubtitleBar")
        p.pulseNodeId shouldBe null
    }

    test("system error CSP gets SYSTEM ERROR label and grey banner") {
        val c = csp(derivation = null).copy(systemError = mapOf("code" to "X"))
        val b = compile(c, "GLANCEABLE_MOBILE", vp, CompilerSettings()).components[0]
        b.props["label"] shouldBe "SYSTEM ERROR"
        b.props["colour"] shouldBe "grey"
    }

    test("DEEP_AUDIT_MOBILE folds nominal nodes and uses TAP approval") {
        val p = compile(csp(hitl = true), "DEEP_AUDIT_MOBILE", vp, CompilerSettings(listOf("TAP")))
        kinds(p) shouldBe listOf("HeaderSummaryBar", "CalloutBox", "FoldedDagTD", "EntityDeck", "EpistemicChips", "InlineDiffCard")
        p.components[2].props["nominalPill"] shouldBe "[+1 Nominal]"
        p.components[3].props["entityIds"] shouldBe listOf("e1", "e2")
        p.components[5].props["approve"] shouldBe "TAP"
        p.pulseNodeId shouldBe null
    }

    test("DEEP_AUDIT_MOBILE omits the diff card and the entity deck when their fields are absent (Req 6.13)") {
        val bare = csp(hitl = false).copy(comparativeMatrix = null)
        val p = compile(bare, "DEEP_AUDIT_MOBILE", vp, CompilerSettings(listOf("TAP")))
        kinds(p) shouldBe listOf("HeaderSummaryBar", "CalloutBox", "FoldedDagTD", "EpistemicChips")
    }

    test("DEEP_AUDIT_MOBILE keeps each component whose own field is present (Req 6.13)") {
        val matrixOnly = compile(csp(hitl = false), "DEEP_AUDIT_MOBILE", vp, CompilerSettings(listOf("TAP")))
        kinds(matrixOnly) shouldBe listOf("HeaderSummaryBar", "CalloutBox", "FoldedDagTD", "EntityDeck", "EpistemicChips")
        val hitlOnly = compile(csp(hitl = true).copy(comparativeMatrix = null), "DEEP_AUDIT_MOBILE", vp, CompilerSettings(listOf("TAP")))
        kinds(hitlOnly) shouldBe listOf("HeaderSummaryBar", "CalloutBox", "FoldedDagTD", "EpistemicChips", "InlineDiffCard")
    }

    test("DEEP_AUDIT_MOBILE without TAP allowed adds PinForDesk") {
        val p = compile(csp(hitl = true), "DEEP_AUDIT_MOBILE", vp, CompilerSettings(listOf("VOICE")))
        p.components.last().kind shouldBe "PinForDesk"
        p.components[5].props["approve"] shouldBe null
    }

    test("GLANCEABLE_DESKTOP components") {
        val p = compile(csp(hitl = true), "GLANCEABLE_DESKTOP", vp, CompilerSettings(listOf("TAP")))
        kinds(p) shouldBe listOf("HudStatusBadge", "HudCaption", "PrunedFlowLR", "DualKpiDeltaCards", "SourceTitleBadge", "HudActionBar")
        p.components[4].props["text"] shouldBe "Title A"
        p.components[5].props["approve"] shouldBe mapOf("key" to "Space", "surface" to "TAP")
    }

    test("DEEP_AUDIT_DESKTOP components") {
        val p = compile(csp(hitl = true), "DEEP_AUDIT_DESKTOP", vp, CompilerSettings(listOf("DESKTOP_DIFF")))
        kinds(p) shouldBe listOf("TelemetryHeader", "ExecutiveBanner", "InteractiveCanvasLR", "SortableMatrix", "SplitInspector", "SplitDiffModal")
        p.components[5].props["approve"] shouldBe "DESKTOP_DIFF"
    }

    test("every cell compiles with the right cell name") {
        for (c in cells) compile(csp(), c, vp, CompilerSettings()).cell shouldBe c
    }

    test("RenderPlan JSON always writes pulseNodeId and omits other nulls") {
        val moshi = Moshi.Builder().add(KotlinJsonAdapterFactory()).build()
        val adapter = RenderPlanJsonAdapter(moshi)
        val plan = RenderPlan("KINETIC_MOBILE", listOf(ComponentSpec("K", "k", mapOf("a" to 1, "s" to "x"))), null, Camera(0.0))
        adapter.toJson(plan) shouldBe
            """{"cell":"KINETIC_MOBILE","components":[{"kind":"K","key":"k","props":{"a":1,"s":"x"}}],"pulseNodeId":null,"camera":{"dy":0.0}}"""
        adapter.toJson(plan.copy(pulseNodeId = "n1")).contains("\"pulseNodeId\":\"n1\"") shouldBe true
        val parsed = moshi.adapter(Any::class.java).fromJson(adapter.toJson(plan)) as Map<*, *>
        parsed.containsKey("pulseNodeId") shouldBe true
        parsed["cell"] shouldBe "KINETIC_MOBILE"
    }
})
