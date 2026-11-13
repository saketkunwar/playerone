package com.example.capme.connect

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import java.io.IOException
import java.net.ConnectException
import javax.net.ssl.SSLHandshakeException

class ConnectionTestTest : FunSpec({
    val ok = """{"protocol_version":"1","csp_version":"2","classifier_ready":true}"""

    fun boom(e: Throwable): (String, String) -> HttpReply = { _, _ -> throw e }
    fun reply(c: Int, b: String): (String, String) -> HttpReply = { _, _ -> HttpReply(c, b) }
    fun go(f: (String, String) -> HttpReply, address: String = "https://box.tail.ts.net") =
        ConnectionTest.run(address, "t", StatusFetcher { u, t -> f(u, t) })

    test("200 with both version keys is CONNECTED") {
        go(reply(200, ok)) shouldBe ConnectionResult.CONNECTED
    }
    test("request goes to /api/status with the token") {
        var seen = ""
        var tok = ""
        go({ u: String, t: String -> seen = u; tok = t; HttpReply(200, ok) }, "https://h:8443/") shouldBe ConnectionResult.CONNECTED
        seen shouldBe "https://h:8443/api/status"
        tok shouldBe "t"
    }
    test("IOException is UNREACHABLE") {
        go(boom(ConnectException("x"))) shouldBe ConnectionResult.UNREACHABLE
        go(boom(IOException("x"))) shouldBe ConnectionResult.UNREACHABLE
    }
    test("SSLException is TLS_FAILED") {
        go(boom(SSLHandshakeException("x"))) shouldBe ConnectionResult.TLS_FAILED
    }
    test("401 is TOKEN_REJECTED") {
        go(reply(401, "")) shouldBe ConnectionResult.TOKEN_REJECTED
    }
    test("other statuses are NOT_CAPME") {
        for (c in listOf(204, 301, 403, 404, 500)) go(reply(c, ok)) shouldBe ConnectionResult.NOT_CAPME
    }
    test("200 missing a key, non-object or non-JSON is NOT_CAPME") {
        for (b in listOf("""{"protocol_version":"1"}""", """{"csp_version":"2"}""", "{}", "[]", "<html>", "", """{"a":{"protocol_version":1,"csp_version":2}}""")) {
            go(reply(200, b)) shouldBe ConnectionResult.NOT_CAPME
        }
    }
    test("non-https address never reaches the network") {
        var called = false
        for (a in listOf("http://h", "ftp://h", "h", "", "https://", "https://u:p@h")) {
            go({ _: String, _: String -> called = true; HttpReply(200, ok) }, a) shouldBe ConnectionResult.NOT_CAPME
        }
        called shouldBe false
    }
    test("address normalization") {
        BackendAddress.normalize("  https://H.ts.net:8443/ ") shouldBe "https://H.ts.net:8443"
        BackendAddress.normalize("HTTPS://h") shouldBe "HTTPS://h"
        BackendAddress.normalize("https://h?x=1") shouldBe null
        BackendAddress.normalize("http://h") shouldBe null
    }
})
