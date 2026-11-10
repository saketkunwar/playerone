package com.example.capme.compiler

import com.squareup.moshi.JsonAdapter
import com.squareup.moshi.JsonReader
import com.squareup.moshi.JsonWriter
import com.squareup.moshi.Moshi

/** Writes `pulseNodeId` even when null, as the D-4 fixtures require; every other null is omitted. */
class RenderPlanJsonAdapter(moshi: Moshi) : JsonAdapter<RenderPlan>() {
    private val component = moshi.adapter(ComponentSpec::class.java)

    override fun toJson(writer: JsonWriter, value: RenderPlan?) {
        if (value == null) { writer.nullValue(); return }
        writer.beginObject()
        writer.name("cell").value(value.cell)
        writer.name("components").beginArray()
        value.components.forEach { component.toJson(writer, it) }
        writer.endArray()
        writer.name("pulseNodeId")
        val previous = writer.serializeNulls
        writer.serializeNulls = true
        writer.value(value.pulseNodeId)
        writer.serializeNulls = previous
        writer.name("camera").beginObject().name("dy").value(value.camera.dy).endObject()
        writer.endObject()
    }

    override fun fromJson(reader: JsonReader): RenderPlan? =
        throw UnsupportedOperationException("RenderPlan is write-only")
}
