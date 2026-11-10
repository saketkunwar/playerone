package com.example.capme.ui

import com.example.capme.allen.Interval
import com.example.capme.viewport.Overlay
import com.example.capme.viewport.Rect
import com.example.capme.viewport.TapTarget
import com.example.capme.viewport.Viewport
import com.example.capme.viewport.placeTapTargets

/** Pure layout and state rules for the mobile Render_Cells (Req 6.6, 6.8, 8.3, 8.7-8.9, 10.5). No Compose types. */

const val SHEET_FRACTION = 0.5
const val DOCK_START = 0.75
const val DOCK_END = 0.95
const val DOCK_CONTROL_DP = 64.0
const val DOCK_GAP_DP = 16.0
const val APPROVE_ID = "approve"
const val PIN_ID = "pin"

/** The 50% bottom sheet as the Viewport_Verifier overlay on DEEP_AUDIT_MOBILE (Req 8.3). Viewport is in dp. */
fun bottomSheetOverlay(vp: Viewport): Overlay =
    Overlay(Rect(Interval(0.0, vp.widthPx), Interval(vp.heightPx * (1 - SHEET_FRACTION), vp.heightPx)), "BOTTOM")

fun bottomSheetHeightDp(vp: Viewport): Double = vp.heightPx * SHEET_FRACTION

/**
 * Initial approve and Pin rects sit side by side in the 0.75H to 0.95H dock band, then pass through
 * placeTapTargets so both end up at least 64 dp square inside the Thumb_Zone (Req 8.7-8.9).
 * [includeApprove] is false when TAP approval is not allowed (only Pin is shown).
 */
fun dockTargets(vp: Viewport, includeApprove: Boolean = true): List<TapTarget> {
    val top = vp.heightPx * DOCK_START + (vp.heightPx * (DOCK_END - DOCK_START) - DOCK_CONTROL_DP) / 2
    val y = Interval(top, top + DOCK_CONTROL_DP)
    val count = if (includeApprove) 2 else 1
    val usable = vp.widthPx * 0.9
    val width = maxOf(DOCK_CONTROL_DP, (usable - DOCK_GAP_DP * (count - 1)) / count)
    var x = vp.widthPx * 0.05
    val initial = ArrayList<TapTarget>()
    val ids = if (includeApprove) listOf(APPROVE_ID, PIN_ID) else listOf(PIN_ID)
    for (id in ids) {
        initial.add(TapTarget(id, Rect(Interval(x, x + width), y)))
        x += width + DOCK_GAP_DP
    }
    return placeTapTargets(initial, vp).toList()
}

/**
 * Primary-node pulse (Req 10.5): on while `bluf_headline` playback runs, off at end, barge-in or stop phrase.
 * The caller drives it from playback events, which are delivered immediately, so the 100 ms bound holds by construction.
 */
class PulseState(private val nodeId: String?) {
    var active: Boolean = false
        private set

    val pulsingNodeId: String? get() = if (active) nodeId else null

    fun onPlaybackStart() { if (nodeId != null) active = true }
    fun onPlaybackEnd() { active = false }
    fun onBargeIn() { active = false }
    fun onStopPhrase() { active = false }
}

/** Swipe commit rule for "Swipe to Approve" and the diff-card swipe-to-confirm: dragged at least [threshold] of the track. */
fun swipeCommitted(dragPx: Float, trackPx: Float, threshold: Float = 0.7f): Boolean =
    trackPx > 0f && dragPx / trackPx >= threshold
