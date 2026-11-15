package com.example.capme.projects

import com.example.capme.agent.AgentViewCompiler
import com.example.capme.connect.Connection
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import io.kotest.matchers.string.shouldContain
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableSharedFlow

private class RealSocket : BridgeSocket {
    val frames = MutableSharedFlow<String>(extraBufferCapacity = 256)
    override val incomingRaw get() = frames
    override fun connect(address: String, token: String) {}
    override fun disconnect() {}
    override fun send(type: String, payload: Map<String, Any?>): Boolean = true
}

/**
 * Frames captured unchanged from the live backend (fake ACP agent): start (kiro acp), subscribe,
 * prompt "hi" (reply, turn end, facts), then a second prompt that asks for approval (hitl.request).
 */
private val REAL_FRAMES = listOf(
    """{"v":1,"id":"e81f3f25-c873-4fb3-befa-fe6745172850","type":"agent.session","ts":1794733891838,"payload":{"session":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","backend_session_id":"fake-session-1","project_id":"0d9d80ea-c863-4364-996d-93de954ea66d","backend":"kiro","mode":null,"title":"","status":"IDLE","created_at":1794733891798,"last_activity_at":1794733891838,"capabilities":{"tools":true,"permissions":true,"resume":true,"modes":true,"usage":true,"available_modes":[]}}}}""",
    """{"v":1,"id":"3ce04a2c-49fe-471b-848e-33bf99570641","type":"agent.event","ts":1794733891839,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":1,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":0,"seq":1,"received_at":1794733891837,"kind":"STATUS","payload":{"status":"IDLE"}}}}""",
    """{"v":1,"id":"8b48718c-e1e0-4c30-bba1-26c7756abd0d","type":"agent.event","ts":1794733891840,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":2,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":0,"seq":2,"received_at":1794733891838,"kind":"STATUS","payload":{"status":"IDLE"}}}}""",
    """{"v":1,"id":"8c2a1e54-0725-4b69-804e-b00038a1a76b","type":"agent.event","ts":1794733898881,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":3,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":0,"seq":3,"received_at":1794733898881,"kind":"STATUS","payload":{"status":"RUNNING"}}}}""",
    """{"v":1,"id":"a052f62e-f414-41e3-9299-ae58232a6d0a","type":"agent.session","ts":1794733898882,"payload":{"session":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","backend_session_id":"fake-session-1","project_id":"0d9d80ea-c863-4364-996d-93de954ea66d","backend":"kiro","mode":null,"title":"hi","status":"RUNNING","created_at":1794733891798,"last_activity_at":1794733898880,"capabilities":{"tools":true,"permissions":true,"resume":true,"modes":true,"usage":true,"available_modes":[]}}}}""",
    """{"v":1,"id":"f13aea84-5c0c-4b75-80cf-afbf2bf63724","type":"agent.event","ts":1794733898885,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":4,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":1,"seq":4,"received_at":1794733898883,"kind":"MESSAGE_CHUNK","payload":{"text":"Hello from the fake agent."}}}}""",
    """{"v":1,"id":"9e7609af-0e4f-444d-b59f-cf58a9c18948","type":"agent.event","ts":1794733898886,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":5,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":1,"seq":5,"received_at":1794733898883,"kind":"TURN_END","payload":{"stop_reason":"END_TURN"}}}}""",
    """{"v":1,"id":"34308d6a-675d-455c-90fa-aea641a837e1","type":"agent.facts","ts":1794733898910,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":1,"facts":{"rows":[{"label":"Stop reason","value":"END_TURN"},{"label":"Approved","value":"0"},{"label":"Declined","value":"0"},{"label":"Deferred","value":"0"},{"label":"Files changed","value":"0"},{"label":"Commands","value":"0"},{"label":"Checks","value":"0"},{"label":"Ungated actions","value":"0"},{"label":"Credits","value":"unreported"},{"label":"Tokens","value":"? in, ? out"},{"label":"Duration","value":"unreported"}],"files_changed":[],"ungated":[],"stop_reason":"END_TURN","presenter_status":"SKIPPED","presenter_message_id":null}}}""",
    """{"v":1,"id":"74e40454-d4ec-482b-b5ab-6fcc3dc36324","type":"agent.facts","ts":1794733898919,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":1,"facts":{"rows":[{"label":"Stop reason","value":"END_TURN"},{"label":"Approved","value":"0"},{"label":"Declined","value":"0"},{"label":"Deferred","value":"0"},{"label":"Files changed","value":"0"},{"label":"Commands","value":"0"},{"label":"Checks","value":"0"},{"label":"Ungated actions","value":"0"},{"label":"Credits","value":"unreported"},{"label":"Tokens","value":"? in, ? out"},{"label":"Duration","value":"unreported"}],"files_changed":[],"ungated":[],"stop_reason":"END_TURN","presenter_status":"SKIPPED","presenter_message_id":null}}}""",
    """{"v":1,"id":"9f24dfec-e25c-444a-8183-eb62b2f9457d","type":"agent.event","ts":1794733898920,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":6,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":0,"seq":6,"received_at":1794733898918,"kind":"STATUS","payload":{"status":"IDLE"}}}}""",
    """{"v":1,"id":"e2bc84cf-e258-40c7-be69-6f196758a39c","type":"agent.session","ts":1794733898921,"payload":{"session":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","backend_session_id":"fake-session-1","project_id":"0d9d80ea-c863-4364-996d-93de954ea66d","backend":"kiro","mode":null,"title":"hi","status":"IDLE","created_at":1794733891798,"last_activity_at":1794733898918,"capabilities":{"tools":true,"permissions":true,"resume":true,"modes":true,"usage":true,"available_modes":[]}}}}""",
    """{"v":1,"id":"c319b300-4ecc-41a3-b32e-1518c2c4a3ca","type":"agent.event","ts":1794733904946,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":7,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":0,"seq":7,"received_at":1794733904946,"kind":"STATUS","payload":{"status":"RUNNING"}}}}""",
    """{"v":1,"id":"5dc35443-6ad6-4e74-85ee-3379c66d02ca","type":"agent.session","ts":1794733904947,"payload":{"session":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","backend_session_id":"fake-session-1","project_id":"0d9d80ea-c863-4364-996d-93de954ea66d","backend":"kiro","mode":null,"title":"hi","status":"RUNNING","created_at":1794733891798,"last_activity_at":1794733904946,"capabilities":{"tools":true,"permissions":true,"resume":true,"modes":true,"usage":true,"available_modes":[]}}}}""",
    """{"v":1,"id":"ea33fb76-9097-437e-96c0-aed296d82267","type":"agent.event","ts":1794733904950,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":8,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":2,"seq":8,"received_at":1794733904948,"kind":"PERMISSION_REQUEST","payload":{"request_id":5,"tool_call":{"toolCallId":"tc-1","title":"ls -la","kind":"execute","rawInput":{"command":"ls -la"},"locations":null,"content":null},"options":[{"optionId":"accept","kind":"allow_once"},{"optionId":"always-accept","kind":"allow_always"},{"optionId":"reject","kind":"reject_once"},{"optionId":"always-reject","kind":"reject_always"}],"_meta":null}}}}""",
    """{"v":1,"id":"1f415f5f-baa7-4da3-b506-d434534101c9","type":"hitl.request","ts":1794733904952,"payload":{"proposal_id":"5d0880fe-cbbc-4c13-a8d0-e33103652e7c","message_id":null,"risk_tier":"HIGH_CRITICAL","reversible":0.0,"summary":"The agent asks to run the command ls -la in .. Digest 77650a48cdd4.","allowed_surfaces":["DESKTOP_DIFF"],"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","action":{"kind":"COMMAND_EXEC","target_resource":"ls -la","target_scope":".","view":{"kind":"COMMAND_EXEC","lines":["command: ls -la","cwd: /tmp/capme-run/proj"]}}}}""",
    """{"v":1,"id":"3ac52542-e35e-4cf0-a62b-5fbdec9d97f4","type":"agent.event","ts":1794733904952,"payload":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","seq":9,"event":{"agent_session_id":"b720f93a-b60b-4432-a732-51239bf9c4be","turn_index":2,"seq":9,"received_at":1794733904948,"kind":"MESSAGE_CHUNK","payload":{"text":"I want to run ls -la. Please approve."}}}}""",
)
private const val SID = "b720f93a-b60b-4432-a732-51239bf9c4be"

