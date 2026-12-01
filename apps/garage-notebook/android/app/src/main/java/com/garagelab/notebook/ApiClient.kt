package com.garagelab.notebook

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.util.UUID

/** What a call to the server produced. The client never interprets notebook data beyond display. */
sealed class ApiResult {
    data class Ok(val status: Int, val json: JSONObject) : ApiResult()
    data class Rejected(val status: Int, val spoken: String) : ApiResult()
    object Unreachable : ApiResult()
}

/**
 * Thin HTTP client for the notebook server. It only sends requests and returns the JSON.
 * Nothing is stored on the phone: if the server cannot be reached the caller says so.
 */
class ApiClient(
    private val baseUrl: () -> String,
    /** The kind of project, used only when no project is chosen. Empty means the server's default. */
    private val profile: () -> String = { "" },
    /** The project being narrated. Empty means none is chosen. */
    private val project: () -> String = { "" },
) {

    fun postNarration(text: String): ApiResult =
        call("POST", "/narrations", requestBody(text))

    fun postClarify(run: Int, text: String): ApiResult =
        call("POST", "/narrations/$run/clarify", requestBody(text))

    fun getProfiles(): ApiResult = call("GET", "/profiles", null)

    fun getProjects(): ApiResult = call("GET", "/projects", null)

    fun postProject(name: String, kind: String): ApiResult =
        call("POST", "/projects", JSONObject().put("name", name).put("profile", kind))

    fun getRuns(): ApiResult = call("GET", "/runs" + profileQuery("?"), null)

    fun getDiff(a: Int, b: Int): ApiResult = call("GET", "/diff?a=$a&b=$b" + profileQuery("&"), null)

    fun getCausal(): ApiResult = call("GET", "/causal" + profileQuery("?"), null)

    fun postSeed(): ApiResult = call("POST", "/demo/seed" + profileQuery("?"), JSONObject())

    /** "?project=indian-club", else "?profile=woodworking", or nothing when neither is chosen. */
    private fun profileQuery(separator: String): String {
        val chosen = project().trim()
        if (chosen.isNotEmpty()) return "${separator}project=" + java.net.URLEncoder.encode(chosen, "UTF-8")
        val id = profile().trim()
        return if (id.isEmpty()) "" else "${separator}profile=" + java.net.URLEncoder.encode(id, "UTF-8")
    }

    /** Each request is self-contained: text, a fresh request id and the capture time. */
    private fun requestBody(text: String): JSONObject {
        val body = JSONObject()
            .put("text", text)
            .put("request_id", UUID.randomUUID().toString())
            .put("captured_at", Instant.now().toString())
        val chosen = project().trim()
        val id = profile().trim()
        if (chosen.isNotEmpty()) body.put("project", chosen) else if (id.isNotEmpty()) body.put("profile", id)
        return body
    }

    private fun call(method: String, path: String, body: JSONObject?): ApiResult {
        val connection = try {
            URL(baseUrl().trimEnd('/') + path).openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return ApiResult.Unreachable
        } catch (e: IllegalArgumentException) {
            return ApiResult.Unreachable
        }
        return try {
            connection.requestMethod = method
            connection.connectTimeout = 5_000
            // The server waits for the model, which can take ten seconds or more.
            connection.readTimeout = 120_000
            connection.setRequestProperty("Accept", "application/json")
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val status = connection.responseCode
            val stream = if (status < 400) connection.inputStream else connection.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
            parse(status, text)
        } catch (e: IOException) {
            ApiResult.Unreachable
        } finally {
            connection.disconnect()
        }
    }

    private fun parse(status: Int, text: String): ApiResult {
        val json = try {
            JSONObject(text)
        } catch (e: org.json.JSONException) {
            return ApiResult.Rejected(status, "The server sent an answer I could not read.")
        }
        if (status < 400) return ApiResult.Ok(status, json)
        val detail = json.optJSONObject("detail")
        val spoken = detail?.optString("spoken").orEmpty()
        return ApiResult.Rejected(status, spoken.ifBlank { "The server did not accept that." })
    }
}
