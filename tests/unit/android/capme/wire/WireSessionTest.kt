package com.example.capme.wire

import com.example.data.model.Envelope
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.collections.shouldBeEmpty
import io.kotest.matchers.shouldBe
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.runBlocking

private class FakeLink : WireLink {
    val sent = mutableListOf<Envelope>()
    var accept = true
    override val incomingRaw: Flow<String> = emptyFlow()
    override val connected: Flow<Boolean> = emptyFlow()
    override fun send(envelope: Envelope): Boolean {
        if (accept) sent.add(envelope)
        return accept
    }
}

private const val ID1 = "11111111-1111-4111-8111-111111111111"
private const val ID2 = "22222222-2222-4222-8222-222222222222"
private const val MSG = "33333333-3333-4333-8333-333333333333"

private fun frame(id: String, type: String, payload: String = "{}", v: String = "1", ts: String = "1700000000000") =
    """{"v":$v,"id":"$id","type":"$type","ts":$ts,"payload":$payload}"""

private val NOTICE = """{"code":"X_Y","text":"hi"}"""

class WireSessionTest : FunSpec({
    fun make(): Triple<WireSession, FakeLink, MutableList<Envelope>> {
        val link = FakeLink()
        val got = mutableListOf<Envelope>()
        var n = 0
        val s = WireSession(
            link, MemoryWireStore(), { got.add(it) },
            newId = { "aaaaaaaa-aaaa-4aaa-8aaa-%012d".format(n++) }, now = { 5L },
        )
        return Triple(s, link, got)
    }

    fun acked(link: FakeLink) = link.sent.filter { it.type == "ack" }.map { it.payload["id"] }

    test("valid envelope is acked once and delivered") {
        runBlocking {
            val (s, link, got) = make()
            s.onRaw(frame(ID1, "notice", NOTICE))
            acked(link) shouldBe listOf(ID1)
            got.map { it.id } shouldBe listOf(ID1)
        }
    }

    test("incoming ack is not acked and clears the journal entry") {
        runBlocking {
            val (s, link, _) = make()
            s.onConnectionChange(true)
            val env = s.send("text.input", mapOf("text" to "x"))
            link.sent.map { it.id } shouldBe listOf(env.id)
            s.onRaw(frame(ID1, "ack", """{"id":"${env.id}"}"""))
            acked(link).shouldBeEmpty()
            link.sent.clear()
            s.onConnectionChange(false)
            s.onConnectionChange(true)
            link.sent.shouldBeEmpty() // journal empty, nothing replayed
        }
    }

    test("duplicate id is acked again but not reprocessed") {
        runBlocking {
            val (s, link, got) = make()
            s.onRaw(frame(ID1, "notice", NOTICE))
            s.onRaw(frame(ID1, "notice", NOTICE))
            acked(link) shouldBe listOf(ID1, ID1)
            got.size shouldBe 1
        }
    }

    test("unknown type is acked and ignored") {
        runBlocking {
            val (s, link, got) = make()
            s.onRaw(frame(ID1, "mystery.event"))
            acked(link) shouldBe listOf(ID1)
            got.shouldBeEmpty()
        }
    }

    test("version mismatch is acked and discarded") {
        runBlocking {
            val (s, link, got) = make()
            s.onRaw(frame(ID1, "notice", NOTICE, v = "2"))
            acked(link) shouldBe listOf(ID1)
            got.shouldBeEmpty()
        }
    }

    test("invalid payload of a known type is acked and discarded") {
        runBlocking {
            val (s, link, got) = make()
            s.onRaw(frame(ID1, "notice", """{"code":"X"}"""))
            acked(link) shouldBe listOf(ID1)
            got.shouldBeEmpty()
        }
    }

    test("malformed messages are discarded without an ack") {
        runBlocking {
            val (s, link, got) = make()
            val bad = listOf(
                "not json", "[]", "{}",
                frame("not-a-uuid", "notice", NOTICE),
                frame(MSG.replace("-4", "-1"), "notice", NOTICE),
                frame(ID1, "notice", NOTICE, v = "1.5"),
                frame(ID1, "notice", NOTICE, v = "\"1\""),
                frame(ID1, "notice", NOTICE, ts = "1.5"),
                frame(ID1, "notice", NOTICE, ts = "null"),
                frame(ID1, "notice", "[]"),
                frame(ID1, "notice", "null"),
                frame(ID1, "", NOTICE),
                """{"v":1,"id":"$ID1","type":"notice","ts":1}""", // payload missing
                """{"v":1,"id":"$ID1","ts":1,"payload":{}}""", // type missing
            )
            bad.forEach { s.onRaw(it) }
            link.sent.shouldBeEmpty()
            got.shouldBeEmpty()
        }
    }

    test("journal replays in send order on reconnect, new sends follow") {
        runBlocking {
            val (s, link, _) = make()
            val a = s.send("text.input", mapOf("text" to "a")) // offline: journaled only
            val b = s.send("text.input", mapOf("text" to "b"))
            link.sent.shouldBeEmpty()
            s.onConnectionChange(true)
            link.sent.map { it.id } shouldBe listOf(a.id, b.id)
            val c = s.send("text.input", mapOf("text" to "c"))
            link.sent.map { it.id } shouldBe listOf(a.id, b.id, c.id)
            // unacked entries are replayed again after another reconnect
            link.sent.clear()
            s.onConnectionChange(false)
            s.onConnectionChange(true)
            link.sent.map { it.id } shouldBe listOf(a.id, b.id, c.id)
        }
    }

    test("acks are never journaled") {
        runBlocking {
            val (s, link, _) = make()
            s.onRaw(frame(ID1, "notice", NOTICE))
            link.sent.clear()
            s.onConnectionChange(true)
            link.sent.shouldBeEmpty()
        }
    }

    test("known payload shapes") {
        WireProtocol.payloadValid("earcon.cue", mapOf("message_id" to MSG, "cue" to "TICK")) shouldBe true
        WireProtocol.payloadValid("earcon.cue", mapOf("message_id" to MSG, "cue" to "TICK", "x" to 1)) shouldBe false
        WireProtocol.payloadValid("ledger.update", mapOf("entry" to mapOf<String, Any?>())) shouldBe true
        WireProtocol.payloadValid("ledger.update", mapOf("entry" to "s")) shouldBe false
    }
})