class RealBackendFramesTest : FunSpec({
    fun replay(): ProjectsClient {
        val socket = RealSocket()
        val c = ProjectsClient(CoroutineScope(Dispatchers.Unconfined + Job()), socket)
        c.start(Connection("https://h:1", "tok"))
        REAL_FRAMES.forEach { socket.frames.tryEmit(it) }
        return c
    }

    test("the reply text reaches the details view") {
        val s = replay().sessions.value
        AgentViewCompiler.compile(s.viewInput(SID, "DEEP_AUDIT_MOBILE", 400.0, 800.0, 2.0)!!).toString() shouldContain "Hello from the fake agent."
    }

    test("the reply text reaches the glance view (no Presenter: headline is empty, so the page shows the agent text)") {
        val s = replay().sessions.value
        val plan = AgentViewCompiler.compile(s.viewInput(SID, "GLANCEABLE_MOBILE", 400.0, 800.0, 2.0)!!)
        val text = com.example.capme.session.glanceFallbackText(plan, s.sessions[SID]!!.turns)
        text!! shouldContain "I want to run ls -la."  // the latest turn
        text shouldContain "unverified"
    }

    test("a plan with a headline gets no fallback text") {
        com.example.capme.session.glanceFallbackText(
            listOf(mapOf("type" to "Headline", "text" to "Done")),
            listOf(mapOf("agent_text" to "x")),
        ) shouldBe null
    }

    test("the turn end is recorded") {
        replay().sessions.value.sessions[SID]!!.turnsEnded shouldBe 1
    }

    test("the approval request becomes a card on the session") {
        val e = replay().sessions.value.sessions[SID]!!
        e.approvals.size shouldBe 1
        e.approvals[0]["summary"].toString() shouldContain "ls -la"
    }

    test("facts for the finished turn arrive") {
        replay().sessions.value.sessions[SID]!!.facts.isNotEmpty() shouldBe true
    }

    test("after the desk approves, hitl.request.withdrawn clears the pending approval on the phone") {
        val socket = RealSocket()
        val c = ProjectsClient(CoroutineScope(Dispatchers.Unconfined + Job()), socket)
        c.start(Connection("https://h:1", "tok"))
        REAL_FRAMES.forEach { socket.frames.tryEmit(it) }
        val proposal = c.sessions.value.sessions[SID]!!.approvals[0]["proposal_id"] as String
        // Shape captured from the live backend after a desk approval.
        socket.frames.tryEmit("""{"v":1,"id":"w1","type":"hitl.request.withdrawn","ts":1,"payload":{"proposal_id":"$proposal","agent_session_id":"$SID"}}""")
        c.sessions.value.sessions[SID]!!.approvals.size shouldBe 0
    }
})
