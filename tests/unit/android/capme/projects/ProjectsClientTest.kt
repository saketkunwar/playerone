package com.example.capme.projects

import com.example.capme.connect.Connection
import com.example.capme.earcon.AgentCue
import com.example.capme.earcon.EarconCue
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableSharedFlow

private class FakeSocket : BridgeSocket {
    val frames = MutableSharedFlow<String>(extraBufferCapacity = 64)
    val sent = mutableListOf<Pair<String, Map<String, Any?>>>()
    var connects = 0
    var disconnects = 0
    override val incomingRaw get() = frames
    override fun connect(address: String, token: String) { connects++ }
    override fun disconnect() { disconnects++ }
    override fun send(type: String, payload: Map<String, Any?>): Boolean { sent += type to payload; return true }
}

private const val LIST = """{"v":1,"id":"a","type":"project.list","payload":{"projects":[{"project_id":"p1","name":"One","root":"/r","archived":false,"default_backend":"DIRECT"}]}}"""
private const val SID = "s1"
private fun sessionFrame(status: String) =
    """{"v":1,"id":"x$status","type":"agent.session","payload":{"session":{"agent_session_id":"$SID","project_id":"p1","status":"$status","capabilities":{"usage":true,"modes":false}}}}"""
private fun eventFrame(seq: Int, kind: String, payload: String) =
    """{"v":1,"id":"e$seq","type":"agent.event","payload":{"agent_session_id":"$SID","seq":$seq,"event":{"kind":"$kind","payload":$payload}}}"""

class ProjectsClientTest : FunSpec({
    val conn = Connection("http://h:1", "tok")

    fun client(socket: FakeSocket) = ProjectsClient(CoroutineScope(Dispatchers.Unconfined + Job()), socket)

    test("the project list loads after connect") {
        val socket = FakeSocket()
        val c = client(socket)
        c.start(conn)
        socket.connects shouldBe 1
        socket.frames.tryEmit(LIST)
        c.state.value.projects!!.map { it.projectId } shouldBe listOf("p1")
    }

    test("two start/stop cycles deliver each frame once") {
        val socket = FakeSocket()
        val c = client(socket)
        repeat(2) { c.start(conn); c.stop() }
        c.start(conn)
        socket.frames.subscriptionCount.value shouldBe 1
        socket.frames.tryEmit(sessionFrame("RUNNING"))
        socket.frames.tryEmit(eventFrame(1, "MESSAGE_CHUNK", """{"text":"hi"}"""))
        c.sessions.value.sessions[SID]!!.turns.size shouldBe 1
        socket.disconnects shouldBe 2
    }

    test("stop cancels the collector") {
        val socket = FakeSocket()
        val c = client(socket)
        c.start(conn)
        c.stop()
        socket.frames.subscriptionCount.value shouldBe 0
    }

    test("a gap sends one agent.subscribe") {
        val socket = FakeSocket()
        val c = client(socket)
        c.start(conn)
        socket.frames.tryEmit(sessionFrame("RUNNING"))
        socket.frames.tryEmit(eventFrame(1, "MESSAGE_CHUNK", """{"text":"a"}"""))
        socket.frames.tryEmit(eventFrame(3, "MESSAGE_CHUNK", """{"text":"c"}"""))
        socket.sent.map { it.first } shouldBe listOf("agent.subscribe")
        socket.sent[0].second["from_seq"] shouldBe 2
    }

    test("a reconnect resubscribes from the next unapplied event") {
        val socket = FakeSocket()
        val c = client(socket)
        c.start(conn)
        socket.frames.tryEmit(sessionFrame("RUNNING"))
        socket.frames.tryEmit(eventFrame(1, "MESSAGE_CHUNK", """{"text":"a"}"""))
        socket.frames.tryEmit(LIST)
        socket.sent.single().second shouldBe mapOf("agent_session_id" to SID, "from_seq" to 2)
    }

    test("senders put the wire messages on the socket") {
        val socket = FakeSocket()
        val c = client(socket)
        c.start(conn)
        socket.frames.tryEmit(sessionFrame("IDLE"))
        c.open(SID)
        c.prompt(SID, "go")
        c.answer("p", true)
        c.answer("q", false)
        c.cancel(SID)
        c.deskOpen(SID, 2)
        socket.sent.map { it.first } shouldBe listOf(
            "agent.subscribe", "agent.prompt", "hitl.answer", "hitl.answer", "agent.control", "desk.open.request",
        )
        socket.sent[1].second shouldBe mapOf("agent_session_id" to SID, "text" to "go", "input" to "TEXT")
        socket.sent[2].second shouldBe mapOf("proposal_id" to "p", "decision" to "APPROVE", "surface" to "TAP", "confirmation_step" to 1)
        socket.sent[3].second["decision"] shouldBe "DECLINE"
        socket.sent[4].second["action"] shouldBe "cancel"
        c.sessions.value.sessions[SID]!!.turns.single()["prompt"] shouldBe "go"
    }
    test("a permission request and an END_TURN reach the cue callback in order") {
        val socket = FakeSocket()
        val cues = mutableListOf<AgentCue>()
        val c = ProjectsClient(CoroutineScope(Dispatchers.Unconfined + Job()), socket) { cues += it }
        c.start(conn)
        socket.frames.tryEmit(sessionFrame("RUNNING"))
        socket.frames.tryEmit(
            """{"v":1,"id":"h1","type":"hitl.request","payload":{"agent_session_id":"$SID","proposal_id":"p1","summary":"Write","allowed_surfaces":["TAP"]}}""",
        )
        socket.frames.tryEmit(eventFrame(1, "TURN_END", """{"stop_reason":"END_TURN"}"""))
        cues shouldBe listOf(AgentCue("p1", EarconCue.PROMPT_HITL), AgentCue("$SID:0", EarconCue.AGENT_DONE))
    }
})
