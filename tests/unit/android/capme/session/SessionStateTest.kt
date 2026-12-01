package com.example.capme.session

import com.example.capme.agent.AgentViewCompiler
import com.example.capme.agent.wire.AgentWireEnvelope
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private const val SID = "s1"
private fun env(type: String, payload: Map<String, Any?>, ts: Long? = 5) = AgentWireEnvelope(1, "i", type, payload, ts)
private fun session(status: String, caps: Map<String, Any?>? = null, hold: Int? = null) =
    env("agent.session", mapOf("session" to buildMap<String, Any?> {
        put("agent_session_id", SID); put("project_id", "p1"); put("status", status)
        if (caps != null) put("capabilities", caps)
        if (hold != null) put("hold", hold)
    }))
private fun event(seq: Int, kind: String, payload: Map<String, Any?>) =
    env("agent.event", mapOf("agent_session_id" to SID, "seq" to seq, "event" to mapOf("kind" to kind, "payload" to payload)))
private fun request(id: String, surfaces: List<String>, view: Map<String, Any?>? = null) =
    env("hitl.request", buildMap {
        put("agent_session_id", SID); put("proposal_id", id); put("summary", "write"); put("allowed_surfaces", surfaces)
        if (view != null) put("action", mapOf("kind" to "FILE_WRITE", "view" to view))
    })

private fun SessionsState.plan(cell: String) =
    AgentViewCompiler.compile(viewInput(SID, cell, 400.0, 800.0, 2.0)!!)

