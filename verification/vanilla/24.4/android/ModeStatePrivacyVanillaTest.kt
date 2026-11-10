package capme.vanilla.`24_4`

import com.example.capme.affect.AffectEstimate
import com.example.capme.mode.ActivityState
import com.example.capme.mode.CognitiveMode
import com.example.capme.mode.modeStatePayload
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.collections.shouldContainExactlyInAnyOrder
import io.kotest.matchers.maps.shouldContainKey
import io.kotest.matchers.nulls.shouldBeNull
import io.kotest.matchers.nulls.shouldNotBeNull
import io.kotest.matchers.shouldBe
import io.kotest.property.Arb
import io.kotest.property.arbitrary.double
import io.kotest.property.arbitrary.enum
import io.kotest.property.arbitrary.long
import io.kotest.property.checkAll

private val TOP_KEYS = listOf("cognitive_mode", "device_class", "manual_override", "affect", "activity_state")
private val AFFECT_KEYS =
    listOf("arousal_phys", "frustration_ui", "urgency_task", "fatigue_cog", "confidence", "updated_at")

private fun affectMap(confidence: Double, extra: Map<String, Any?> = emptyMap()): Map<String, Any?> =
    AffectEstimate(0.5, 0.2, 0.1, 0.3, confidence, 12345L).toPayload() + extra

class ModeStatePrivacyVanillaTest : FunSpec({
    test("top-level keys are exactly the five from Req 3.3") {
        val p = modeStatePayload(CognitiveMode.MODE_2_GLANCEABLE, false, ActivityState.STILL, null)
        p.keys shouldContainExactlyInAnyOrder TOP_KEYS
    }

    test("device_class is MOBILE_PORTRAIT_TOUCH") {
        modeStatePayload(CognitiveMode.MODE_1_KINETIC, true, ActivityState.WALKING)["device_class"] shouldBe
            "MOBILE_PORTRAIT_TOUCH"
    }

    test("affect key is present and null when no estimate") {
        val p = modeStatePayload(CognitiveMode.MODE_3_DEEP_AUDIT, false, ActivityState.UNKNOWN, null)
        p shouldContainKey "affect"
        p["affect"].shouldBeNull()
    }

    test("affect with confidence >= 0.40 carries exactly the six keys") {
        @Suppress("UNCHECKED_CAST")
        val a = modeStatePayload(CognitiveMode.MODE_2_GLANCEABLE, false, ActivityState.STILL, affectMap(0.8))["affect"]
            as Map<String, Any?>?
        a.shouldNotBeNull()
        a.keys shouldContainExactlyInAnyOrder AFFECT_KEYS
        a["confidence"] shouldBe 0.8
        a["updated_at"] shouldBe 12345L
    }

    test("affect at exactly 0.40 is sent") {
        modeStatePayload(CognitiveMode.MODE_2_GLANCEABLE, false, ActivityState.STILL, affectMap(0.40))["affect"]
            .shouldNotBeNull()
    }

    test("affect below 0.40 is null (Req 16.6)") {
        modeStatePayload(CognitiveMode.MODE_2_GLANCEABLE, false, ActivityState.STILL, affectMap(0.39))["affect"]
            .shouldBeNull()
    }

    test("raw telemetry smuggled into the affect map is stripped (Req 16.4)") {
        val raw = mapOf<String, Any?>(
            "accel_samples" to listOf(1.0, 2.0),
            "latency_ms" to 1800,
            "retry_count" to 3,
            "session_minutes" to 42,
        )
        @Suppress("UNCHECKED_CAST")
        val a = modeStatePayload(
            CognitiveMode.MODE_2_GLANCEABLE, false, ActivityState.STILL, affectMap(0.9, raw),
        )["affect"] as Map<String, Any?>?
        a.shouldNotBeNull()
        a.keys shouldContainExactlyInAnyOrder AFFECT_KEYS
    }

    test("no raw telemetry key appears anywhere in the payload") {
        val p = modeStatePayload(
            CognitiveMode.MODE_2_GLANCEABLE, false, ActivityState.STILL,
            affectMap(0.9, mapOf("latency_ms" to 1)),
        )
        p.toString().contains("latency_ms") shouldBe false
    }

    test("property: payload shape holds for any mode, activity, confidence and timestamp") {
        checkAll(
            Arb.enum<CognitiveMode>(), Arb.enum<ActivityState>(),
            Arb.double(0.0, 1.0), Arb.long(0L, Long.MAX_VALUE / 2),
        ) { mode, act, conf, ts ->
            val est = AffectEstimate(conf, conf, conf, conf, conf, ts)
            val p = modeStatePayload(mode, false, act, est.toPayload() + ("raw" to listOf(1.0)))
            p.keys shouldContainExactlyInAnyOrder TOP_KEYS
            @Suppress("UNCHECKED_CAST")
            val a = p["affect"] as Map<String, Any?>?
            if (conf < 0.40) a.shouldBeNull() else {
                a.shouldNotBeNull()
                a.keys shouldContainExactlyInAnyOrder AFFECT_KEYS
            }
        }
    }
})
