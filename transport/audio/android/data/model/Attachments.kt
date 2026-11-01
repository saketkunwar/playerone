package com.example.data.model

import com.squareup.moshi.Moshi
import com.squareup.moshi.Types
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory

enum class UploadState { UPLOADING, READY, FAILED }

/** An attachment staged in the composer before it is sent. */
data class PendingAttachment(
    val localId: String,
    val name: String,
    val mime: String,
    val size: Long,
    val localPath: String,
    val isImage: Boolean,
    val state: UploadState = UploadState.UPLOADING,
    val remoteId: String? = null,
    val error: String? = null
)

/** (De)serialize the attachment list persisted on a message row. */
object AttachmentCodec {
    private val moshi = Moshi.Builder().addLast(KotlinJsonAdapterFactory()).build()
    private val listType = Types.newParameterizedType(List::class.java, ChatAttachment::class.java)
    private val adapter = moshi.adapter<List<ChatAttachment>>(listType)

    fun toJson(items: List<ChatAttachment>): String = try {
        adapter.toJson(items)
    } catch (e: Exception) {
        "[]"
    }

    fun fromJson(json: String?): List<ChatAttachment> = try {
        if (json.isNullOrBlank()) emptyList() else adapter.fromJson(json) ?: emptyList()
    } catch (e: Exception) {
        emptyList()
    }
}
