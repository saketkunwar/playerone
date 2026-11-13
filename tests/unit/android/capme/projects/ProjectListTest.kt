package com.example.capme.projects

import com.example.capme.agent.wire.parseAgentEnvelope
import com.example.capme.agent.wire.serializeAgentEnvelope
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private fun project(id: String, name: String, archived: Boolean = false, backend: String? = "KIRO_ACP") =
    mutableMapOf<String, Any?>("project_id" to id, "name" to name, "root" to "/r/$name", "archived" to archived)
        .also { if (backend != null) it["default_backend"] = backend }

class ProjectListTest : FunSpec({
    test("archived Projects are dropped, order is kept") {
        val list = ProjectListModel.fromPayload(
            mapOf("projects" to listOf(project("1", "a"), project("2", "b", archived = true), project("3", "c", backend = "DIRECT"))),
        )
        list.map { it.projectId } shouldBe listOf("1", "3")
        list[1].defaultBackend shouldBe BackendChoice.DIRECT
    }
    test("unknown backend falls back to KIRO_ACP; malformed entries are skipped") {
        val list = ProjectListModel.fromPayload(
            mapOf("projects" to listOf(project("1", "a", backend = "X"), "junk", mapOf("name" to "n"), project("", "e"), project("4", ""))),
        )
        list.map { it.projectId } shouldBe listOf("1")
        list[0].defaultBackend shouldBe BackendChoice.KIRO_ACP
    }
    test("missing projects key gives an empty list") {
        ProjectListModel.fromPayload(emptyMap()) shouldBe emptyList()
    }
    test("start command is a valid agent.control with the chosen backend") {
        val p = ProjectSummary("pid", "n", "/r", BackendChoice.KIRO_ACP)
        val env = parseAgentEnvelope(serializeAgentEnvelope(SessionCommands.start(p, BackendChoice.DIRECT, "m1")))
        env.type shouldBe "agent.control"
        env.payload["action"] shouldBe "start"
        env.payload["project_id"] shouldBe "pid"
        env.payload["backend"] shouldBe "DIRECT"
        env.payload["agent_session_id"] shouldBe null
        env.payload.containsKey("mode") shouldBe true
        env.payload["mode"] shouldBe null
    }
    test("open command is a valid agent.subscribe") {
        val env = parseAgentEnvelope(serializeAgentEnvelope(SessionCommands.open("sid", 5, "m2")))
        env.type shouldBe "agent.subscribe"
        env.payload["agent_session_id"] shouldBe "sid"
        env.payload["from_seq"] shouldBe 5
    }
    test("BackendChoice.fromWire") {
        BackendChoice.fromWire("DIRECT") shouldBe BackendChoice.DIRECT
        BackendChoice.fromWire(null) shouldBe null
    }
})
