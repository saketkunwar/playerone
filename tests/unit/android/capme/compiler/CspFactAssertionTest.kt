package com.example.capme.compiler

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

class CspFactAssertionTest : FunSpec({
    val adapter = Moshi.Builder().add(KotlinJsonAdapterFactory()).build().adapter(AuditClaim::class.java)

    test("AuditClaim parses an optional fact_assertion (CSP 1.1.0)") {
        val claim = adapter.fromJson(
            """{"cited_span_ids":["s1"],"fact_assertion":{"kind":"CHECK_PASSED","subject":"unit"}}""",
        )!!
        claim.factAssertion shouldBe FactAssertion("CHECK_PASSED", "unit")
    }

    test("AuditClaim without fact_assertion (CSP 1.0.0) parses with null") {
        adapter.fromJson("""{"cited_span_ids":["s1"]}""")!!.factAssertion shouldBe null
    }
})
