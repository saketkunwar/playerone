package com.example.capme.wire

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private const val PID = "44444444-4444-4444-8444-444444444444"
private const val MID = "33333333-3333-4333-8333-333333333333"

class HitlRequestAgentFieldsTest : FunSpec({
    val engine = mapOf<String, Any?>(
        "proposal_id" to PID, "message_id" to MID, "risk_tier" to "LOW", "reversible" to 0.5,
        "summary" to "s", "allowed_surfaces" to listOf("TAP"),
    )

    test("engine shape still valid") {
        WireProtocol.payloadValid("hitl.request", engine) shouldBe true
    }

    test("agent request has null message_id and an agent_session_id") {
        val agent = engine + mapOf("message_id" to null, "agent_session_id" to "a-1", "action" to mapOf<String, Any?>())
        WireProtocol.payloadValid("hitl.request", agent) shouldBe true
        WireProtocol.payloadValid("hitl.request", engine + mapOf("message_id" to null)) shouldBe false
        WireProtocol.payloadValid("hitl.request", engine + mapOf("agent_session_id" to "a-1")) shouldBe false
        WireProtocol.payloadValid("hitl.request", engine + mapOf("x" to 1)) shouldBe false
    }
})
