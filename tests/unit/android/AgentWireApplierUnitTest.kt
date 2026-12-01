package capme.unit.agentwire

import com.example.capme.agent.wire.AgentEventApplier
import com.example.capme.agent.wire.AgentWireEnvelope
import com.example.capme.agent.wire.parseAgentEnvelope
import com.example.capme.agent.wire.serializeAgentEnvelope
import io.kotest.assertions.throwables.shouldThrow
import io.kotest.core.spec.style.StringSpec
import io.kotest.matchers.shouldBe

// Kotest instead of kotlin.test: the app declares no kotlin-test dependency (Arbiter, task 14.4).
class AgentWireApplierUnitTest : StringSpec({
    fun ev(seq: Int, body: Map<String, Any?> = mapOf()) = AgentWireEnvelope(
        1, "i$seq", "agent.event",
        mapOf("agent_session_id" to "s", "seq" to seq, "event" to mapOf("kind" to "STATUS", "payload" to body)),
    )

    "round trip and reject" {
        val e = AgentWireEnvelope(1, "a", "agent.subscribe", mapOf("agent_session_id" to "s", "from_seq" to 2))
        parseAgentEnvelope(serializeAgentEnvelope(e)) shouldBe e
        shouldThrow<IllegalArgumentException> {
            parseAgentEnvelope("""{"v":1,"id":"a","type":"agent.subscribe","payload":{"agent_session_id":"s","from_seq":0}}""")
        }
    }

    "gap resubscribes and merged_seq_to advances" {
        val applied = mutableListOf<Int>()
        val subs = mutableListOf<AgentWireEnvelope>()
        val a = AgentEventApplier({ applied.add((it.payload["seq"] as Number).toInt()) }, { subs.add(it) }, {})
        a.apply(ev(1, mapOf("merged_seq_to" to 3)))
        a.apply(ev(4))
        a.apply(ev(6))
        applied shouldBe listOf(1, 4)
        subs.single().payload["from_seq"] shouldBe 5
    }
    "a hole the backend cannot fill is stepped over after one resubscribe" {
        val applied = mutableListOf<Int>()
        val subs = mutableListOf<AgentWireEnvelope>()
        val a = AgentEventApplier({ applied.add((it.payload["seq"] as Number).toInt()) }, { subs.add(it) }, {})
        a.apply(ev(1))
        a.apply(ev(3))
        a.apply(ev(3))
        a.apply(ev(4))
        subs.size shouldBe 1
        applied shouldBe listOf(1, 3, 4)
    }
    "withdrawn removes the pending proposal and notifies once" {
        val withdrawn = mutableListOf<String>()
        val a = AgentEventApplier({}, {}, { withdrawn.add(it) })
        a.apply(AgentWireEnvelope(1, "r", "hitl.request", mapOf("agent_session_id" to "s", "proposal_id" to "p1")))
        a.pendingApprovals() shouldBe listOf("p1")
        a.apply(AgentWireEnvelope(1, "w", "hitl.request.withdrawn", mapOf("proposal_id" to "p1")))
        a.pendingApprovals() shouldBe emptyList<String>()
        withdrawn shouldBe listOf("p1")
    }
})
