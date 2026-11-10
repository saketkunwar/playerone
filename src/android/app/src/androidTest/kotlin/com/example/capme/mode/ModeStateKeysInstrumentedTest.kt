package com.example.capme.mode

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith

/** Outbound `mode.state` keys and the affect privacy perimeter (Req 16.4, 16.6). */
@RunWith(AndroidJUnit4::class)
class ModeStateKeysInstrumentedTest {
    private fun affect(confidence: Double): Map<String, Any?> = mapOf(
        "arousal_phys" to 0.5, "frustration_ui" to 0.1, "urgency_task" to 0.2, "fatigue_cog" to 0.3,
        "confidence" to confidence, "updated_at" to 1_700_000_000_000L,
        "raw_hr" to 88, "latency_ms" to 12,
    )

    @Test
    fun payloadHasExactlyTheMessageKeys() {
        val p = modeStatePayload(CognitiveMode.MODE_2_GLANCEABLE, false, ActivityState.values().first())
        assertEquals(
            setOf("cognitive_mode", "device_class", "manual_override", "affect", "activity_state"),
            p.keys,
        )
        assertEquals("MOBILE_PORTRAIT_TOUCH", p["device_class"])
    }

    @Test
    fun affectCarriesOnlyTheSixPermittedKeys() {
        val p = modeStatePayload(CognitiveMode.MODE_1_KINETIC, true, ActivityState.values().first(), affect(0.8))
        @Suppress("UNCHECKED_CAST")
        val a = p["affect"] as Map<String, Any?>
        assertNotNull(a)
        assertEquals(MODE_STATE_AFFECT_KEYS.toSet(), a.keys)
    }

    @Test
    fun affectIsNullBelowConfidenceThreshold() {
        val p = modeStatePayload(CognitiveMode.MODE_3_DEEP_AUDIT, false, ActivityState.values().first(), affect(0.39))
        assertTrue(p.containsKey("affect"))
        assertNull(p["affect"])
    }

    @Test
    fun affectAtThresholdIsSent() {
        val p = modeStatePayload(CognitiveMode.MODE_3_DEEP_AUDIT, false, ActivityState.values().first(), affect(0.40))
        assertNotNull(p["affect"])
    }

    private fun assertTrue(b: Boolean) = org.junit.Assert.assertTrue(b)
}
