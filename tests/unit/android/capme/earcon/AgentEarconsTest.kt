package com.example.capme.earcon

import com.example.capme.agent.wire.AgentWireEnvelope
import com.example.capme.session.SessionTracker
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private const val SID = "s1"
private const val NOW = 1_000_000_000_000L

private fun event(seq: Int, kind: String, payload: Map<String, Any?>, turn: Int = 1, receivedAt: Long? = NOW) =
    AgentWireEnvelope(
        v = 1,
        id = "e$seq",
        type = "agent.event",
        payload = mapOf(
            "agent_session_id" to SID,
            "seq" to seq,
            "event" to buildMap {
                put("kind", kind)
                put("payload", payload)
                put("turn_index", turn)
                if (receivedAt != null) put("received_at", receivedAt)
            },
        ),
    )

private fun request(proposal: String, session: String? = SID) = AgentWireEnvelope(
    v = 1,
    id = "r$proposal",
    type = "hitl.request",
    payload = mapOf("agent_session_id" to session, "proposal_id" to proposal, "summary" to "Write a.txt", "allowed_surfaces" to listOf("TAP")),
)

private fun turnEnd(seq: Int, stop: String, turn: Int = 1, receivedAt: Long? = NOW) =
    event(seq, "TURN_END", mapOf("stop_reason" to stop), turn, receivedAt)

class AgentEarconsTest : FunSpec({
    test("a permission request of an Agent_Session is PROMPT_HITL keyed by the proposal id") {
        AgentEarcons.forRequest(request("p1")) shouldBe AgentCue("p1", EarconCue.PROMPT_HITL)
    }

    test("a hitl.request without an agent session or a proposal id plays nothing") {
        AgentEarcons.forRequest(request("p1", session = null)) shouldBe null
        AgentEarcons.forRequest(request("")) shouldBe null
    }

    test("END_TURN is AGENT_DONE keyed by session and turn") {
        AgentEarcons.forEvent(turnEnd(1, "END_TURN", turn = 3), NOW) shouldBe AgentCue("s1:3", EarconCue.AGENT_DONE)
    }

    test("BACKEND_CRASHED and BACKEND_ERROR are AGENT_FAILED") {
        for (stop in listOf("BACKEND_CRASHED", "BACKEND_ERROR")) {
            AgentEarcons.forEvent(turnEnd(1, stop), NOW) shouldBe AgentCue("s1:1", EarconCue.AGENT_FAILED)
        }
    }

    test("a STATUS event with status FAILED is AGENT_FAILED, other statuses are silent") {
        AgentEarcons.forEvent(event(1, "STATUS", mapOf("status" to "FAILED")), NOW) shouldBe AgentCue("s1:1", EarconCue.AGENT_FAILED)
        AgentEarcons.forEvent(event(1, "STATUS", mapOf("status" to "RUNNING")), NOW) shouldBe null
    }

    test("CANCELLED, MAX_TOKENS and REFUSAL end a turn without a cue") {
        for (stop in listOf("CANCELLED", "MAX_TOKENS", "REFUSAL")) AgentEarcons.forEvent(turnEnd(1, stop), NOW) shouldBe null
    }

    test("other event kinds and other message types are silent") {
        AgentEarcons.forEvent(event(1, "MESSAGE_CHUNK", mapOf("text" to "hi")), NOW) shouldBe null
        AgentEarcons.forEvent(request("p1"), NOW) shouldBe null
        AgentEarcons.forRequest(turnEnd(1, "END_TURN")) shouldBe null
    }

    test("an event older than the freshness window is silent, the boundary still plays") {
        AgentEarcons.forEvent(turnEnd(1, "END_TURN", receivedAt = NOW - AgentEarcons.FRESH_MS - 1), NOW) shouldBe null
        AgentEarcons.forEvent(turnEnd(1, "END_TURN", receivedAt = NOW - AgentEarcons.FRESH_MS), NOW) shouldBe
            AgentCue("s1:1", EarconCue.AGENT_DONE)
    }

    test("an event without received_at is treated as fresh") {
        AgentEarcons.forEvent(turnEnd(1, "END_TURN", receivedAt = null), NOW) shouldBe AgentCue("s1:1", EarconCue.AGENT_DONE)
    }

    test("the tracker returns cues in arrival order, once each") {
        val tracker = SessionTracker { NOW }
        tracker.apply(request("p1"))
        tracker.apply(turnEnd(1, "END_TURN"))
        tracker.takeCues() shouldBe listOf(AgentCue("p1", EarconCue.PROMPT_HITL), AgentCue("s1:1", EarconCue.AGENT_DONE))
        tracker.takeCues() shouldBe emptyList()
    }

    test("a replayed event the tracker already applied gives no second cue") {
        val tracker = SessionTracker { NOW }
        tracker.apply(turnEnd(1, "END_TURN"))
        tracker.apply(turnEnd(1, "END_TURN"))
        tracker.takeCues() shouldBe listOf(AgentCue("s1:1", EarconCue.AGENT_DONE))
    }

    test("an event that arrives out of order cues when it is applied, not when it arrives") {
        val tracker = SessionTracker { NOW }
        tracker.apply(turnEnd(2, "END_TURN", turn = 2))
        tracker.takeCues() shouldBe emptyList()
        tracker.apply(turnEnd(1, "END_TURN", turn = 1))
        tracker.takeCues() shouldBe listOf(AgentCue("s1:1", EarconCue.AGENT_DONE))
    }
})
