package capme.properties.`14_4`

import com.example.capme.agent.wire.AgentEventApplier
import com.example.capme.agent.wire.AgentWireEnvelope
import com.example.capme.agent.wire.parseAgentEnvelope
import com.example.capme.agent.wire.serializeAgentEnvelope
import io.kotest.assertions.throwables.shouldThrow
import io.kotest.matchers.collections.shouldBeEmpty
import io.kotest.matchers.collections.shouldContainExactly
import io.kotest.matchers.collections.shouldHaveSize
import io.kotest.matchers.collections.shouldNotContain
import io.kotest.matchers.shouldBe
import io.kotest.property.Arb
import io.kotest.property.PropTestConfig
import io.kotest.property.arbitrary.choice
import io.kotest.property.arbitrary.int
import io.kotest.property.arbitrary.list
import io.kotest.property.arbitrary.map
import io.kotest.property.arbitrary.string
import io.kotest.property.checkAll
import io.kotest.core.spec.style.StringSpec

private const val PROPERTY_SEED = 1404L
private const val NUM_RUNS = 80

private fun sessionId(n: Int): String = "00000000-0000-4000-8000-%012d".format(n)

private fun envelope(
    id: String,
    type: String,
    payload: Map<String, Any?>,
): AgentWireEnvelope = AgentWireEnvelope(v = 1, id = id, type = type, payload = payload)

private fun agentEvent(
    session: String,
    seq: Int,
    kind: String,
    eventPayload: Map<String, Any?>,
): AgentWireEnvelope = envelope(
    id = "agent-event-$session-$seq",
    type = "agent.event",
    payload = mapOf(
        "agent_session_id" to session,
        "seq" to seq,
        "event" to mapOf("kind" to kind, "payload" to eventPayload),
    ),
)

