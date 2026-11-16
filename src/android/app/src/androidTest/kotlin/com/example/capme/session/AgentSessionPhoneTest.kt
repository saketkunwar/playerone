package com.example.capme.session

import android.app.NotificationManager
import android.content.Context
import android.media.AudioManager
import android.os.Bundle
import android.os.SystemClock
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.example.MainActivity
import com.example.capme.connect.AesGcmTokenCipher
import com.example.capme.connect.Connection
import com.example.capme.connect.ConnectionStore
import com.example.capme.connect.SharedPrefsStore
import com.example.capme.earcon.EarconCue
import com.example.capme.earcon.EarconLog
import com.example.capme.earcon.EarconRecord
import com.example.capme.earcon.EarconSynth
import kotlin.math.abs
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Task 34.2, on a real phone against a real CAPME backend with the fake ACP agent.
 *
 * The test taps through the app: Start session, prompt, Send, then the MEDIUM permission request in
 * GLANCEABLE_MOBILE, Approve, and Open on desk. It reads the Earcons the app handed to its player from
 * [EarconLog] (it does not listen to the speaker). The desk side of "Open on desk" is checked by the host
 * probe that connected before the tap; this test checks that the app shows the backend's "Sent to desk" notice,
 * which the backend sends only when it relayed `desk.open` to at least one desk.
 *
 * Instrumentation arguments (`am instrument -e`): `capme_address`, `capme_token`, `capme_project`, `capme_prompt`.
 * The token is never logged or put in a result bundle.
 */
@RunWith(AndroidJUnit4::class)
class AgentSessionPhoneTest {
    @get:Rule
    val rule = createEmptyComposeRule()

    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context: Context = instrumentation.targetContext
    private val args = InstrumentationRegistry.getArguments()
    private lateinit var store: ConnectionStore
    private var previous: Connection? = null

    private fun arg(name: String): String = requireNotNull(args.getString(name)) { "missing instrumentation argument $name" }

    @Before
    fun connect() {
        store = ConnectionStore(SharedPrefsStore(context), AesGcmTokenCipher.keystore())
        previous = store.load()
        store.save(Connection(arg("capme_address"), arg("capme_token")))
        EarconLog.clear()
    }

    @After
    fun restore() {
        val before = previous
        if (before != null) store.save(before) else store.delete()
    }

    private fun gateState(): String {
        val audio = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val notifications = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        return "voice_call_volume=${audio.getStreamVolume(AudioManager.STREAM_VOICE_CALL)} " +
            "interruption_filter=${notifications.currentInterruptionFilter}"
    }

    private fun waitForText(text: String, timeoutMs: Long = 30_000, exact: Boolean = true) {
        try {
            rule.waitUntil(timeoutMs) { rule.onAllNodesWithText(text, substring = !exact).fetchSemanticsNodes().isNotEmpty() }
        } catch (e: androidx.compose.ui.test.ComposeTimeoutException) {
            throw AssertionError("no \"$text\" on screen after $timeoutMs ms", e)
        }
    }

    private fun waitForCue(cue: EarconCue, timeoutMs: Long = 30_000): EarconRecord {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (SystemClock.elapsedRealtime() < deadline) {
            EarconLog.snapshot().firstOrNull { it.cue == cue }?.let { return it }
            Thread.sleep(20)
        }
        throw AssertionError("$cue was never handed to the player within $timeoutMs ms; gate: ${gateState()}; log: ${EarconLog.snapshot().map { it.cue }}")
    }

    private fun waitForEnd(cue: EarconCue, timeoutMs: Long = 5_000): EarconRecord {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (SystemClock.elapsedRealtime() < deadline) {
            EarconLog.snapshot().firstOrNull { it.cue == cue && it.endedNanos != null }?.let { return it }
            Thread.sleep(20)
        }
        throw AssertionError("the $cue track did not report its end within $timeoutMs ms")
    }

