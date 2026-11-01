package com.example.data.remote

import com.example.data.model.AgentMessagePayload
import com.example.data.model.ApprovalRequestPayload
import com.example.data.model.AssumptionLoggedPayload
import com.example.data.model.ChatAttachment
import com.example.data.model.IcePatchPayload
import com.example.data.model.SdpAnswerPayload
import com.example.data.model.SdpOfferPayload
import com.example.data.model.DecisionRequestPayload
import com.example.data.model.DeviceRegistrationPayload
import com.example.data.model.GraphReadyPayload
import com.example.data.model.TaskStatusPayload
import okhttp3.MultipartBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.POST
import retrofit2.http.Part
import retrofit2.http.PATCH
import retrofit2.http.Path
import retrofit2.http.Query
import retrofit2.http.Streaming
interface VoiceBridgeApiService {
    @GET("messages")
    suspend fun getMessages(
        @Query("since") since: Long? = null
    ): Response<List<AgentMessagePayload>>

    @GET("tasks")
    suspend fun getTasks(): Response<List<TaskStatusPayload>>

    @GET("decisions")
    suspend fun getDecisions(
        @Query("status") status: String = "open"
    ): Response<List<DecisionRequestPayload>>

    @GET("approvals")
    suspend fun getApprovals(
        @Query("status") status: String = "open"
    ): Response<List<ApprovalRequestPayload>>

    @GET("assumptions")
    suspend fun getAssumptions(
        @Query("since") since: Long? = null
    ): Response<List<AssumptionLoggedPayload>>

    @GET("graphs/{id}")
    suspend fun getGraphById(
        @Path("id") graphId: String
    ): Response<GraphReadyPayload>

    @POST("devices")
    suspend fun registerDevice(
        @Body payload: DeviceRegistrationPayload
    ): Response<Map<String, Any?>>

    @Multipart
    @POST("upload")
    suspend fun uploadAttachment(
        @Part file: MultipartBody.Part
    ): Response<ChatAttachment>

    @POST("tts")
    @Streaming
    suspend fun synthesizeSpeech(
        @Body payload: Map<String, String>
    ): Response<okhttp3.ResponseBody>

    @POST("jobs")
    suspend fun startJob(
        @Body payload: Map<String, String>
    ): Response<Map<String, Any?>>

    @POST("digest")
    suspend fun requestDigest(): Response<Map<String, Any?>>

    @POST("api/offer")
    suspend fun webrtcOffer(
        @Body offer: SdpOfferPayload
    ): Response<SdpAnswerPayload>

    @PATCH("api/offer")
    suspend fun webrtcPatch(
        @Body patch: IcePatchPayload
    ): Response<Map<String, Any?>>
}
