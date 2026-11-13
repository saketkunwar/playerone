package com.example.capme.projects

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private const val LIST = """{"v":1,"id":"a","type":"project.list","payload":{"projects":[{"project_id":"p1","name":"One","root":"/r","archived":false,"default_backend":"DIRECT"}]}}"""

private fun session(project: String, id: String, status: String) =
    """{"v":1,"id":"s$id$status","type":"agent.session","payload":{"session":{"agent_session_id":"$id","project_id":"$project","status":"$status"}}}"""

class ProjectsStateTest : FunSpec({
    test("projects are null until project.list arrives, then loaded") {
        ProjectsState().projects shouldBe null
        ProjectsState().applyRaw(LIST).projects!!.map { it.projectId } shouldBe listOf("p1")
    }
    test("an empty project.list is loaded and empty") {
        val raw = """{"v":1,"id":"a","type":"project.list","payload":{"projects":[]}}"""
        ProjectsState().applyRaw(raw).projects shouldBe emptyList()
    }
    test("agent.session tracks a running session and drops it when closed") {
        val running = ProjectsState().applyRaw(session("p1", "x1", "RUNNING"))
        running.sessions shouldBe mapOf("p1" to "x1")
        running.applyRaw(session("p1", "x1", "CLOSED")).sessions shouldBe emptyMap()
    }
    test("closing a different session leaves the tracked one") {
        val s = ProjectsState().applyRaw(session("p1", "x2", "IDLE")).applyRaw(session("p1", "x1", "CLOSED"))
        s.sessions shouldBe mapOf("p1" to "x2")
    }
    test("garbage frames change nothing") {
        val s = ProjectsState().applyRaw(LIST)
        s.applyRaw("not json") shouldBe s
    }
})