    @Test
    fun approveMediumRequestHearCuesAndOpenOnDesk() {
        val project = arg("capme_project")
        val scenario = ActivityScenario.launch(MainActivity::class.java)
        val t0 = SystemClock.elapsedRealtime()
        try {
            // Join: the Project list arrives over the bridge socket, then a session starts.
            waitForText(project)
            rule.onAllNodesWithText("Start session")[0].performClick()

            // The session page opens in GLANCEABLE_MOBILE ("Details" is the switch to DEEP_AUDIT_MOBILE).
            rule.waitUntil(30_000) { rule.onAllNodes(hasSetTextAction()).fetchSemanticsNodes().isNotEmpty() }
            rule.onNodeWithText("Details").assertExists()
            rule.onNode(hasSetTextAction()).performTextInput(arg("capme_prompt"))
            rule.onNodeWithText("Send").performClick()

            // MEDIUM request: TAP is allowed, so the thumb-zone dock shows Approve and Decline.
            waitForText("Approve")
            rule.onNodeWithText("Decline").assertExists()
            rule.onNodeWithText("Pending approvals").assertExists()
            rule.onNodeWithText("Details").assertExists() // still the glance view
            val prompt = waitForCue(EarconCue.PROMPT_HITL)
            val tapNanos = SystemClock.elapsedRealtimeNanos()
            rule.onNodeWithText("Approve").performClick()

            val done = waitForCue(EarconCue.AGENT_DONE)
            val promptEnded = waitForEnd(EarconCue.PROMPT_HITL)
            val doneEnded = waitForEnd(EarconCue.AGENT_DONE)

            // Order: PROMPT_HITL, then the tap, then AGENT_DONE; PROMPT_HITL once, AGENT_DONE once.
            assertTrue("PROMPT_HITL must start before the tap", prompt.startNanos < tapNanos)
            assertTrue("AGENT_DONE must start after the tap", done.startNanos > tapNanos)
            assertEquals(1, EarconLog.snapshot().count { it.cue == EarconCue.PROMPT_HITL })
            assertEquals(1, EarconLog.snapshot().count { it.cue == EarconCue.AGENT_DONE })
            assertEquals(
                "no cue other than PROMPT_HITL and AGENT_DONE for this turn",
                listOf(EarconCue.PROMPT_HITL, EarconCue.AGENT_DONE),
                EarconLog.snapshot().map { it.cue },
            )

            // Req 9.8: each rendered Earcon is within 1 ms of its specified length.
            val specified = mapOf(EarconCue.PROMPT_HITL to 280.0, EarconCue.AGENT_DONE to 180.0)
            val rendered = specified.mapValues { (cue, _) -> EarconSynth.render(cue).size * 1000.0 / EarconSynth.SAMPLE_RATE }
            for ((cue, ms) in specified) {
                assertTrue("$cue rendered ${rendered.getValue(cue)} ms, expected $ms +-1", abs(rendered.getValue(cue) - ms) <= 1.0)
            }
            // Req 9.9 (hand-off within 5 ms) is recorded as partly met on this phone (user decision, 2026-11-10):
            // AudioTrack.play() itself takes 3 to 170 ms. The value is reported, not asserted.
            val handOffMs = listOf(prompt, done).associate { it.cue to (it.returnedNanos - it.startNanos) / 1e6 }
            // The track runs for its length: start of play() to the end marker. The marker is approximate and the
            // output latency is added, so the bounds are wide; the values are reported.
            val playedMs = mapOf(
                EarconCue.PROMPT_HITL to (promptEnded.endedNanos!! - promptEnded.startNanos) / 1e6,
                EarconCue.AGENT_DONE to (doneEnded.endedNanos!! - doneEnded.startNanos) / 1e6,
            )
            for ((cue, ms) in playedMs) {
                assertTrue("$cue played for $ms ms, specified ${specified.getValue(cue)}", ms >= specified.getValue(cue) - 5.0 && ms <= specified.getValue(cue) + 400.0)
            }

            // Open on desk: the backend answers DESK_OPENED only when a desk was connected.
            rule.onNodeWithText("Open on desk").performClick()
            waitForText("Sent to desk", 15_000)

            val out = Bundle().apply {
                putString("capme_prompt_hitl_render_ms", rendered.getValue(EarconCue.PROMPT_HITL).toString())
                putString("capme_agent_done_render_ms", rendered.getValue(EarconCue.AGENT_DONE).toString())
                putString("capme_prompt_hitl_play_call_ms", handOffMs.getValue(EarconCue.PROMPT_HITL).toString())
                putString("capme_agent_done_play_call_ms", handOffMs.getValue(EarconCue.AGENT_DONE).toString())
                putString("capme_prompt_hitl_played_ms", playedMs.getValue(EarconCue.PROMPT_HITL).toString())
                putString("capme_agent_done_played_ms", playedMs.getValue(EarconCue.AGENT_DONE).toString())
                putString("capme_tap_to_agent_done_ms", ((done.startNanos - tapNanos) / 1e6).toString())
                putString("capme_test_total_ms", (SystemClock.elapsedRealtime() - t0).toString())
                putString("capme_gate", gateState())
            }
            instrumentation.sendStatus(0, out)
            assertNotNull(out)
        } finally {
            scenario.close()
        }
    }
}