class SessionStateTest : FunSpec({
    test("the hold of an agent.session message reaches the entry and clears when it is resolved") {
        val held = SessionsState().apply(session("IDLE", hold = 2))
        held.sessions[SID]!!.hold shouldBe 2
        held.apply(session("IDLE", hold = 0)).sessions[SID]!!.hold shouldBe 0
        held.apply(session("IDLE")).sessions[SID]!!.hold shouldBe 0
    }

    test("status words and colours match the desk") {
        val words = listOf("STARTING", "RUNNING", "WAITING_ON_USER", "IDLE", "STALLED", "INTERRUPTED", "SUSPENDED", "FAILED", "CLOSED")
        words.map { com.example.capme.ui.UiText.sessionStatus(it) } shouldBe
            listOf("Starting", "Working", "Needs you", "Finished", "Stalled", "Interrupted", "Sleeping", "Failed", "Closed")
        com.example.capme.ui.UiText.statusKind("RUNNING") shouldBe com.example.capme.ui.StatusKind.WORKING
        com.example.capme.ui.UiText.statusKind("IDLE") shouldBe com.example.capme.ui.StatusKind.DONE
        com.example.capme.ui.UiText.statusKind("WAITING_ON_USER") shouldBe com.example.capme.ui.StatusKind.WARN
        com.example.capme.ui.UiText.statusKind("FAILED") shouldBe com.example.capme.ui.StatusKind.BAD
        com.example.capme.ui.UiText.statusKind("SUSPENDED") shouldBe com.example.capme.ui.StatusKind.NEUTRAL
    }

    test("an open hold shows Review needed unless the agent is working or the session has ended") {
        val ui = com.example.capme.ui.UiText
        ui.sessionStatus("IDLE", 1) shouldBe "Review needed"
        ui.statusKind("SUSPENDED", 1) shouldBe com.example.capme.ui.StatusKind.WARN
        ui.sessionStatus("RUNNING", 1) shouldBe "Working"
        ui.sessionStatus("FAILED", 1) shouldBe "Failed"
        ui.projectStatus(null) shouldBe "Ready"
        ui.projectStatus("IDLE", 1) shouldBe "Review needed"
        ui.projectStatus("RUNNING") shouldBe "Working"
    }

    test("agent.session creates the entry with its capabilities") {
        val s = SessionsState().apply(session("IDLE", mapOf("usage" to true, "modes" to false)))
        s.sessions[SID]!!.caps shouldBe SessionCaps(usage = true)
        SessionControls.of(s.sessions[SID]!!) shouldBe SessionControls(stop = false, prompt = true, usage = true, modes = emptyList())
    }

    test("a backend that advertises nothing hides every optional control") {
        val c = SessionControls.of(SessionsState().apply(session("RUNNING")).sessions[SID]!!)
        c.usage shouldBe false
        c.modes shouldBe emptyList()
        c.stop shouldBe true
    }

    test("modes show only when advertised and non-empty") {
        val caps = mapOf("modes" to true, "available_modes" to listOf("plan", "code"))
        SessionControls.of(SessionsState().apply(session("IDLE", caps)).sessions[SID]!!).modes shouldBe listOf("plan", "code")
    }

    test("closed and failed sessions take no prompt and no stop") {
        for (st in listOf("CLOSED", "FAILED")) {
            val c = SessionControls.of(SessionsState().apply(session(st)).sessions[SID]!!)
            c.prompt shouldBe false
            c.stop shouldBe false
        }
    }

    test("message chunks build the turn and TURN_END closes it") {
        var s = SessionsState().apply(session("RUNNING"))
        s = s.apply(event(1, "MESSAGE_CHUNK", mapOf("text" to "he"))).apply(event(2, "MESSAGE_CHUNK", mapOf("text" to "llo")))
        s.sessions[SID]!!.turns.single()["agent_text"] shouldBe "hello"
        s = s.apply(event(3, "TURN_END", emptyMap()))
        s.sessions[SID]!!.turnOpen shouldBe false
        s.sessions[SID]!!.turnsEnded shouldBe 1
    }

    test("an approval from hitl.request fills the dock and withdrawn clears it") {
        var s = SessionsState().apply(session("AWAITING_APPROVAL")).apply(request("a1", listOf("TAP")))
        GlanceModel.from(s.plan("GLANCEABLE_MOBILE")).dockProposalId shouldBe "a1"
        GlanceModel.from(s.plan("GLANCEABLE_MOBILE")).pendingApprovals shouldBe 1
        s = s.apply(env("hitl.request.withdrawn", mapOf("proposal_id" to "a1")))
        GlanceModel.from(s.plan("GLANCEABLE_MOBILE")).dockProposalId shouldBe null
    }

    test("a FILE_WRITE view becomes a file with its diff, another action keeps its lines") {
        val s = SessionsState().apply(session("RUNNING"))
            .apply(request("a1", listOf("TAP"), mapOf("kind" to "FILE_WRITE", "lines" to listOf("a.txt", "-x", "+y"))))
        @Suppress("UNCHECKED_CAST")
        val files = s.sessions[SID]!!.approvals.single()["files"] as List<Map<String, Any?>>
        files.single() shouldBe mapOf("path" to "a.txt", "diff" to "-x\n+y")
        val t = SessionsState().apply(session("RUNNING"))
            .apply(request("a2", listOf("TAP"), mapOf("kind" to "SHELL", "lines" to listOf("ls"))))
        t.sessions[SID]!!.approvals.single()["lines"] shouldBe listOf("ls")
    }

    test("answering drops the approval and records the decision") {
        val s = SessionsState().apply(session("RUNNING")).apply(request("a1", listOf("TAP"))).answered("a1", true)
        s.sessions[SID]!!.approvals shouldBe emptyList()
        val deep = s.plan("DEEP_AUDIT_MOBILE")
        @Suppress("UNCHECKED_CAST")
        val items = (deep.first { it["type"] == "Timeline" }["items"] as List<Map<String, Any?>>)
        items.last { it["type"] == "Decision" }["outcome"] shouldBe "APPROVED"
    }

    test("facts fill the counters") {
        val facts = mapOf("rows" to listOf(mapOf("label" to "Files changed", "value" to "2")),
            "files_changed" to listOf("a", "b"), "ungated" to listOf("rm x"), "presenter_message_id" to null)
        val s = SessionsState().apply(session("IDLE", hold = 1)).apply(event(1, "MESSAGE_CHUNK", mapOf("text" to "x")))
            .apply(event(2, "TURN_END", emptyMap()))
            .apply(env("agent.facts", mapOf("agent_session_id" to SID, "turn_index" to 1, "facts" to facts)))
        val g = GlanceModel.from(s.plan("GLANCEABLE_MOBILE"))
        g.filesChanged shouldBe 2
        g.ungated shouldBe 1
    }

    test("a reviewed ungated action no longer counts") {
        val facts = mapOf("rows" to emptyList<Any>(), "files_changed" to emptyList<String>(),
            "ungated" to listOf("rm x", "ls"), "presenter_message_id" to null)
        val s = SessionsState().apply(session("IDLE", hold = 0)).apply(event(1, "TURN_END", emptyMap()))
            .apply(env("agent.facts", mapOf("agent_session_id" to SID, "turn_index" to 1, "facts" to facts)))
        GlanceModel.from(s.plan("GLANCEABLE_MOBILE")).ungated shouldBe 0
        val open = SessionsState().apply(session("IDLE", hold = 1)).apply(event(1, "TURN_END", emptyMap()))
            .apply(env("agent.facts", mapOf("agent_session_id" to SID, "turn_index" to 1, "facts" to facts)))
        GlanceModel.from(open.plan("GLANCEABLE_MOBILE")).ungated shouldBe 1
    }

    test("at a glance an older turn's answer is not shown once the newest turn has none") {
        val csp = mapOf("message_id" to "m1", "epistemic_summary" to mapOf("dominant_derivation" to "d"),
            "spoken_projection" to mapOf("bluf_headline" to "Old answer"))
        val s = SessionsState().apply(session("IDLE")).apply(event(1, "TURN_END", emptyMap()))
            .apply(env("agent.facts", mapOf("agent_session_id" to SID, "turn_index" to 1,
                "facts" to mapOf("rows" to emptyList<Any>(), "presenter_message_id" to "m1"))))
            .apply(env("csp.ready", mapOf("csp" to csp)))
            .apply(env("agent.facts", mapOf("agent_session_id" to SID, "turn_index" to 2,
                "facts" to mapOf("rows" to emptyList<Any>(), "presenter_message_id" to null))))
        GlanceModel.from(s.plan("GLANCEABLE_MOBILE")).headline shouldBe ""
        latestAnswer(s.sessions[SID]!!, s) shouldBe null
    }

    test("a presenter csp is the headline of its turn") {
        val csp = mapOf("message_id" to "m1", "epistemic_summary" to mapOf("dominant_derivation" to "d"),
            "spoken_projection" to mapOf("bluf_headline" to "All done"))
        val s = SessionsState().apply(session("IDLE")).apply(event(1, "TURN_END", emptyMap()))
            .apply(env("agent.facts", mapOf("agent_session_id" to SID, "turn_index" to 1,
                "facts" to mapOf("rows" to emptyList<Any>(), "presenter_message_id" to "m1"))))
            .apply(env("csp.ready", mapOf("csp" to csp)))
        GlanceModel.from(s.plan("GLANCEABLE_MOBILE")).headline shouldBe "All done"
    }

    test("tracker orders events and asks for a gap") {
        val t = SessionTracker()
        t.apply(session("RUNNING"))
        t.apply(event(1, "MESSAGE_CHUNK", mapOf("text" to "a"))) shouldBe emptyList()
        val out = t.apply(event(3, "MESSAGE_CHUNK", mapOf("text" to "c")))
        out.single().payload shouldBe mapOf("agent_session_id" to SID, "from_seq" to 2)
        t.apply(event(2, "MESSAGE_CHUNK", mapOf("text" to "b")))
        t.apply(event(3, "MESSAGE_CHUNK", mapOf("text" to "c")))
        t.state.sessions[SID]!!.turns.single()["agent_text"] shouldBe "abc"
    }

    test("a notice keeps its code except timing codes") {
        SessionsState().apply(env("notice", mapOf("code" to "SESSION_NOT_FOUND"))).notice shouldBe "SESSION_NOT_FOUND"
        SessionsState().apply(env("notice", mapOf("code" to "SPEECH_STARTED"))).notice shouldBe null
    }
})
