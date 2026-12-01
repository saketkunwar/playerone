package com.example.capme.wire

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import io.kotest.matchers.string.shouldContain
import io.kotest.matchers.string.shouldNotContain

class CapmeSocketUrlTest : FunSpec({
    val id = "3f2b8c1e-5d4a-4c7e-9b21-0a1b2c3d4e5f"

    test("https base becomes wss with client_id and client_type=android only") {
        val url = capmeWsUrl("https://mutex.tailfe82f2.ts.net:8443", id)
        url shouldBe "wss://mutex.tailfe82f2.ts.net:8443/ws?client_id=$id&client_type=android"
        url shouldNotContain "device="
        url shouldNotContain "name="
    }
    test("trailing slash and surrounding blanks are removed") {
        capmeWsUrl("  https://h:1/  ", id) shouldBe "wss://h:1/ws?client_id=$id&client_type=android"
    }
    test("http maps to ws; a bare host maps to wss") {
        capmeWsUrl("http://h:1", id) shouldContain "ws://h:1/ws?"
        capmeWsUrl("h:1", id) shouldContain "wss://h:1/ws?"
    }
})

class StartMessageTest : FunSpec({
    val project = com.example.capme.projects.ProjectSummary(
        projectId = "11111111-1111-1111-1111-111111111111",
        name = "P",
        root = "/r",
        defaultBackend = com.example.capme.projects.BackendChoice.KIRO_ACP,
    )

    test("start sends agent.control with action, project_id, backend and null mode and agent_session_id present") {
        val env = com.example.capme.projects.SessionCommands.start(project, com.example.capme.projects.BackendChoice.KIRO_ACP, "id-1")
        val json = capmeEnvelopeJson(com.example.data.model.Envelope(1, env.id, env.type, 1L, env.payload))
        json shouldContain "\"type\":\"agent.control\""
        json shouldContain "\"action\":\"start\""
        json shouldContain "\"project_id\":\"11111111-1111-1111-1111-111111111111\""
        json shouldContain "\"backend\":\"KIRO_ACP\""
        // The backend requires `mode` on the wire; Moshi drops null map values unless serializeNulls is on.
        json shouldContain "\"mode\":null"
        json shouldContain "\"agent_session_id\":null"
    }
})

class SessionFramesTest : FunSpec({
    fun json(e: com.example.capme.agent.wire.AgentWireEnvelope) =
        capmeEnvelopeJson(com.example.data.model.Envelope(1, e.id, e.type, 1L, e.payload))

    test("prompt frame: agent.prompt with agent_session_id, text and input TEXT") {
        val j = json(com.example.capme.agent.wire.AgentCommands.prompt("s-1", "hi", "id-1"))
        j shouldBe """{"v":1,"id":"id-1","type":"agent.prompt","ts":1,"payload":{"agent_session_id":"s-1","text":"hi","input":"TEXT"}}"""
    }
    test("cancel and set_mode frames carry project_id and mode (null) on the wire") {
        val c = json(com.example.capme.agent.wire.AgentCommands.cancel("s-1", "id-2"))
        c shouldContain "\"mode\":null"
        c shouldContain "\"project_id\":null"
        json(com.example.capme.agent.wire.AgentCommands.setMode("s-1", "plan", "id-3")) shouldContain "\"mode\":\"plan\""
    }
    test("subscribe frame: agent.subscribe with agent_session_id and from_seq") {
        val j = json(com.example.capme.projects.SessionCommands.open("s-1", 1, "id-4"))
        j shouldContain "\"type\":\"agent.subscribe\""
        j shouldContain "\"agent_session_id\":\"s-1\""
        j shouldContain "\"from_seq\":1"
    }
    test("approval answer frame has proposal_id, decision, surface and confirmation_step") {
        val j = json(com.example.capme.agent.wire.AgentCommands.answer("p-1", true, "id-5"))
        j shouldContain "\"proposal_id\":\"p-1\""
        j shouldContain "\"decision\":\"APPROVE\""
        j shouldContain "\"surface\":\"TAP\""
        j shouldContain "\"confirmation_step\":1"
    }
})

class DeskFeedbackTest : FunSpec({
    test("desk notices read as Sent to desk and No desk connected; others keep code and text") {
        com.example.capme.session.describeNotice("DESK_OPENED", null) shouldBe "Sent to desk"
        com.example.capme.session.describeNotice("NO_DESK_CONNECTED", "") shouldBe "No desk connected"
        com.example.capme.session.describeNotice("AGENT_START_FAILED", "x") shouldBe "x"
        com.example.capme.session.describeNotice("LOW_MEMORY", null) shouldBe "Low memory"
        com.example.capme.session.describeNotice("RUN_FINISHED", "The agent run finished.") shouldBe "The agent finished its run."
        com.example.capme.session.describeNotice("UNGATED_ACTION", "y") shouldBe "The agent ran something without your approval. Review it on the desk."
    }
    test("a desk notice from the backend reaches the session state") {
        val s = com.example.capme.session.SessionsState().apply(
            com.example.capme.agent.wire.parseAgentEnvelope("""{"v":1,"id":"n","type":"notice","payload":{"code":"NO_DESK_CONNECTED","text":""}}"""),
        )
        s.notice shouldBe "NO_DESK_CONNECTED"
    }
})
