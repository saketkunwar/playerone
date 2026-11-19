package com.example.capme.session

import com.example.capme.agent.wire.AgentCommands
import com.example.capme.agent.wire.AgentWireEnvelope
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

class ApprovalGistTest : FunSpec({
    fun csp(messageId: String, proposalId: String?, headline: String = "The agent wants to: Create a.txt.", prompt: String = "Say approve or decline."): Map<String, Any?> = buildMap {
        put("message_id", messageId)
        put("epistemic_summary", mapOf("earcon_cue" to "PROMPT_HITL"))
        put("spoken_projection", mapOf("bluf_headline" to headline, "voice_options_prompt" to prompt))
        if (proposalId != null) put("hitl_proposal", mapOf("proposal_id" to proposalId))
    }

    fun ready(c: Map<String, Any?>) = AgentWireEnvelope(1, "e-" + c["message_id"], "csp.ready", mapOf("message_id" to c["message_id"], "csp" to c, "render_cell" to "GLANCEABLE_MOBILE"))

    test("the gist of an approval is found by its proposal id and reads as one spoken line") {
        val s = SessionsState().apply(ready(csp("m1", "p1"))).apply(ready(csp("m2", "p2", "The agent wants to: Run ls.")))
        val g = s.approvalGist("p1")!!
        g.headline shouldBe "The agent wants to: Create a.txt."
        g.spoken shouldBe "The agent wants to: Create a.txt. Say approve or decline."
        s.approvalGist("p2")!!.headline shouldBe "The agent wants to: Run ls."
        s.approvalGist("nope") shouldBe null
    }

    test("the latest approval CSP is the most recently released one with a proposal") {
        val s = SessionsState().apply(ready(csp("m1", "p1"))).apply(ready(csp("answer", null, "A normal answer to a question that has twelve words in it, so it is long.")))
        s.latestApprovalGist()!!.messageId shouldBe "m1"
        SessionsState().latestApprovalGist() shouldBe null
    }

    test("a request without a CSP (an older backend) falls back to the summary and raw lines") {
        val approvals = listOf(mapOf("proposal_id" to "p1", "summary" to "Write a.txt", "files" to emptyList<Any?>(), "action_kind" to "COMMAND_EXEC", "lines" to listOf("command: ls")))
        val plain = ApprovalPreview.of(approvals, "p1")!!
        plain.gist shouldBe null
        plain.lines shouldBe listOf("command: ls")
        plain.detail shouldBe "command: ls"
        ApprovalPreview.of(listOf(mapOf("proposal_id" to "p2", "summary" to "x", "files" to listOf(mapOf("path" to "/p/a.txt", "diff" to "+x"))), ), "p2")!!.detail shouldBe "/p/a.txt"
        val withGist = ApprovalPreview.of(approvals, "p1", SessionsState().apply(ready(csp("m1", "p1"))).approvalGist("p1"))!!
        withGist.gist!!.headline shouldBe "The agent wants to: Create a.txt."
    }

    test("what the person says goes out as a voice.transcript for the backend to resolve") {
        val e = AgentCommands.voiceTranscript("approve")
        e.type shouldBe "voice.transcript"
        e.payload shouldBe mapOf("text" to "approve")
    }

    test("a tap is the only answer a phone sends itself: surface TAP") {
        AgentCommands.answer("p1", true).payload["surface"] shouldBe "TAP"
    }
})
