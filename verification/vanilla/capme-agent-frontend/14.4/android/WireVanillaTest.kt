package capme.vanilla.wire

import com.example.capme.agent.wire.AgentEventApplier
import com.example.capme.agent.wire.AgentWireEnvelope
import com.example.capme.agent.wire.agentPayloadValid
import com.example.capme.agent.wire.parseAgentEnvelope
import com.example.capme.agent.wire.serializeAgentEnvelope
import io.kotest.assertions.throwables.shouldThrow
import io.kotest.core.spec.style.StringSpec
import io.kotest.matchers.collections.shouldBeEmpty
import io.kotest.matchers.collections.shouldContainExactly
import io.kotest.matchers.shouldBe

private fun ev(session: String, seq: Int, kind: String = "MESSAGE_CHUNK", body: Map<String, Any?> = emptyMap()) =
    AgentWireEnvelope(
        v = 1, id = "id-$session-$seq", type = "agent.event",
        payload = mapOf(
            "agent_session_id" to session, "seq" to seq,
            "event" to mapOf("kind" to kind, "payload" to body),
        ),
    )

private class Rig {
    val events = mutableListOf<AgentWireEnvelope>()
    val subs = mutableListOf<AgentWireEnvelope>()
    val withdrawn = mutableListOf<String>()
    val applier = AgentEventApplier({ events.add(it) }, { subs.add(it) }, { withdrawn.add(it) })
    fun seqs() = events.map { (it.payload["seq"] as Number).toInt() }
}

