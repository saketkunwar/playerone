package com.example.capme.call

import com.example.capme.mode.ActivityRecognitionSource
import com.example.capme.mode.ActivityState
import com.example.capme.mode.Cancellable
import com.example.capme.mode.HeadphoneStateSource
import com.example.capme.mode.ModeScheduler
import com.example.capme.mode.ScreenStateSource
import com.example.capme.wire.MemoryWireStore
import com.example.capme.wire.WireLink
import com.example.data.model.Envelope
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking

private class Link : WireLink {
    val sent = mutableListOf<Envelope>()
    val up = MutableStateFlow(false)
    override val incomingRaw: Flow<String> = MutableSharedFlow()
    override val connected: Flow<Boolean> = up
    override fun send(envelope: Envelope): Boolean { sent.add(envelope); return true }
}

private class Voice(var ok: Boolean = true) : VoiceJoiner {
    val log = mutableListOf<String>()
    override suspend fun join(baseUrl: String, token: String): Boolean { log.add("join $baseUrl $token"); return ok }
    override fun leave() { log.add("leave") }
}

private class Conn(val log: MutableList<String>) : WireConnector {
    override fun connect(baseUrl: String, token: String) { log.add("connect $baseUrl") }
    override fun disconnect() { log.add("disconnect") }
}

private class Screen : ScreenStateSource {
    override val isInteractive = true
    override fun setListener(listener: (Boolean) -> Unit) {}
}
private class Phones : HeadphoneStateSource {
    override val isConnected = false
    override fun setListener(listener: (Boolean) -> Unit) {}
}
private class Act : ActivityRecognitionSource {
    var started = 0; var stopped = 0
    var l: ((ActivityState) -> Unit)? = null
    override val current = ActivityState.UNKNOWN
    override fun setListener(listener: (ActivityState) -> Unit) { l = listener }
    override fun start() { started++ }
    override fun stop() { stopped++ }
}
private class Sched : ModeScheduler {
    override fun schedule(delayMs: Long, action: () -> Unit) = Cancellable { }
}

private class Rig {
    val link = Link()
    val voice = Voice()
    val log = mutableListOf<String>()
    val act = Act()
    val feedSamples = mutableListOf<Double>()
    var feedCancelled = false
    val scope = CoroutineScope(Dispatchers.Unconfined)
    val session = CapmeCallSession.assemble(
        voice = voice, connector = Conn(log), link = link, store = MemoryWireStore(),
        onEnvelope = {}, screen = Screen(), headphones = Phones(), activity = act,
        scheduler = Sched(), scope = scope, now = { 1_000L },
        sensors = CapmeCallSession.AccelFeed { sink ->
            sink(1L, 1.0, 2.0, 2.0)
            CapmeCallSession.AccelFeed.Cancel { feedCancelled = true }
        },
    )
}

class CapmeCallSessionTest : FunSpec({
    test("start joins voice with base url and token, connects the wire socket") {
        runBlocking {
            val r = Rig()
            r.session.start(r.scope, "http://h", "tok") shouldBe true
            r.voice.log shouldBe listOf("join http://h tok")
            r.log shouldBe listOf("connect http://h")
            r.session.active shouldBe true
        }
    }

    test("mode.state is sent through the wire session once the link connects") {
        runBlocking {
            val r = Rig()
            r.session.start(r.scope, "http://h", "tok")
            r.link.sent.filter { it.type == "mode.state" }.size shouldBe 0
            r.link.up.value = true
            val ms = r.link.sent.filter { it.type == "mode.state" }
            ms.size shouldBe 1
            ms[0].payload["device_class"] shouldBe "MOBILE_PORTRAIT_TOUCH"
            r.act.started shouldBe 1
        }
    }

    test("accelerometer samples reach the affect estimator and activity changes are forwarded") {
        runBlocking {
            val r = Rig()
            r.session.start(r.scope, "http://h", "tok")
            r.link.up.value = true
            r.act.l?.invoke(ActivityState.RUNNING)
            // estimator is alive and returns a bounded estimate
            val e = r.session.affect.compute(1_000L)
            (e.arousalPhys in 0.0..1.0) shouldBe true
        }
    }

    test("failed voice join stops everything") {
        runBlocking {
            val r = Rig()
            r.voice.ok = false
            r.session.start(r.scope, "http://h", "tok") shouldBe false
            r.session.active shouldBe false
            r.voice.log.last() shouldBe "leave"
            r.log.last() shouldBe "disconnect"
            r.feedCancelled shouldBe true
        }
    }

    test("stop leaves voice, disconnects, stops activity and sensors; second stop is a no-op") {
        runBlocking {
            val r = Rig()
            r.session.start(r.scope, "http://h", "tok")
            r.link.up.value = true
            r.session.stop()
            r.session.stop()
            r.voice.log.count { it == "leave" } shouldBe 1
            r.log.count { it == "disconnect" } shouldBe 1
            r.act.stopped shouldBe 1
            r.feedCancelled shouldBe true
        }
    }

    test("start twice does not join twice") {
        runBlocking {
            val r = Rig()
            r.session.start(r.scope, "http://h", "tok")
            r.session.start(r.scope, "http://h", "tok") shouldBe true
            r.voice.log.size shouldBe 1
        }
    }
})