class AgentWirePropertyTest : StringSpec({
    "Property A2: valid agent wire envelopes round-trip" {
        val text = Arb.string(0..32)
        val validEnvelopes = Arb.choice(
            Arb.string(1..20).map { id ->
                envelope(id, "project.list", mapOf("projects" to emptyList<Any>()))
            },
            Arb.string(1..20).map { id ->
                envelope(id, "agent.session", mapOf("session" to mapOf("status" to "IDLE")))
            },
            Arb.string(1..20).map { id ->
                envelope(id, "agent.event", mapOf(
                    "agent_session_id" to sessionId(1),
                    "seq" to 1,
                    "event" to mapOf("kind" to "MESSAGE_CHUNK", "payload" to mapOf("text" to "chunk")),
                ))
            },
            Arb.string(1..20).map { id ->
                envelope(id, "agent.facts", mapOf(
                    "agent_session_id" to sessionId(1),
                    "turn_index" to 1,
                    "facts" to emptyList<Any>(),
                ))
            },
            Arb.string(1..20).map { id ->
                envelope(id, "desk.open", mapOf("agent_session_id" to sessionId(1), "turn_index" to 1))
            },
            text.map { value ->
                val input = if (value.length % 2 == 0) "TEXT" else "VOICE"
                envelope("prompt-1", "agent.prompt", mapOf(
                    "agent_session_id" to sessionId(1),
                    "text" to value,
                    "input" to input,
                ))
            },
            Arb.int(1..1000).map { fromSeq ->
                envelope("subscribe-$fromSeq", "agent.subscribe", mapOf(
                    "agent_session_id" to sessionId(1),
                    "from_seq" to fromSeq,
                ))
            },
            Arb.int(0..100).map { turnIndex ->
                envelope("open-$turnIndex", "desk.open.request", mapOf(
                    "agent_session_id" to sessionId(1),
                    "turn_index" to turnIndex,
                ))
            },
            Arb.int(0..3).map { actionIndex ->
                val action = listOf("cancel", "cancel_and_clear", "resume", "close")[actionIndex]
                envelope("$action-1", "agent.control", mapOf(
                    "action" to action,
                    "agent_session_id" to sessionId(1),
                    "project_id" to null,
                    "backend" to null,
                    "mode" to null,
                ))
            },
            Arb.string(1..20).map { mode ->
                envelope("mode-1-$mode", "agent.control", mapOf(
                    "action" to "set_mode",
                    "agent_session_id" to sessionId(1),
                    "project_id" to null,
                    "backend" to null,
                    "mode" to mode,
                ))
            },
            Arb.string(1..20).map { projectId ->
                envelope("start-$projectId", "agent.control", mapOf(
                    "action" to "start",
                    "agent_session_id" to null,
                    "project_id" to projectId,
                    "backend" to "DIRECT",
                    "mode" to null,
                ))
            },
        )

        checkAll(
            PropTestConfig(iterations = NUM_RUNS, seed = PROPERTY_SEED),
            validEnvelopes,
        ) { value ->
            parseAgentEnvelope(serializeAgentEnvelope(value)) shouldBe value
        }
    }

    "Property A2: invalid agent.control action combinations are rejected" {
        val invalid = listOf(
            mapOf(
                "action" to "start",
                "agent_session_id" to sessionId(1),
                "project_id" to null,
                "backend" to null,
                "mode" to null,
            ),
            mapOf(
                "action" to "cancel",
                "agent_session_id" to null,
                "project_id" to "project-1",
                "backend" to null,
                "mode" to null,
            ),
            mapOf(
                "action" to "set_mode",
                "agent_session_id" to sessionId(1),
                "project_id" to null,
                "backend" to null,
                "mode" to null,
            ),
        )

        invalid.forEach { payload ->
            val value = envelope("invalid-control", "agent.control", payload)
            shouldThrow<IllegalArgumentException> {
                parseAgentEnvelope(serializeAgentEnvelope(value))
            }
        }
    }

    "Property A3: replayed suffix is applied in sequence order" {
        checkAll(
            PropTestConfig(iterations = NUM_RUNS, seed = PROPERTY_SEED + 1),
            Arb.string(1..20),
            Arb.list(Arb.string(0..32), 0..16),
            Arb.int(1..17),
        ) { rawSession, chunks, requestedFrom ->
            val session = sessionId(rawSession.hashCode().and(0x7fffffff) % 999_999_999)
            val fromSeq = minOf(requestedFrom, chunks.size + 1)
            val applied = mutableListOf<AgentWireEnvelope>()
            val subscriptions = mutableListOf<AgentWireEnvelope>()
            val instance = AgentEventApplier(
                onEvent = { applied += it },
                onSubscribe = { subscriptions += it },
                onApprovalWithdrawn = {},
            )

            val events = chunks.mapIndexed { index, chunk ->
                agentEvent(session, index + 1, "MESSAGE_CHUNK", mapOf("text" to chunk))
            }
            events.take(fromSeq - 1).forEach(instance::apply)
            events.drop(fromSeq - 1).forEach(instance::apply)

            applied.map { (it.payload["seq"] as Number).toInt() } shouldBe
                (1..chunks.size).toList()
            subscriptions.shouldBeEmpty()
        }
    }

    "Property A3: a gap requests the missing per-session suffix and applies nothing" {
        checkAll(
            PropTestConfig(iterations = NUM_RUNS, seed = PROPERTY_SEED + 2),
            Arb.int(2..50),
        ) { gapSeq ->
            val session = sessionId(gapSeq)
            val applied = mutableListOf<AgentWireEnvelope>()
            val subscriptions = mutableListOf<AgentWireEnvelope>()
            val instance = AgentEventApplier(
                onEvent = { applied += it },
                onSubscribe = { subscriptions += it },
                onApprovalWithdrawn = {},
            )

            instance.apply(agentEvent(session, gapSeq, "STATUS", mapOf("status" to "RUNNING")))

            applied.shouldBeEmpty()
            subscriptions shouldHaveSize 1
            subscriptions.single().type shouldBe "agent.subscribe"
            subscriptions.single().payload shouldBe mapOf(
                "agent_session_id" to session,
                "from_seq" to 1,
            )
        }
    }

    "Property A3: an interleaved live gap requests only the missing suffix" {
        checkAll(
            PropTestConfig(iterations = NUM_RUNS, seed = PROPERTY_SEED + 3),
            Arb.int(2..50),
        ) { missingSeq ->
            val session = sessionId(missingSeq)
            val applied = mutableListOf<AgentWireEnvelope>()
            val subscriptions = mutableListOf<AgentWireEnvelope>()
            val instance = AgentEventApplier(
                onEvent = { applied += it },
                onSubscribe = { subscriptions += it },
                onApprovalWithdrawn = {},
            )

            instance.apply(agentEvent(session, 1, "STATUS", mapOf("status" to "RUNNING")))
            instance.apply(agentEvent(session, missingSeq + 1, "STATUS", mapOf("status" to "IDLE")))

            applied.map { (it.payload["seq"] as Number).toInt() } shouldBe listOf(1)
            subscriptions shouldHaveSize 1
            subscriptions.single().payload shouldBe mapOf(
                "agent_session_id" to session,
                "from_seq" to 2,
            )
        }
    }

    "Property A3: merged_seq_to advances the per-session cursor" {
        val session = sessionId(14)
        val applied = mutableListOf<AgentWireEnvelope>()
        val subscriptions = mutableListOf<AgentWireEnvelope>()
        val instance = AgentEventApplier(
            onEvent = { applied += it },
            onSubscribe = { subscriptions += it },
            onApprovalWithdrawn = {},
        )

        instance.apply(agentEvent(session, 1, "MESSAGE_CHUNK", mapOf("text" to "abc", "merged_seq_to" to 3)))
        instance.apply(agentEvent(session, 4, "STATUS", mapOf("status" to "IDLE")))

        applied shouldHaveSize 2
        subscriptions.shouldBeEmpty()
        (applied[1].payload["seq"] as Number).toInt() shouldBe 4
    }

    "Property A3: withdrawn approvals are removed from the approval surface" {
        val session = sessionId(14)
        val proposal = sessionId(99)
        val applied = mutableListOf<AgentWireEnvelope>()
        val subscriptions = mutableListOf<AgentWireEnvelope>()
        val withdrawn = mutableListOf<String>()
        val instance = AgentEventApplier(
            onEvent = { applied += it },
            onSubscribe = { subscriptions += it },
            onApprovalWithdrawn = { withdrawn += it },
        )

        instance.apply(agentEvent(
            session,
            1,
            "PERMISSION_REQUEST",
            mapOf("proposal_id" to proposal, "request_id" to "request-1"),
        ))
        instance.apply(envelope(
            "withdrawn-1",
            "hitl.request.withdrawn",
            mapOf("proposal_id" to proposal),
        ))

        withdrawn shouldContainExactly listOf(proposal)
        instance.pendingApprovals() shouldNotContain proposal
    }
})
