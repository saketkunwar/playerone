package capme.vanilla.`25_4`

import com.example.capme.compiler.ComparativeMatrix
import com.example.capme.compiler.CompilerSettings
import com.example.capme.compiler.Csp
import com.example.capme.compiler.EpistemicSummary
import com.example.capme.compiler.HitlProposal
import com.example.capme.compiler.MatrixAttribute
import com.example.capme.compiler.MatrixCell
import com.example.capme.compiler.MatrixEntity
import com.example.capme.compiler.ProvenanceSpan
import com.example.capme.compiler.RenderCells
import com.example.capme.compiler.SpokenProjection
import com.example.capme.compiler.activeSurfaces
import com.example.capme.compiler.approvalSurfaces
import com.example.capme.compiler.compile
import com.example.capme.compiler.statusColour
import com.example.capme.pruner.TopologyEdge
import com.example.capme.pruner.TopologyNode
import com.example.capme.pruner.VisualTopology
import com.example.capme.viewport.Viewport
import io.kotest.assertions.throwables.shouldThrow
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private val VPORT = Viewport(400.0, 800.0, 2.0)

private fun csp(
    derivation: String? = "DIRECT_EXTRACTION",
    topology: VisualTopology? = null,
    matrix: ComparativeMatrix? = null,
    hitl: HitlProposal? = null,
    ledger: List<ProvenanceSpan> = emptyList(),
) = Csp(
    epistemicSummary = EpistemicSummary(dominantDerivation = derivation),
    spokenProjection = SpokenProjection("Headline", "Approve?"),
    provenanceLedger = ledger,
    visualTopology = topology,
    comparativeMatrix = matrix,
    hitlProposal = hitl,
)

private val TOPO = VisualTopology(
    nodes = listOf(TopologyNode("a", "CRITICAL", 0.9, "DIRECT_EXTRACTION"), TopologyNode("b", "NOMINAL", 0.1, "DIRECT_EXTRACTION")),
    edges = listOf(TopologyEdge("a", "b", 0.5)),
)

