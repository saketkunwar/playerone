package capme.vanilla.`25_4`

import com.example.capme.allen.Interval
import com.example.capme.viewport.CheckedNode
import com.example.capme.viewport.Overlay
import com.example.capme.viewport.Rect
import com.example.capme.viewport.TapTarget
import com.example.capme.viewport.Viewport
import com.example.capme.viewport.isInThumbZone
import com.example.capme.viewport.isOccluded
import com.example.capme.viewport.orderCheckedNodes
import com.example.capme.viewport.placeTapTargets
import com.example.capme.viewport.resolveCamera
import com.example.capme.viewport.resolveCameraLogged
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.collections.shouldBeEmpty
import io.kotest.matchers.collections.shouldContain
import io.kotest.matchers.doubles.shouldBeGreaterThanOrEqual
import io.kotest.matchers.shouldBe
import io.kotest.property.Arb
import io.kotest.property.arbitrary.double
import io.kotest.property.checkAll

private fun r(x0: Double, x1: Double, y0: Double, y1: Double) = Rect(Interval(x0, x1), Interval(y0, y1))
private val VP = Viewport(400.0, 800.0, 2.0)

class ViewportVanillaTest : FunSpec({

    // Req 8.2
    test("overlapping rectangles are occluded") {
        isOccluded(r(0.0, 10.0, 0.0, 10.0), r(5.0, 15.0, 5.0, 15.0)) shouldBe true
    }

    test("disjoint on x or y is not occluded") {
        isOccluded(r(0.0, 10.0, 0.0, 10.0), r(20.0, 30.0, 0.0, 10.0)) shouldBe false
        isOccluded(r(0.0, 10.0, 0.0, 10.0), r(0.0, 10.0, 20.0, 30.0)) shouldBe false
    }

    test("touching (meets) edges are not occluded") {
        isOccluded(r(0.0, 10.0, 0.0, 10.0), r(10.0, 20.0, 0.0, 10.0)) shouldBe false
        isOccluded(r(0.0, 10.0, 0.0, 10.0), r(0.0, 10.0, 10.0, 20.0)) shouldBe false
    }

    test("contained rectangle is occluded") {
        isOccluded(r(2.0, 4.0, 2.0, 4.0), r(0.0, 10.0, 0.0, 10.0)) shouldBe true
    }

    // Req 8.4
    test("no occlusion gives dy 0 and nothing unresolved") {
        val n = CheckedNode("a", r(10.0, 50.0, 100.0, 140.0), status = "CRITICAL")
        val o = Overlay(r(0.0, 400.0, 600.0, 800.0), "BOTTOM")
        val res = resolveCamera(listOf(n), listOf(o), VP, 8.0)
        res.dy shouldBe 0.0
        res.unresolved.shouldBeEmpty()
    }

    test("bottom-anchored overlay: content moves up by node bottom - overlay top + margin") {
        val n = CheckedNode("a", r(10.0, 50.0, 600.0, 640.0), status = "CRITICAL")
        val o = Overlay(r(0.0, 400.0, 620.0, 800.0), "BOTTOM")
        val res = resolveCamera(listOf(n), listOf(o), VP, 8.0)
        // 640 - 620 + 8 = 28 up; y grows downward so the shift is -28
        res.dy shouldBe -28.0
        res.unresolved.shouldBeEmpty()
    }

    // Req 8.5
    test("top-anchored overlay: content moves down by overlay bottom - node top + margin") {
        val n = CheckedNode("a", r(10.0, 50.0, 20.0, 60.0), status = "CONFLICT")
        val o = Overlay(r(0.0, 400.0, 0.0, 40.0), "TOP")
        val res = resolveCamera(listOf(n), listOf(o), VP, 8.0)
        // 40 - 20 + 8 = 28
        res.dy shouldBe 28.0
        res.unresolved.shouldBeEmpty()
    }

    // Req 8.6
    test("node that cannot be cleared inside the viewport is reported unresolved and logged") {
        val tall = CheckedNode("tall", r(0.0, 400.0, 0.0, 800.0), status = "CRITICAL")
        val o = Overlay(r(0.0, 400.0, 400.0, 800.0), "BOTTOM")
        var logged: List<String>? = null
        val res = resolveCameraLogged(listOf(tall), listOf(o), VP, 8.0) { _, un -> logged = un }
        res.unresolved shouldBe listOf("tall")
        logged shouldBe listOf("tall")
    }

    test("shifted camera must keep checked nodes inside the viewport") {
        val n = CheckedNode("a", r(10.0, 50.0, 10.0, 50.0), status = "CRITICAL")
        val o = Overlay(r(0.0, 400.0, 0.0, 30.0), "TOP")
        val res = resolveCamera(listOf(n), listOf(o), VP, 8.0)
        res.dy shouldBe 28.0
        res.unresolved.shouldBeEmpty()
    }

    test("checked nodes order: conflicts first, then descending weight, then ascending id") {
        val nodes = listOf(
            CheckedNode("d", r(0.0, 1.0, 0.0, 1.0), status = "CRITICAL", criticalityWeight = 0.5),
            CheckedNode("b", r(0.0, 1.0, 0.0, 1.0), status = "CRITICAL", criticalityWeight = 0.9),
            CheckedNode("a", r(0.0, 1.0, 0.0, 1.0), status = "CRITICAL", criticalityWeight = 0.9),
            CheckedNode("z", r(0.0, 1.0, 0.0, 1.0), status = "CONFLICT", criticalityWeight = 0.0),
            CheckedNode("y", r(0.0, 1.0, 0.0, 1.0), epistemicType = "CONFLICT_DETECTED", criticalityWeight = 0.0),
        )
        orderCheckedNodes(nodes).map { it.id } shouldBe listOf("y", "z", "a", "b", "d")
    }

    // Req 8.6 prefix
    test("when not all nodes can be cleared the higher priority node is cleared") {
        // Hand arithmetic (VP 400x800, margin 8):
        //   BOTTOM overlay B = x 0..400, y 600..800; TOP overlay T = x 0..400, y 0..100.
        //   c (CONFLICT, first in order) = x 0..100, y 580..620: overlaps B only (620 > 600; T ends at 100).
        //   o (lower priority)           = x 0..100, y 90..130: overlaps T only (90 < 100; B starts at 600).
        //   Req 8.4 from c and B: dy = -(620 - 600 + 8) = -28.
        //   Req 8.5 from o and T: dy = 100 - 90 + 8 = +18.  Candidates: {0, -28, +18}.
        //   dy = -28: c = 552..592, inside the viewport and above B (592 < 600), so cleared.
        //             o = 62..102, still overlaps T (62 < 100), so not cleared.
        //   dy = +18: c = 598..638 overlaps B (598 < 600), not cleared. o = 108..148, cleared.
        //   dy = 0: neither is cleared.
        //   No candidate clears both, so Req 8.6 applies. Prefix lengths (c first): -28 -> 1, +18 -> 0, 0 -> 0.
        //   The longest prefix is dy = -28 and the nodes still occluded are only "o".
        val conflict = CheckedNode("c", r(0.0, 100.0, 580.0, 620.0), status = "CONFLICT")
        val other = CheckedNode("o", r(0.0, 100.0, 90.0, 130.0), status = "CRITICAL", criticalityWeight = 0.1)
        val overlays = listOf(Overlay(r(0.0, 400.0, 600.0, 800.0), "BOTTOM"), Overlay(r(0.0, 400.0, 0.0, 100.0), "TOP"))
        var logged: List<String>? = null
        val res = resolveCameraLogged(listOf(other, conflict), overlays, VP, 8.0) { _, un -> logged = un }
        res.dy shouldBe -28.0
        res.unresolved shouldBe listOf("o")
        logged shouldBe listOf("o")
    }

    // Req 8.7, 8.8, 8.9
    test("tap target outside the thumb zone is moved inside and is at least 64 wide and high") {
        val targets = listOf(
            TapTarget("approve", r(0.0, 20.0, 0.0, 20.0)),
            TapTarget("pin", r(390.0, 400.0, 790.0, 800.0)),
        )
        val placed = placeTapTargets(targets, VP)
        placed.map { it.id } shouldBe listOf("approve", "pin")
        for (t in placed) {
            isInThumbZone(t.rect, VP) shouldBe true
            (t.rect.x.end - t.rect.x.start) shouldBeGreaterThanOrEqual 64.0
            (t.rect.y.end - t.rect.y.start) shouldBeGreaterThanOrEqual 64.0
        }
    }

    test("tap target already inside the thumb zone and large enough is unchanged") {
        val t = TapTarget("approve", r(100.0, 200.0, 500.0, 600.0))
        placeTapTargets(listOf(t), VP)[0] shouldBe t
    }

    test("tap target smaller than 64 is enlarged") {
        val placed = placeTapTargets(listOf(TapTarget("pin", r(100.0, 110.0, 500.0, 510.0))), VP)[0]
        (placed.rect.x.end - placed.rect.x.start) shouldBeGreaterThanOrEqual 64.0
        (placed.rect.y.end - placed.rect.y.start) shouldBeGreaterThanOrEqual 64.0
        isInThumbZone(placed.rect, VP) shouldBe true
    }

    test("isInThumbZone uses [0.05W,0.95W] x [0.45H,0.95H]") {
        isInThumbZone(r(20.0, 380.0, 360.0, 760.0), VP) shouldBe true
        isInThumbZone(r(19.0, 380.0, 360.0, 760.0), VP) shouldBe false
        isInThumbZone(r(20.0, 381.0, 360.0, 760.0), VP) shouldBe false
        isInThumbZone(r(20.0, 380.0, 359.0, 760.0), VP) shouldBe false
        isInThumbZone(r(20.0, 380.0, 360.0, 761.0), VP) shouldBe false
    }

    test("placed targets are in the thumb zone for arbitrary start positions (property)") {
        checkAll(Arb.double(-100.0, 500.0), Arb.double(-100.0, 900.0), Arb.double(1.0, 150.0), Arb.double(1.0, 150.0)) { x, y, w, h ->
            val placed = placeTapTargets(listOf(TapTarget("a", r(x, x + w, y, y + h))), VP)[0]
            isInThumbZone(placed.rect, VP) shouldBe true
            (placed.rect.x.end - placed.rect.x.start) shouldBeGreaterThanOrEqual 64.0
            (placed.rect.y.end - placed.rect.y.start) shouldBeGreaterThanOrEqual 64.0
        }
    }
})
