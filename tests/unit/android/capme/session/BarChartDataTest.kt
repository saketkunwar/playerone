package com.example.capme.session

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.collections.shouldBeEmpty
import io.kotest.matchers.shouldBe
import io.kotest.matchers.string.shouldContain

class BarChartDataTest : FunSpec({
    fun matrix(values: Map<String, Any?>, unit: String? = "ms", anomalous: String? = null): Map<String, Any?> = mapOf(
        "entities" to values.keys.map { mapOf("entity_id" to it, "label" to it.uppercase(), "is_anomalous" to (it == anomalous)) },
        "attributes" to listOf(mapOf("attribute_id" to "a", "label" to "Latency", "priority_rank" to 1.0, "unit" to unit)),
        "cells" to values.map { (k, v) -> mapOf("entity_id" to k, "attribute_id" to "a", "value" to v) },
    )

    test("a numeric attribute becomes one bar per entity, scaled to the largest") {
        val chart = BarChartData.fromMatrix(matrix(mapOf("x" to 50.0, "y" to 100.0))).single()
        chart.bars.map { it.label } shouldBe listOf("X", "Y")
        chart.fraction(chart.bars[0]) shouldBe 0.5f
        chart.fraction(chart.bars[1]) shouldBe 1f
        chart.unit shouldBe "ms"
    }

    test("text cells, a single value, negatives and all zeros are not charted") {
        BarChartData.fromMatrix(matrix(mapOf("x" to "fast", "y" to "slow"))).shouldBeEmpty()
        BarChartData.fromMatrix(matrix(mapOf("x" to 5.0))).shouldBeEmpty()
        BarChartData.fromMatrix(matrix(mapOf("x" to -1.0, "y" to 4.0))).shouldBeEmpty()
        BarChartData.fromMatrix(matrix(mapOf("x" to 0.0, "y" to 0.0))).shouldBeEmpty()
        BarChartData.fromMatrix(null).shouldBeEmpty()
    }

    test("an anomalous entity is flagged and named in the spoken description") {
        val chart = BarChartData.fromMatrix(matrix(mapOf("x" to 3.0, "y" to 9.0), anomalous = "y")).single()
        chart.bars[1].anomalous shouldBe true
        chart.description shouldContain "Latency (ms): X 3, Y 9"
    }

    test("values are formatted without trailing zeros") {
        BarChartData.format(4.0) shouldBe "4"
        BarChartData.format(4.5) shouldBe "4.5"
        BarChartData.format(0.125) shouldBe "0.13"
    }

    test("at most two charts and six bars") {
        val many = (1..9).associate { "e$it" to it.toDouble() }
        val m = matrix(many).toMutableMap()
        m["attributes"] = (1..4).map { mapOf("attribute_id" to "a", "label" to "L$it", "priority_rank" to it.toDouble()) }
        val charts = BarChartData.fromMatrix(m)
        charts.size shouldBe 2
        charts[0].bars.size shouldBe 6
    }
})