class CompilerVanillaTest : FunSpec({

    // Req 6.1
    test("render cell table maps all six pairs") {
        RenderCells.of("MODE_1_KINETIC", "MOBILE_PORTRAIT_TOUCH") shouldBe "KINETIC_MOBILE"
        RenderCells.of("MODE_1_KINETIC", "DESKTOP_LANDSCAPE") shouldBe "KINETIC_DESKTOP"
        RenderCells.of("MODE_2_GLANCEABLE", "MOBILE_PORTRAIT_TOUCH") shouldBe "GLANCEABLE_MOBILE"
        RenderCells.of("MODE_2_GLANCEABLE", "DESKTOP_LANDSCAPE") shouldBe "GLANCEABLE_DESKTOP"
        RenderCells.of("MODE_3_DEEP_AUDIT", "MOBILE_PORTRAIT_TOUCH") shouldBe "DEEP_AUDIT_MOBILE"
        RenderCells.of("MODE_3_DEEP_AUDIT", "DESKTOP_LANDSCAPE") shouldBe "DEEP_AUDIT_DESKTOP"
    }

    test("unknown pair is rejected") {
        shouldThrow<IllegalArgumentException> { RenderCells.of("MODE_9", "DESKTOP_LANDSCAPE") }
    }

    // Req 6.5
    test("kinetic cells render zero visual components") {
        for (cell in listOf("KINETIC_MOBILE", "KINETIC_DESKTOP")) {
            compile(csp(topology = TOPO, hitl = HitlProposal("r")), cell, VPORT, CompilerSettings(listOf("VOICE", "TAP"))).components shouldBe emptyList()
        }
    }

    // Req 6.10
    test("status colours") {
        statusColour("DIRECT_EXTRACTION") shouldBe "green"
        statusColour("MULTI_HOP_INFERENCE") shouldBe "amber"
        statusColour("SPECULATIVE_EXTRAPOLATION") shouldBe "amber"
        statusColour("CONFLICT_DETECTED") shouldBe "red"
        statusColour(null) shouldBe "grey"
    }

    // Req 6.11
    test("active surfaces per cell") {
        activeSurfaces("KINETIC_MOBILE").toList() shouldBe listOf("VOICE")
        activeSurfaces("KINETIC_DESKTOP").toList() shouldBe listOf("VOICE")
        activeSurfaces("GLANCEABLE_MOBILE").toSet() shouldBe setOf("VOICE", "TAP")
        activeSurfaces("GLANCEABLE_DESKTOP").toSet() shouldBe setOf("VOICE", "TAP")
        activeSurfaces("DEEP_AUDIT_MOBILE").toList() shouldBe listOf("TAP")
        activeSurfaces("DEEP_AUDIT_DESKTOP").toList() shouldBe listOf("DESKTOP_DIFF")
    }

    test("approval surfaces are the active surfaces that are allowed") {
        approvalSurfaces("GLANCEABLE_MOBILE", listOf("TAP", "DESKTOP_DIFF")) shouldBe listOf("TAP")
        approvalSurfaces("DEEP_AUDIT_MOBILE", listOf("VOICE")) shouldBe emptyList<String>()
    }

    // Req 6.6
    test("glanceable mobile components") {
        val c = csp(
            topology = TOPO, hitl = HitlProposal("why"),
            ledger = listOf(ProvenanceSpan("s1", "T1", 0.0), ProvenanceSpan("s2", "T2", 1.0)),
            matrix = ComparativeMatrix(
                listOf(MatrixEntity("e1", "E1", true)),
                listOf(MatrixAttribute("m1", "M1", 1.0)),
                listOf(MatrixCell("e1", "m1", 5)),
            ),
        )
        val plan = compile(c, "GLANCEABLE_MOBILE", VPORT, CompilerSettings(listOf("VOICE", "TAP")))
        plan.cell shouldBe "GLANCEABLE_MOBILE"
        plan.components.map { it.kind } shouldBe listOf("BannerPill", "SubtitleBar", "PrunedStackTD", "HeroKpiCard", "SourceCountBadge", "ThumbDock")
        plan.components.first { it.kind == "SourceCountBadge" }.props["text"] shouldBe "[2 Sources Verified]"
        val band = plan.components.first { it.kind == "ThumbDock" }.props["band"] as Map<*, *>
        band["start"] shouldBe 0.75
        band["end"] shouldBe 0.95
    }

    test("glanceable mobile without optional fields omits their components") {
        val plan = compile(csp(), "GLANCEABLE_MOBILE", VPORT, CompilerSettings())
        plan.components.map { it.kind } shouldBe listOf("BannerPill", "SubtitleBar")
    }

    // Req 6.12
    test("glanceable mobile with no allowed surface renders only Pin for Desk") {
        val plan = compile(csp(hitl = HitlProposal("r")), "GLANCEABLE_MOBILE", VPORT, CompilerSettings())
        val dock = plan.components.first { it.kind == "ThumbDock" }
        dock.props["controls"] shouldBe listOf("PinForDesk")
        dock.props["voicePrompt"] shouldBe null
    }

    // Req 6.7
    test("glanceable desktop components and key bindings") {
        val c = csp(
            topology = TOPO, hitl = HitlProposal("why"),
            ledger = listOf(ProvenanceSpan("s1", "Title One", 3.0)),
            matrix = ComparativeMatrix(
                listOf(MatrixEntity("e1", "E1", true), MatrixEntity("e2", "E2")),
                listOf(MatrixAttribute("m1", "M1", 1.0)),
                listOf(MatrixCell("e1", "m1", 5), MatrixCell("e2", "m1", 3)),
            ),
        )
        val plan = compile(c, "GLANCEABLE_DESKTOP", VPORT, CompilerSettings(listOf("TAP")))
        plan.components.map { it.kind } shouldBe
            listOf("HudStatusBadge", "HudCaption", "PrunedFlowLR", "DualKpiDeltaCards", "SourceTitleBadge", "HudActionBar")
        plan.components.first { it.kind == "SourceTitleBadge" }.props["text"] shouldBe "Title One"
        val bar = plan.components.first { it.kind == "HudActionBar" }
        (bar.props["approve"] as Map<*, *>)["key"] shouldBe "Space"
        (bar.props["pin"] as Map<*, *>)["key"] shouldBe "P"
    }

    // Req 6.8
    test("deep audit mobile collapses nominal nodes into a pill") {
        val plan = compile(csp(topology = TOPO), "DEEP_AUDIT_MOBILE", VPORT, CompilerSettings())
        plan.components.first { it.kind == "FoldedDagTD" }.props["nominalPill"] shouldBe "[+1 Nominal]"
    }

    test("deep audit mobile approve control only when TAP is allowed") {
        val withTap = compile(csp(hitl = HitlProposal("r")), "DEEP_AUDIT_MOBILE", VPORT, CompilerSettings(listOf("TAP")))
        withTap.components.first { it.kind == "InlineDiffCard" }.props["approve"] shouldBe "TAP"
        val without = compile(csp(hitl = HitlProposal("r")), "DEEP_AUDIT_MOBILE", VPORT, CompilerSettings())
        without.components.first { it.kind == "InlineDiffCard" }.props["approve"] shouldBe null
        without.components.any { it.kind == "PinForDesk" } shouldBe true
    }

    // Req 6.13: absent optional field => its component is omitted
    test("deep audit mobile without hitl_proposal renders no diff card") {
        val kinds = compile(csp(), "DEEP_AUDIT_MOBILE", VPORT, CompilerSettings(listOf("TAP"))).components.map { it.kind }
        kinds.contains("InlineDiffCard") shouldBe false
    }

    test("deep audit mobile without comparative_matrix renders no entity deck") {
        val kinds = compile(csp(), "DEEP_AUDIT_MOBILE", VPORT, CompilerSettings()).components.map { it.kind }
        kinds.contains("EntityDeck") shouldBe false
    }

    // Req 6.9
    test("deep audit desktop components and diff modal approval") {
        val c = csp(
            derivation = "MULTI_HOP_INFERENCE", topology = TOPO, hitl = HitlProposal("why"),
            ledger = listOf(ProvenanceSpan("s1", "T", 0.0)),
            matrix = ComparativeMatrix(listOf(MatrixEntity("e1", "E1")), listOf(MatrixAttribute("m1", "M1", 1.0))),
        )
        val plan = compile(c, "DEEP_AUDIT_DESKTOP", VPORT, CompilerSettings(listOf("DESKTOP_DIFF")))
        plan.components.map { it.kind } shouldBe
            listOf("TelemetryHeader", "ExecutiveBanner", "InteractiveCanvasLR", "SortableMatrix", "SplitInspector", "SplitDiffModal")
        plan.components.first { it.kind == "SplitDiffModal" }.props["approve"] shouldBe "DESKTOP_DIFF"
    }

    // Req 6.12
    test("deep audit desktop with no allowed surface renders only Pin for Desk as a control") {
        val plan = compile(csp(hitl = HitlProposal("why")), "DEEP_AUDIT_DESKTOP", VPORT, CompilerSettings())
        plan.components.any { it.kind == "PinForDesk" } shouldBe true
        plan.components.first { it.kind == "SplitDiffModal" }.props["approve"] shouldBe null
    }

    test("compile is deterministic") {
        val c = csp(topology = TOPO, hitl = HitlProposal("r"))
        val s = CompilerSettings(listOf("TAP", "VOICE"))
        compile(c, "GLANCEABLE_MOBILE", VPORT, s) shouldBe compile(c, "GLANCEABLE_MOBILE", VPORT, s)
    }
})
