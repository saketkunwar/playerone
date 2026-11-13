package com.example.capme.session

import com.example.capme.agent.AgentViewCompiler
import com.example.capme.agent.wire.agentPayloadValid
import com.example.capme.agent.wire.parseAgentEnvelope
import com.example.capme.agent.wire.serializeAgentEnvelope
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

class SessionViewModelTest : FunSpec({
    test("desk.open.request is valid and round-trips") {
        val e = DeskCommands.openOnDesk("s1", 3, id = "m1")
        e.type shouldBe "desk.open.request"
        agentPayloadValid(e.type, e.payload) shouldBe true
        parseAgentEnvelope(serializeAgentEnvelope(e)).payload["turn_index"].let { (it as Number).toInt() } shouldBe 3
        DeskCommands.openOnDesk("s1", -2).payload["turn_index"] shouldBe 0
    }
    test("GlanceModel reads the compiled glance plan") {
        val input = mapOf(
            "render_cell" to "GLANCEABLE_MOBILE",
            "session" to mapOf("status" to "AWAITING_APPROVAL"),
            "turns" to listOf(mapOf("turn_id" to "t1")),
            "csp_by_turn" to mapOf("t1" to mapOf("bluf_headline" to "Tests pass")),
            "facts_by_turn" to mapOf("t1" to mapOf("files_changed" to listOf("a", "b"), "ungated" to listOf("rm"))),
            "check_runs" to listOf(mapOf("status" to "PASS"), mapOf("status" to "FAIL"), mapOf("status" to "STALE")),
            "pending_approvals" to listOf(
                mapOf("proposal_id" to "p-web", "created_at" to "1", "allowed_surfaces" to listOf("VOICE")),
                mapOf("proposal_id" to "p-tap", "created_at" to "2", "allowed_surfaces" to listOf("TAP")),
            ),
            "viewport" to mapOf("widthPx" to 1080, "heightPx" to 2200, "density" to 3),
        )
        val g = GlanceModel.from(AgentViewCompiler.compile(input))
        g.statusText shouldBe "Waiting for your approval"
        g.headline shouldBe "Tests pass"
        g.counters() shouldBe listOf(
            "Files changed" to 2, "Pending approvals" to 2, "Ungated actions" to 1,
            "Checks passing" to 1, "Checks failing" to 1, "Checks stale" to 1,
        )
        g.dockProposalId shouldBe "p-tap"
    }
    test("no dock without a TAP approval") {
        GlanceModel.from(listOf(mapOf("type" to "StatusLabel", "text" to "Idle"))).dockProposalId shouldBe null
    }
    test("unified diff lines are classified") {
        UnifiedDiff.classify("--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n z").map { it.kind } shouldBe listOf(
            DiffLineKind.HUNK, DiffLineKind.HUNK, DiffLineKind.HUNK,
            DiffLineKind.REMOVED, DiffLineKind.ADDED, DiffLineKind.CONTEXT,
        )
        UnifiedDiff.classify("") shouldBe emptyList()
    }
})
