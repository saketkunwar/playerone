package com.example.data.model

import com.squareup.moshi.Json
import com.squareup.moshi.JsonClass

@JsonClass(generateAdapter = true)
data class Envelope(
    @Json(name = "v") val v: Int = 1,
    @Json(name = "id") val id: String,
    @Json(name = "type") val type: String,
    @Json(name = "ts") val ts: Long = System.currentTimeMillis(),
    @Json(name = "payload") val payload: Map<String, Any?> = emptyMap()
)

@JsonClass(generateAdapter = true)
data class AgentMessagePayload(
    @Json(name = "message_id") val messageId: String,
    @Json(name = "task_id") val taskId: String? = null,
    @Json(name = "text") val text: String,
    @Json(name = "spoken_summary") val spokenSummary: String? = null,
    @Json(name = "ring") val ring: Boolean = false,
    @Json(name = "final") val isFinal: Boolean = true,
    @Json(name = "role") val role: String? = null,
    @Json(name = "device_id") val deviceId: String? = null,
    @Json(name = "ts") val ts: Long = 0L,
    @Json(name = "seq") val seq: Long = 0L,
    @Json(name = "attachments") val attachments: List<ChatAttachment> = emptyList()
)

/** A stored attachment (also the POST /upload response). `localPath` is device-only. */
@JsonClass(generateAdapter = true)
data class ChatAttachment(
    @Json(name = "id") val id: String,
    @Json(name = "name") val name: String = "",
    @Json(name = "mime") val mime: String = "",
    @Json(name = "size") val size: Long = 0L,
    @Json(name = "url") val url: String = "",
    @Json(name = "localPath") val localPath: String? = null
) {
    val isImage: Boolean get() = mime.startsWith("image/")
}

@JsonClass(generateAdapter = true)
data class CallRingPayload(
    @Json(name = "reason") val reason: String, // "response", "blocker", "done"
    @Json(name = "message_id") val messageId: String? = null,
    @Json(name = "decision_id") val decisionId: String? = null,
    @Json(name = "headline") val headline: String
)

@JsonClass(generateAdapter = true)
data class DecisionOption(
    @Json(name = "id") val id: String,
    @Json(name = "label") val label: String,
    @Json(name = "detail") val detail: String? = null
)

@JsonClass(generateAdapter = true)
data class DecisionRequestPayload(
    @Json(name = "decision_id") val decisionId: String? = null,
    @Json(name = "task_id") val taskId: String? = null,
    @Json(name = "question") val question: String,
    @Json(name = "options") val options: List<DecisionOption> = emptyList(),
    @Json(name = "recommended_id") val recommendedId: String? = null,
    @Json(name = "spoken_summary") val spokenSummary: String? = null,
    @Json(name = "waiting_on") val waitingOn: String? = null,
    @Json(name = "auto_proceed_after_s") val autoProceedAfterS: Int? = null,
    @Json(name = "ring") val ring: Boolean = false
)

@JsonClass(generateAdapter = true)
data class DecisionResolvedPayload(
    @Json(name = "decision_id") val decisionId: String,
    @Json(name = "by") val by: String, // "user", "timeout", "memory"
    @Json(name = "option_id") val optionId: String? = null
)

@JsonClass(generateAdapter = true)
data class ApprovalRequestPayload(
    @Json(name = "approval_id") val approvalId: String,
    @Json(name = "action") val action: String,
    @Json(name = "detail") val detail: String,
    @Json(name = "risk") val risk: String // "low", "medium", "high"
)

@JsonClass(generateAdapter = true)
data class TaskStatusPayload(
    @Json(name = "task_id") val taskId: String,
    @Json(name = "title") val title: String,
    @Json(name = "state") val state: String, // "running", "parked", "blocked", "done", "failed"
    @Json(name = "summary") val summary: String? = null,
    @Json(name = "updated_at") val updatedAt: Long = System.currentTimeMillis()
)

@JsonClass(generateAdapter = true)
data class TaskEventPayload(
    @Json(name = "task_id") val taskId: String,
    @Json(name = "kind") val kind: String,
    @Json(name = "text") val text: String,
    @Json(name = "ts") val ts: Long = System.currentTimeMillis(),
    @Json(name = "device_id") val deviceId: String? = null
)

@JsonClass(generateAdapter = true)
data class GraphReadyPayload(
    @Json(name = "graph_id") val graphId: String,
    @Json(name = "title") val title: String,
    @Json(name = "format") val format: String, // "png" or "html"
    @Json(name = "url") val url: String
)

@JsonClass(generateAdapter = true)
data class AssumptionLoggedPayload(
    @Json(name = "task_id") val taskId: String? = null,
    @Json(name = "text") val text: String,
    @Json(name = "ts") val ts: Long = System.currentTimeMillis()
)

@JsonClass(generateAdapter = true)
data class NoticePayload(
    @Json(name = "level") val level: String, // "info" or "done"
    @Json(name = "text") val text: String
)

// App to backend payloads
@JsonClass(generateAdapter = true)
data class TextInputPayload(
    @Json(name = "text") val text: String
)

@JsonClass(generateAdapter = true)
data class DecisionAnswerPayload(
    @Json(name = "decision_id") val decisionId: String,
    @Json(name = "option_id") val optionId: String? = null,
    @Json(name = "free_text") val freeText: String? = null
)

@JsonClass(generateAdapter = true)
data class ApprovalAnswerPayload(
    @Json(name = "approval_id") val approvalId: String,
    @Json(name = "approved") val approved: Boolean
)

@JsonClass(generateAdapter = true)
data class ControlPayload(
    @Json(name = "action") val action: String, // "stop", "pause", "resume"
    @Json(name = "task_id") val taskId: String? = null
)

@JsonClass(generateAdapter = true)
data class DeviceStatePayload(
    @Json(name = "in_call") val inCall: Boolean,
    @Json(name = "push_to_talk") val pushToTalk: Boolean,
    @Json(name = "do_not_disturb") val doNotDisturb: Boolean
)

@JsonClass(generateAdapter = true)
data class AckPayload(
    @Json(name = "id") val id: String
)

// WebRTC call signaling (SmallWebRTC: POST /api/offer + PATCH /api/offer)
@JsonClass(generateAdapter = true)
data class SdpOfferPayload(
    @Json(name = "sdp") val sdp: String,
    @Json(name = "type") val type: String = "offer",
    @Json(name = "pc_id") val pcId: String? = null
)

@JsonClass(generateAdapter = true)
data class SdpAnswerPayload(
    @Json(name = "sdp") val sdp: String,
    @Json(name = "type") val type: String,
    @Json(name = "pc_id") val pcId: String? = null
)

@JsonClass(generateAdapter = true)
data class IceCandidatePayload(
    @Json(name = "candidate") val candidate: String,
    @Json(name = "sdp_mid") val sdpMid: String?,
    @Json(name = "sdp_mline_index") val sdpMLineIndex: Int?
)

@JsonClass(generateAdapter = true)
data class IcePatchPayload(
    @Json(name = "pc_id") val pcId: String,
    @Json(name = "candidates") val candidates: List<IceCandidatePayload>
)

@JsonClass(generateAdapter = true)
data class DeviceRegistrationPayload(
    @Json(name = "device_name") val deviceName: String,
    @Json(name = "push_token") val pushToken: String,
    @Json(name = "platform") val platform: String = "android"
)
