package com.example.capme.mode

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private class FakeClock { var t = 1_000_000L }

private class FakeScreen(var on: Boolean = false) : ScreenStateSource {
    var l: (Boolean) -> Unit = {}
    override val isInteractive get() = on
    override fun setListener(listener: (Boolean) -> Unit) { l = listener }
    fun set(v: Boolean) { on = v; l(v) }
}

private class FakeHeadphones(var c: Boolean = false) : HeadphoneStateSource {
    var l: (Boolean) -> Unit = {}
    override val isConnected get() = c
    override fun setListener(listener: (Boolean) -> Unit) { l = listener }
    fun set(v: Boolean) { c = v; l(v) }
}

private class FakeActivity(override var current: ActivityState = ActivityState.UNKNOWN) : ActivityRecognitionSource {
    var l: (ActivityState) -> Unit = {}
    var started = false
    override fun setListener(listener: (ActivityState) -> Unit) { l = listener }
    override fun start() { started = true }
    override fun stop() { started = false }
    fun set(a: ActivityState) { current = a; l(a) }
}

private class FakeScheduler(val clock: FakeClock) : ModeScheduler {
    class Job(val at: Long, val action: () -> Unit) { var cancelled = false }
    val jobs = mutableListOf<Job>()
    override fun schedule(delayMs: Long, action: () -> Unit): Cancellable {
        val j = Job(clock.t + delayMs, action)
        jobs.add(j)
        return Cancellable { j.cancelled = true }
    }
    fun advance(ms: Long) {
        val target = clock.t + ms
        while (true) {
            val j = jobs.filter { !it.cancelled && it.at <= target }.minByOrNull { it.at } ?: break
            jobs.remove(j)
            clock.t = maxOf(clock.t, j.at)
            j.action()
        }
        clock.t = target
    }
}

private class Rig(
    screen: Boolean = false, headphones: Boolean = false,
    activity: ActivityState = ActivityState.UNKNOWN,
) {
    val clock = FakeClock()
    val screen = FakeScreen(screen)
    val hp = FakeHeadphones(headphones)
    val act = FakeActivity(activity)
    val sched = FakeScheduler(clock)
    val sent = mutableListOf<Map<String, Any?>>()
    val d = ModeDetector(this.screen, hp, act, sched, { sent.add(it) }, { clock.t })
    val modes get() = sent.map { it["cognitive_mode"] }
}

