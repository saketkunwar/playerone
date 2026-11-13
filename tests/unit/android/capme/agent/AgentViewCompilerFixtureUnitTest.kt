package com.example.capme.agent

import io.kotest.core.spec.style.StringSpec
import io.kotest.matchers.shouldBe

class AgentViewCompilerFixtureUnitTest : StringSpec({
    "kinetic cell shows only the status label" {
        val plan = AgentViewCompiler.compile(
            mapOf("session" to mapOf("status" to "RUNNING"), "render_cell" to "KINETIC_MOBILE"),
        )
        plan.size shouldBe 1
        plan[0]["text"] shouldBe "Working"
    }

    "agent text carries the unverified label" {
        val plan = AgentViewCompiler.compile(
            mapOf(
                "session" to mapOf("status" to "IDLE"),
                "turns" to listOf(mapOf("turn_id" to "t1", "prompt" to "p", "agent_text" to "hi")),
                "usage" to mapOf("credits" to 1, "tokens" to 2, "context_percent" to 80),
                "render_cell" to "DEEP_AUDIT_DESKTOP",
            ),
        )
        @Suppress("UNCHECKED_CAST")
        val items = plan.first { it["type"] == "Timeline" }["items"] as List<Map<String, Any?>>
        items.first { it["type"] == "AgentText" }["label"] shouldBe "Agent says (unverified)"
        plan.first { it["type"] == "UsageBar" }["warning"] shouldBe true
    }
})