class WireVanillaTest : StringSpec({
    // Req 6.6
    "consecutive events apply in order" {
        val r = Rig()
        listOf(1, 2, 3).forEach { r.applier.apply(ev("a", it)) }
        r.seqs() shouldContainExactly listOf(1, 2, 3)
        r.subs.shouldBeEmpty()
        r.applier.lastApplied("a") shouldBe 3
    }

    "gap sends agent.subscribe from last applied + 1 and applies nothing" {
        val r = Rig()
        r.applier.apply(ev("a", 1))
        r.applier.apply(ev("a", 2))
        r.applier.apply(ev("a", 5))
        r.seqs() shouldContainExactly listOf(1, 2)
        r.subs.size shouldBe 1
        r.subs[0].type shouldBe "agent.subscribe"
        r.subs[0].payload["agent_session_id"] shouldBe "a"
        (r.subs[0].payload["from_seq"] as Number).toInt() shouldBe 3
        r.applier.lastApplied("a") shouldBe 2
    }

    "first event with seq above 1 subscribes from 1" {
        val r = Rig()
        r.applier.apply(ev("a", 3))
        r.events.shouldBeEmpty()
        (r.subs[0].payload["from_seq"] as Number).toInt() shouldBe 1
    }

    "replay after re-subscribe is applied" {
        val r = Rig()
        r.applier.apply(ev("a", 1))
        r.applier.apply(ev("a", 4))
        listOf(2, 3, 4).forEach { r.applier.apply(ev("a", it)) }
        r.seqs() shouldContainExactly listOf(1, 2, 3, 4)
    }

    "duplicates and old events are ignored" {
        val r = Rig()
        r.applier.apply(ev("a", 1))
        r.applier.apply(ev("a", 2))
        r.applier.apply(ev("a", 2))
        r.applier.apply(ev("a", 1))
        r.seqs() shouldContainExactly listOf(1, 2)
        r.subs.shouldBeEmpty()
    }

    "sessions are independent" {
        val r = Rig()
        r.applier.apply(ev("a", 1))
        r.applier.apply(ev("b", 1))
        r.applier.apply(ev("b", 2))
        r.applier.apply(ev("a", 2))
        r.events.size shouldBe 4
        r.subs.shouldBeEmpty()
        r.applier.lastApplied("unknown") shouldBe 0
    }

    "gap in one session does not affect another" {
        val r = Rig()
        r.applier.apply(ev("a", 1))
        r.applier.apply(ev("b", 7))
        r.applier.apply(ev("a", 2))
        r.seqs() shouldContainExactly listOf(1, 2)
        r.subs.size shouldBe 1
        r.subs[0].payload["agent_session_id"] shouldBe "b"
    }

    "malformed agent.event is ignored" {
        val r = Rig()
        r.applier.apply(ev("a", 0))
        r.applier.apply(AgentWireEnvelope(1, "y", "agent.event", mapOf("seq" to 1)))
        r.events.shouldBeEmpty()
        r.subs.shouldBeEmpty()
    }

    // Req 6.7 client side
    "merged_seq_to advances the cursor" {
        val r = Rig()
        r.applier.apply(ev("a", 1, body = mapOf("text" to "ab", "merged_seq_to" to 4)))
        r.applier.lastApplied("a") shouldBe 4
        r.applier.apply(ev("a", 5))
        r.seqs() shouldContainExactly listOf(1, 5)
        r.subs.shouldBeEmpty()
    }

    "events inside a merged range count as applied" {
        val r = Rig()
        r.applier.apply(ev("a", 1, "THOUGHT_CHUNK", mapOf("merged_seq_to" to 3)))
        r.applier.apply(ev("a", 2))
        r.applier.apply(ev("a", 3))
        r.events.size shouldBe 1
    }

    "gap after a merged range subscribes from merged_seq_to + 1" {
        val r = Rig()
        r.applier.apply(ev("a", 1, body = mapOf("merged_seq_to" to 3)))
        r.applier.apply(ev("a", 6))
        (r.subs[0].payload["from_seq"] as Number).toInt() shouldBe 4
    }

    "merged_seq_to below seq is ignored" {
        val r = Rig()
        r.applier.apply(ev("a", 1))
        r.applier.apply(ev("a", 2, body = mapOf("merged_seq_to" to 1)))
        r.applier.lastApplied("a") shouldBe 2
    }

    // Req 6.5 subscribe shape
    "generated subscribe is valid" {
        val r = Rig()
        r.applier.apply(ev("a", 9))
        agentPayloadValid("agent.subscribe", r.subs[0].payload) shouldBe true
        r.subs[0].id.isNotEmpty() shouldBe true
    }

    "agent.subscribe validation" {
        agentPayloadValid("agent.subscribe", mapOf("agent_session_id" to "a", "from_seq" to 1)) shouldBe true
        agentPayloadValid("agent.subscribe", mapOf("agent_session_id" to "a", "from_seq" to 0)) shouldBe false
        agentPayloadValid("agent.subscribe", mapOf("agent_session_id" to "", "from_seq" to 1)) shouldBe false
        agentPayloadValid("agent.subscribe", mapOf("agent_session_id" to "a")) shouldBe false
    }

    // withdrawn approvals
    "hitl.request is tracked and withdrawn removes it and notifies" {
        val r = Rig()
        r.applier.apply(AgentWireEnvelope(1, "h", "hitl.request", mapOf("agent_session_id" to "a", "proposal_id" to "p1")))
        r.applier.pendingApprovals() shouldContainExactly listOf("p1")
        r.applier.apply(AgentWireEnvelope(1, "w", "hitl.request.withdrawn", mapOf("proposal_id" to "p1")))
        r.applier.pendingApprovals().shouldBeEmpty()
        r.withdrawn shouldContainExactly listOf("p1")
    }

    "PERMISSION_REQUEST event is tracked and resolve removes it" {
        val r = Rig()
        r.applier.apply(ev("a", 1, "PERMISSION_REQUEST", mapOf("proposal_id" to "p2")))
        r.applier.pendingApprovals() shouldContainExactly listOf("p2")
        r.applier.resolve("p2")
        r.applier.pendingApprovals().shouldBeEmpty()
    }

    "withdrawn without proposal_id is ignored" {
        val r = Rig()
        r.applier.apply(AgentWireEnvelope(1, "w", "hitl.request.withdrawn", emptyMap()))
        r.withdrawn.shouldBeEmpty()
    }

    // parse / serialize
    "envelope round-trips" {
        val e = ev("a", 3, body = mapOf("text" to "hi")).copy(ts = 12L)
        parseAgentEnvelope(serializeAgentEnvelope(e)) shouldBe e
    }

    "invalid envelopes are rejected" {
        listOf(
            "{",
            "[]",
            """{"v":1,"type":"x","payload":{}}""",
            """{"v":-1,"id":"i","type":"x","payload":{}}""",
            """{"v":1,"id":"i","type":"","payload":{}}""",
            """{"v":1,"id":"i","type":"${"t".repeat(65)}","payload":{}}""",
            """{"v":1,"id":"i","type":"x","payload":[]}""",
            """{"v":1,"id":"i","type":"x","ts":-1,"payload":{}}""",
            """{"v":1,"id":"i","type":"agent.event","payload":{"seq":1}}""",
        ).forEach { raw -> shouldThrow<IllegalArgumentException> { parseAgentEnvelope(raw) } }
    }

    "unknown types pass through" {
        parseAgentEnvelope("""{"v":1,"id":"i","type":"csp.render","payload":{"a":1}}""").type shouldBe "csp.render"
    }

    "agent.control validation" {
        agentPayloadValid("agent.control", mapOf("action" to "start", "project_id" to "p")) shouldBe true
        agentPayloadValid("agent.control", mapOf("action" to "start", "project_id" to "p", "agent_session_id" to "s")) shouldBe false
        agentPayloadValid("agent.control", mapOf("action" to "start")) shouldBe false
        agentPayloadValid("agent.control", mapOf("action" to "cancel", "agent_session_id" to "s")) shouldBe true
        agentPayloadValid("agent.control", mapOf("action" to "cancel")) shouldBe false
        agentPayloadValid("agent.control", mapOf("action" to "set_mode", "agent_session_id" to "s", "mode" to "m")) shouldBe true
        agentPayloadValid("agent.control", mapOf("action" to "set_mode", "agent_session_id" to "s")) shouldBe false
        agentPayloadValid("agent.control", mapOf("action" to "bogus", "agent_session_id" to "s")) shouldBe false
    }

    "agent.prompt, facts, desk.open, session validation" {
        agentPayloadValid("agent.prompt", mapOf("agent_session_id" to "s", "text" to "", "input" to "VOICE")) shouldBe true
        agentPayloadValid("agent.prompt", mapOf("agent_session_id" to "s", "text" to "x", "input" to "SMS")) shouldBe false
        agentPayloadValid("agent.facts", mapOf("agent_session_id" to "s", "turn_index" to 0, "facts" to listOf<Any>())) shouldBe true
        agentPayloadValid("agent.facts", mapOf("agent_session_id" to "s", "turn_index" to -1, "facts" to listOf<Any>())) shouldBe false
        agentPayloadValid("desk.open", mapOf("agent_session_id" to "s", "turn_index" to 2)) shouldBe true
        agentPayloadValid("desk.open.request", mapOf("agent_session_id" to "s")) shouldBe false
        agentPayloadValid("agent.session", mapOf("session" to emptyMap<String, Any>())) shouldBe true
        agentPayloadValid("agent.session", emptyMap()) shouldBe false
    }
})
