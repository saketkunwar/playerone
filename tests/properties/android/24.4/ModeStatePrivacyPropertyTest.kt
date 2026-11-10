package capme.properties.`24_4`

import com.example.capme.mode.ActivityState
import com.example.capme.mode.CognitiveMode
import com.example.capme.mode.modeStatePayload
import io.kotest.core.spec.style.FunSpec
import io.kotest.property.Arb
import io.kotest.property.arbitrary.bind
import io.kotest.property.arbitrary.boolean
import io.kotest.property.arbitrary.double
import io.kotest.property.arbitrary.enum
import io.kotest.property.arbitrary.list
import io.kotest.property.checkAll

/**
 * Locked Kotest harness for task 24.4, Property 33.
 *
 * Property IR
 * ===========
 * For every Mode_Detector state and every phone summary, the serialized
 * mode.state payload has exactly the five permitted top-level keys.  An
 * affect summary has exactly the six permitted fields, and no raw sensor,
 * timing, retry, barge-in, or session-length value crosses the perimeter.
 * A summary whose confidence is below 0.40 is represented by null.  A null
 * input remains null.  The test supplies deliberately forbidden fields in the
 * input map so an implementation cannot pass by merely forwarding it.
 *
 * No zero-logic Kotlin stub was present for this task.  The harness uses the
 * public builder named in the task and design Property 33:
 * com.example.capme.mode.modeStatePayload.
 */
private data class ModeStateCase(
    val mode: CognitiveMode,
    val manualOverride: Boolean,
    val activity: ActivityState,
    val affectValues: List<Double>,
)

private val modeStateCases: Arb<ModeStateCase> = Arb.bind(
    Arb.enum<CognitiveMode>(),
    Arb.boolean(),
    Arb.enum<ActivityState>(),
    Arb.list(Arb.double(0.0..1.0), 6..6),
) { mode, manualOverride, activity, affectValues ->
    ModeStateCase(mode, manualOverride, activity, affectValues)
}

private val allowedPayloadKeys = setOf(
    "cognitive_mode",
    "device_class",
    "manual_override",
    "affect",
    "activity_state",
)

private val allowedAffectKeys = setOf(
    "arousal_phys",
    "frustration_ui",
    "urgency_task",
    "fatigue_cog",
    "confidence",
    "updated_at",
)

class ModeStatePrivacyPropertyTest : FunSpec({
    test("Property 33: mode.state never serializes phone telemetry") {
        checkAll(200, modeStateCases) { case ->
            val values = case.affectValues
            val inputAffect: Map<String, Any?> = mapOf(
                "arousal_phys" to values[0],
                "frustration_ui" to values[1],
                "urgency_task" to values[2],
                "fatigue_cog" to values[3],
                "confidence" to values[4],
                "updated_at" to values[5],
                // Deliberately forbidden raw data and behavioural telemetry.
                "raw_samples" to listOf(0.25, 0.5, 0.75),
                "latency_ms" to 1234L,
                "retry_count" to 4,
                "barge_in_count" to 2,
                "session_length_minutes" to 9.0,
            )

            val payload = modeStatePayload(
                mode = case.mode,
                manualOverride = case.manualOverride,
                activity = case.activity,
                affect = inputAffect,
            )

            require(payload.keys == allowedPayloadKeys) {
                "mode.state leaked or omitted top-level keys: ${payload.keys}"
            }
            require(payload["cognitive_mode"] == case.mode.name)
            require(payload["device_class"] == "MOBILE_PORTRAIT_TOUCH")
            require(payload["manual_override"] == case.manualOverride)
            require(payload["activity_state"] == case.activity.name)

            val outboundAffect = payload["affect"]
            if (values[4] < 0.40) {
                require(outboundAffect == null) {
                    "low-confidence affect must be represented as null"
                }
            } else {
                require(outboundAffect is Map<*, *>)
                val affectMap = outboundAffect as Map<*, *>
                require(affectMap.keys == allowedAffectKeys) {
                    "mode.state leaked affect fields: ${affectMap.keys}"
                }
                require(affectMap["arousal_phys"] == values[0])
                require(affectMap["frustration_ui"] == values[1])
                require(affectMap["urgency_task"] == values[2])
                require(affectMap["fatigue_cog"] == values[3])
                require(affectMap["confidence"] == values[4])
                require(affectMap["updated_at"] == values[5])
            }

            val noAffectPayload = modeStatePayload(
                mode = case.mode,
                manualOverride = case.manualOverride,
                activity = case.activity,
                affect = null,
            )
            require(noAffectPayload.keys == allowedPayloadKeys)
            require(noAffectPayload["affect"] == null)
        }
    }
})
