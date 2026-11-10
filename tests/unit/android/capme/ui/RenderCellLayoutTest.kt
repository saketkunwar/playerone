package com.example.capme.ui

import com.example.capme.viewport.Viewport
import com.example.capme.viewport.isInThumbZone
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

class RenderCellLayoutTest : FunSpec({
    val vp = Viewport(360.0, 780.0, 1.0)

    test("dock targets are 64 dp or larger and inside the Thumb_Zone") {
        for (approve in listOf(true, false)) {
            val ts = dockTargets(vp, approve)
            ts.size shouldBe (if (approve) 2 else 1)
            for (t in ts) {
                (t.rect.x.end - t.rect.x.start >= 64.0) shouldBe true
                (t.rect.y.end - t.rect.y.start >= 64.0) shouldBe true
                isInThumbZone(t.rect, vp) shouldBe true
            }
        }
    }

    test("dock targets lie in the 0.75H to 0.95H band") {
        for (t in dockTargets(vp)) {
            (t.rect.y.start >= 0.75 * vp.heightPx - 1e-6) shouldBe true
            (t.rect.y.end <= 0.95 * vp.heightPx + 1e-6) shouldBe true
        }
    }

    test("bottom sheet covers the lower 50 percent") {
        val o = bottomSheetOverlay(vp)
        o.rect.y.start shouldBe 390.0
        o.rect.y.end shouldBe 780.0
        o.anchor shouldBe "BOTTOM"
        bottomSheetHeightDp(vp) shouldBe 390.0
    }

    test("pulse starts on playback start and stops on end, barge-in and stop phrase") {
        val p = PulseState("n1")
        p.pulsingNodeId shouldBe null
        p.onPlaybackStart(); p.pulsingNodeId shouldBe "n1"
        p.onPlaybackEnd(); p.pulsingNodeId shouldBe null
        p.onPlaybackStart(); p.onBargeIn(); p.pulsingNodeId shouldBe null
        p.onPlaybackStart(); p.onStopPhrase(); p.active shouldBe false
        val none = PulseState(null)
        none.onPlaybackStart(); none.active shouldBe false
    }

    test("swipe commits at 70 percent of the track") {
        swipeCommitted(70f, 100f) shouldBe true
        swipeCommitted(69f, 100f) shouldBe false
        swipeCommitted(10f, 0f) shouldBe false
    }
})