class ModeDetectorAndroidTest : FunSpec({
    test("rules R5 R6 R7 and the unavailable activity case") {
        fun ev(i: Boolean, since: Long, h: Boolean, a: ActivityState, now: Long = 100_000) =
            AndroidModeRules.evaluate(ModeInputs(i, since, h, a), now)
        ev(true, 0, false, ActivityState.WALKING) shouldBe CognitiveMode.MODE_2_GLANCEABLE
        ev(true, 90_000, false, ActivityState.STILL) shouldBe CognitiveMode.MODE_2_GLANCEABLE
        ev(true, 80_001, false, ActivityState.STILL) shouldBe CognitiveMode.MODE_2_GLANCEABLE
        ev(true, 80_000, false, ActivityState.STILL) shouldBe CognitiveMode.MODE_3_DEEP_AUDIT
        ev(true, 0, false, ActivityState.UNKNOWN) shouldBe null
        ev(false, 0, true, ActivityState.RUNNING) shouldBe CognitiveMode.MODE_1_KINETIC
        ev(false, 0, false, ActivityState.RUNNING) shouldBe null
        ev(false, 0, true, ActivityState.STILL) shouldBe null
        ev(false, 0, true, ActivityState.UNKNOWN) shouldBe null
    }

    test("connect with no rule defaults to GLANCEABLE and sends mode.state with Android device class") {
        val r = Rig()
        r.d.onConnect()
        r.sent.size shouldBe 1
        r.sent[0]["cognitive_mode"] shouldBe "MODE_2_GLANCEABLE"
        r.sent[0]["device_class"] shouldBe "MOBILE_PORTRAIT_TOUCH"
        r.sent[0]["manual_override"] shouldBe false
        r.sent[0]["affect"] shouldBe null
        r.sent[0]["activity_state"] shouldBe "UNKNOWN"
        r.sent[0].keys shouldBe setOf("cognitive_mode", "device_class", "manual_override", "affect", "activity_state")
        r.act.started shouldBe true
    }

    test("connect evaluates rules: headphones, screen off, moving gives KINETIC") {
        val r = Rig(screen = false, headphones = true, activity = ActivityState.WALKING)
        r.d.onConnect()
        r.modes shouldBe listOf("MODE_1_KINETIC")
    }

    test("reconnect keeps the session mode and resends it") {
        val r = Rig()
        r.d.onConnect()
        r.d.selectManual(CognitiveMode.MODE_3_DEEP_AUDIT)
        r.d.onConnect()
        r.modes shouldBe listOf("MODE_2_GLANCEABLE", "MODE_3_DEEP_AUDIT", "MODE_3_DEEP_AUDIT")
        r.sent.last()["manual_override"] shouldBe true
    }

    test("still user becomes DEEP_AUDIT via the 20 s timer without another input") {
        val r = Rig(screen = true, activity = ActivityState.STILL)
        r.d.onConnect()
        r.modes shouldBe listOf("MODE_2_GLANCEABLE")
        r.sched.advance(19_999)
        r.modes.size shouldBe 1
        r.sched.advance(1)
        // 20 s elapsed after connect, but spacing (10 s) is satisfied
        r.modes shouldBe listOf("MODE_2_GLANCEABLE", "MODE_3_DEEP_AUDIT")
    }

    test("automatic changes are spaced 10 s and re-evaluated when the interval ends") {
        val r = Rig(screen = true, activity = ActivityState.WALKING)
        r.d.onConnect() // GLANCEABLE at t0
        r.sched.advance(3_000)
        r.screen.set(false); r.hp.set(true) // R6 target KINETIC, blocked until t0+10 s
        r.modes.size shouldBe 1
        r.sched.advance(6_999)
        r.modes.size shouldBe 1
        r.sched.advance(1)
        r.modes shouldBe listOf("MODE_2_GLANCEABLE", "MODE_1_KINETIC")
    }

    test("a change after the interval is applied immediately") {
        val r = Rig(screen = true, activity = ActivityState.WALKING)
        r.d.onConnect()
        r.sched.advance(10_000)
        r.screen.set(false); r.hp.set(true)
        r.modes shouldBe listOf("MODE_2_GLANCEABLE", "MODE_1_KINETIC")
    }

    test("re-evaluation drops a stale target if inputs reverted") {
        val r = Rig(screen = true, activity = ActivityState.WALKING)
        r.d.onConnect()
        r.screen.set(false); r.hp.set(true)
        r.screen.set(true)
        r.sched.advance(20_000)
        r.modes shouldBe listOf("MODE_2_GLANCEABLE")
    }

    test("no applicable rule retains the mode") {
        val r = Rig(screen = true, activity = ActivityState.WALKING)
        r.d.onConnect()
        r.sched.advance(30_000)
        r.act.set(ActivityState.UNKNOWN)
        r.sched.advance(30_000)
        r.d.currentMode shouldBe CognitiveMode.MODE_2_GLANCEABLE
        r.modes.size shouldBe 2 // connect + activity_state change
        r.sent.last()["activity_state"] shouldBe "UNKNOWN"
    }

    test("manual selection holds the mode, is exempt from spacing and suspends automatic changes") {
        val r = Rig(screen = true, activity = ActivityState.WALKING)
        r.d.onConnect()
        r.d.selectManual(CognitiveMode.MODE_3_DEEP_AUDIT) // within 10 s
        r.sent.last()["manual_override"] shouldBe true
        r.modes.last() shouldBe "MODE_3_DEEP_AUDIT"
        r.sched.advance(60_000)
        r.screen.set(false); r.hp.set(true)
        r.sched.advance(60_000)
        r.d.currentMode shouldBe CognitiveMode.MODE_3_DEEP_AUDIT
        r.modes.size shouldBe 2
    }

    test("clearing the override evaluates immediately and ignores spacing") {
        val r = Rig(screen = false, headphones = true, activity = ActivityState.RUNNING)
        r.d.onConnect() // KINETIC
        r.d.selectManual(CognitiveMode.MODE_3_DEEP_AUDIT)
        r.d.clearManualOverride() // same instant, inside the 10 s window
        r.sent.last()["manual_override"] shouldBe false
        r.sent.last()["cognitive_mode"] shouldBe "MODE_1_KINETIC"
    }

    test("clearing the override with no applicable rule keeps the mode and reports override false") {
        val r = Rig()
        r.d.onConnect()
        r.d.selectManual(CognitiveMode.MODE_3_DEEP_AUDIT)
        r.d.clearManualOverride()
        r.sent.last()["manual_override"] shouldBe false
        r.sent.last()["cognitive_mode"] shouldBe "MODE_3_DEEP_AUDIT"
    }

    test("activity change that does not change the mode still reports activity_state once") {
        val r = Rig(screen = true, activity = ActivityState.WALKING)
        r.d.onConnect()
        r.act.set(ActivityState.RUNNING)
        r.modes.size shouldBe 2
        r.sent.last()["activity_state"] shouldBe "RUNNING"
    }

    test("modeStatePayload carries only the permitted keys") {
        modeStatePayload(CognitiveMode.MODE_1_KINETIC, false, ActivityState.STILL).keys shouldBe
            setOf("cognitive_mode", "device_class", "manual_override", "affect", "activity_state")
    }
})
