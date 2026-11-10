package com.example.capme.viewport

import com.example.capme.allen.Interval
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

class ViewportUnitTest : FunSpec({
    val vp = Viewport(360.0, 780.0, 1.0)
    fun rect(x0: Double, x1: Double, y0: Double, y1: Double) = Rect(Interval(x0, x1), Interval(y0, y1))
    val sheet = Overlay(rect(0.0, 360.0, 390.0, 780.0), "BOTTOM")

    test("isOccluded is false when separated or touching on an axis, true on overlap") {
        isOccluded(rect(10.0, 100.0, 500.0, 560.0), sheet.rect) shouldBe true
        isOccluded(rect(10.0, 100.0, 300.0, 390.0), sheet.rect) shouldBe false // meets (m)
        isOccluded(rect(10.0, 100.0, 100.0, 200.0), sheet.rect) shouldBe false // before (<)
    }

    test("bottom overlay: content moves up by bottom edge minus overlay top plus margin") {
        val n = CheckedNode("a", rect(10.0, 100.0, 500.0, 560.0), "CRITICAL", 0.9)
        val r = resolveCamera(listOf(n), listOf(sheet), vp, 8.0)
        r.dy shouldBe -178.0
        r.unresolved shouldBe emptyList()
    }

    test("top overlay: content moves down by overlay bottom minus node top plus margin") {
        val top = Overlay(rect(0.0, 360.0, 0.0, 120.0), "TOP")
        val n = CheckedNode("a", rect(10.0, 100.0, 100.0, 160.0), "CRITICAL", 0.9)
        resolveCamera(listOf(n), listOf(top), vp, 8.0).dy shouldBe 28.0
    }

    test("no occlusion gives dy 0") {
        val n = CheckedNode("a", rect(10.0, 100.0, 10.0, 60.0), "CRITICAL", 0.9)
        resolveCamera(listOf(n), listOf(sheet), vp, 8.0) shouldBe CameraResult(0.0, emptyList())
    }

    test("candidate that clears every checked node is chosen") {
        val a = CheckedNode("a", rect(10.0, 100.0, 500.0, 560.0), "CRITICAL", 0.9)
        val b = CheckedNode("b", rect(10.0, 100.0, 600.0, 700.0), "CRITICAL", 0.8)
        resolveCamera(listOf(a, b), listOf(sheet), vp, 8.0) shouldBe CameraResult(-318.0, emptyList())
    }

    test("unresolved node is listed and logged") {
        val n = CheckedNode("tall", rect(10.0, 100.0, 0.0, 780.0), "CONFLICT", 1.0)
        var logged: List<String>? = null
        val r = resolveCameraLogged(listOf(n), listOf(sheet), vp, 8.0) { _, u -> logged = u }
        r.unresolved shouldBe listOf("tall")
        logged shouldBe listOf("tall")
    }

    test("checked nodes order: CONFLICT first, then weight descending, then id") {
        val ns = listOf(
            CheckedNode("b", rect(0.0, 1.0, 0.0, 1.0), "CRITICAL", 0.9),
            CheckedNode("a", rect(0.0, 1.0, 0.0, 1.0), "CRITICAL", 0.9),
            CheckedNode("z", rect(0.0, 1.0, 0.0, 1.0), "CONFLICT", 0.1),
            CheckedNode("c", rect(0.0, 1.0, 0.0, 1.0), "CRITICAL", 0.95),
        )
        orderCheckedNodes(ns).map { it.id } shouldBe listOf("z", "c", "a", "b")
    }

    test("placeTapTargets puts targets of at least 64 inside the thumb zone") {
        val bad = listOf(
            TapTarget("approve", rect(0.0, 10.0, 0.0, 10.0)),
            TapTarget("pin", rect(340.0, 400.0, 770.0, 900.0)),
        )
        for (t in placeTapTargets(bad, vp)) {
            (t.rect.x.end - t.rect.x.start >= 64.0) shouldBe true
            (t.rect.y.end - t.rect.y.start >= 64.0) shouldBe true
            isInThumbZone(t.rect, vp) shouldBe true
        }
    }

    test("a target already in the thumb zone is unchanged") {
        val ok = TapTarget("approve", rect(100.0, 200.0, 600.0, 700.0))
        placeTapTargets(listOf(ok), vp)[0] shouldBe ok
    }

    test("thumbZone is 0.05W..0.95W by 0.45H..0.95H") {
        val z = thumbZone(vp)
        z.x shouldBe Interval(0.05 * 360.0, 0.95 * 360.0)
        z.y shouldBe Interval(0.45 * 780.0, 0.95 * 780.0)
    }
})
