package com.example.capme.connect

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import io.kotest.matchers.string.shouldContain
import io.kotest.matchers.string.shouldNotContain

class ConnectLogicTest : FunSpec({
    val default = "https://box.tail.ts.net:8443"

    context("message mapping") {
        test("every result has a non-empty message and only CONNECTED reads as success") {
            for (r in ConnectionResult.entries) ConnectMessages.describe(r).isNotBlank() shouldBe true
            ConnectMessages.describe(ConnectionResult.CONNECTED) shouldBe "Connected"
        }
        test("errors are plain language with a next step and no internal labels") {
            ConnectMessages.describe(ConnectionResult.UNREACHABLE) shouldBe
                "Cannot reach the backend. Is the phone on the same network or Tailscale?"
            ConnectMessages.describe(ConnectionResult.TOKEN_REJECTED) shouldBe "The token was not accepted. Paste it again."
            ConnectMessages.describe(ConnectionResult.TLS_FAILED) shouldBe
                "The certificate was not accepted. Use the hostname, not the IP address."
            ConnectMessages.describe(ConnectionResult.NOT_CAPME) shouldContain "not a CAPME backend"
            for (r in ConnectionResult.entries) {
                ConnectMessages.describe(r) shouldNotContain "HTTP 401"
                ConnectMessages.describe(r) shouldNotContain "TLS failed:"
                ConnectMessages.describe(r) shouldNotContain "_"
            }
        }
        test("the field to fix follows the result") {
            ConnectMessages.fieldToFix(ConnectionResult.CONNECTED) shouldBe null
            ConnectMessages.fieldToFix(ConnectionResult.TOKEN_REJECTED) shouldBe ConnectField.TOKEN
            ConnectMessages.fieldToFix(ConnectionResult.UNREACHABLE) shouldBe ConnectField.ADDRESS
            ConnectMessages.fieldToFix(ConnectionResult.TLS_FAILED) shouldBe ConnectField.ADDRESS
            ConnectMessages.fieldToFix(ConnectionResult.NOT_CAPME) shouldBe ConnectField.ADDRESS
        }
    }

    context("Connect enable rule") {
        test("needs a non-blank token and no test in progress") {
            ConnectRules.canConnect("abc", busy = false) shouldBe true
            ConnectRules.canConnect("abc", busy = true) shouldBe false
            ConnectRules.canConnect("", busy = false) shouldBe false
            ConnectRules.canConnect("   ", busy = false) shouldBe false
        }
    }

    context("token cleaning") {
        test("trims whitespace and newlines, keeps the inside") {
            TokenInput.clean("  abc-DEF_123\n") shouldBe "abc-DEF_123"
            TokenInput.clean(null) shouldBe ""
            TokenInput.clean(" \t\n") shouldBe ""
        }
    }

    context("address default") {
        test("a stored address wins over the build default") {
            DefaultAddress.initial("https://stored.example", default) shouldBe "https://stored.example"
        }
        test("without a stored address the build default is used") {
            DefaultAddress.initial(null, default) shouldBe default
            DefaultAddress.initial("  ", " $default ") shouldBe default
        }
        test("with neither, only the scheme is pre-filled (release build)") {
            DefaultAddress.initial(null, "") shouldBe "https://"
        }
        test("only a complete https address counts as known") {
            DefaultAddress.isKnown(default) shouldBe true
            DefaultAddress.isKnown("https://") shouldBe false
            DefaultAddress.isKnown("http://box") shouldBe false
        }
    }

    context("layout") {
        test("nothing known: address and token are both in view, no Advanced section") {
            ConnectLayout.of(addressKnown = false, tokenKnown = false) shouldBe
                ConnectLayout(addressInline = true, tokenInline = true, hasAdvanced = false)
        }
        test("default address known, no token: token in view, address under Advanced") {
            ConnectLayout.of(addressKnown = true, tokenKnown = false) shouldBe
                ConnectLayout(addressInline = false, tokenInline = true, hasAdvanced = true)
        }
        test("both known: both under Advanced") {
            ConnectLayout.of(addressKnown = true, tokenKnown = true) shouldBe
                ConnectLayout(addressInline = false, tokenInline = false, hasAdvanced = true)
        }
        test("token known, address unknown: address in view, token under Advanced") {
            ConnectLayout.of(addressKnown = false, tokenKnown = true) shouldBe
                ConnectLayout(addressInline = true, tokenInline = false, hasAdvanced = true)
        }
    }

    context("launch extras") {
        test("a debug build reads both extras") {
            val e = LaunchExtrasParser.parse("https://x.example:8443", " tok123\n", debuggable = true, defaultAddress = default)
            e shouldBe LaunchExtras("https://x.example:8443", "tok123")
        }
        test("a missing address falls back to the build default") {
            LaunchExtrasParser.parse(null, "tok", debuggable = true, defaultAddress = default) shouldBe LaunchExtras(default, "tok")
        }
        test("a release build ignores the extras") {
            LaunchExtrasParser.parse("https://x.example", "tok", debuggable = false, defaultAddress = default) shouldBe null
            LaunchExtrasParser.parse(null, "tok", debuggable = false, defaultAddress = "") shouldBe null
        }
        test("no token means no extras, even in a debug build") {
            LaunchExtrasParser.parse("https://x.example", null, debuggable = true, defaultAddress = default) shouldBe null
            LaunchExtrasParser.parse("https://x.example", "  ", debuggable = true, defaultAddress = default) shouldBe null
        }
        test("the token is not part of the printed form") {
            LaunchExtras("https://x.example", "secret-value").toString() shouldNotContain "secret-value"
        }
        test("extra names are the documented ones") {
            LaunchExtrasParser.KEY_ADDRESS shouldBe "capme_address"
            LaunchExtrasParser.KEY_TOKEN shouldBe "capme_token"
        }
    }
})
