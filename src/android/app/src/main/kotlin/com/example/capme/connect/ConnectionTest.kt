package com.example.capme.connect

import com.squareup.moshi.JsonReader
import okhttp3.OkHttpClient
import okhttp3.Request
import okio.Buffer
import java.io.IOException
import java.net.URI
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException

/** Outcome of "Test connection" (Req 16.7). */
enum class ConnectionResult { CONNECTED, UNREACHABLE, TLS_FAILED, TOKEN_REJECTED, NOT_CAPME }

/** One HTTP reply. Only the status code and body text are needed. */
data class HttpReply(val code: Int, val body: String)

/** `GET <url>` with a bearer token. Throws [IOException] (or [SSLException]) on transport failure. */
fun interface StatusFetcher {
    fun get(url: String, token: String): HttpReply
}

/** Address validation (Req 16.5, 16.7): only `https://` URLs with a host; no credentials in the URL. */
object BackendAddress {
    /** Returns the normalized base URL (no trailing slash), or null if the address is not acceptable. */
    fun normalize(raw: String): String? {
        val text = raw.trim()
        if (!text.startsWith("https://", ignoreCase = true)) return null
        val uri = try { URI(text) } catch (_: Exception) { return null }
        if (!"https".equals(uri.scheme, ignoreCase = true)) return null
        if (uri.host.isNullOrBlank() || uri.userInfo != null) return null
        if (uri.rawQuery != null || uri.rawFragment != null) return null
        return text.trimEnd('/')
    }
}

/** Maps a `/api/status` reply or failure to a [ConnectionResult] (design A13). */
object ConnectionTest {
    fun run(address: String, token: String, fetcher: StatusFetcher): ConnectionResult {
        val base = BackendAddress.normalize(address) ?: return ConnectionResult.NOT_CAPME
        val reply = try {
            fetcher.get("$base/api/status", token)
        } catch (_: SSLException) {
            return ConnectionResult.TLS_FAILED
        } catch (_: IOException) {
            return ConnectionResult.UNREACHABLE
        }
        return mapReply(reply)
    }

    fun mapReply(reply: HttpReply): ConnectionResult = when {
        reply.code == 401 -> ConnectionResult.TOKEN_REJECTED
        reply.code != 200 -> ConnectionResult.NOT_CAPME
        hasKeys(reply.body) -> ConnectionResult.CONNECTED
        else -> ConnectionResult.NOT_CAPME
    }

    /** True if the body is a JSON object with top-level `protocol_version` and `csp_version`. */
    private fun hasKeys(body: String): Boolean = try {
        val reader = JsonReader.of(Buffer().writeUtf8(body))
        val found = mutableSetOf<String>()
        reader.beginObject()
        while (reader.hasNext()) {
            val name = reader.nextName()
            if (name == "protocol_version" || name == "csp_version") found.add(name)
            reader.skipValue()
        }
        reader.endObject()
        found.size == 2
    } catch (_: Exception) {
        false
    }
}

/** OkHttp fetcher. Uses the platform trust store (no custom TrustManager) and follows no redirects. */
class OkHttpStatusFetcher(
    private val client: OkHttpClient = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .callTimeout(10, TimeUnit.SECONDS)
        .build(),
) : StatusFetcher {
    override fun get(url: String, token: String): HttpReply {
        val request = Request.Builder().url(url).header("Authorization", "Bearer $token").get().build()
        client.newCall(request).execute().use { response ->
            val body = response.body?.source()?.let { it.request(MAX_BODY); it.buffer.snapshot().utf8() } ?: ""
            return HttpReply(response.code, body)
        }
    }

    private companion object { const val MAX_BODY = 64L * 1024 }
}
