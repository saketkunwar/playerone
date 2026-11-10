package com.example.capme.viewport

import com.example.capme.allen.Interval
import com.example.capme.allen.allenRelation
import kotlin.math.abs

/** Viewport_Verifier (Req 8). Pure rectangle algebra, y grows downward. Port of desktop/src/viewport/index.ts. */
data class Rect(val x: Interval, val y: Interval)
data class Overlay(val rect: Rect, val anchor: String)
data class Viewport(val widthPx: Double, val heightPx: Double, val density: Double)
data class CheckedNode(
    val id: String,
    val rect: Rect,
    val status: String? = null,
    @com.squareup.moshi.Json(name = "criticality_weight") val criticalityWeight: Double? = null,
    @com.squareup.moshi.Json(name = "epistemic_type") val epistemicType: String? = null,
)
data class TapTarget(val id: String, val rect: Rect)
data class CameraResult(val dy: Double, val unresolved: List<String>)

const val MIN_TAP_TARGET = 64.0
const val DEFAULT_MARGIN = 8.0
private const val SIZE_EPSILON = 1e-9
private val DISJOINT = setOf("<", ">", "m", "mi")

fun isOccluded(node: Rect, overlay: Rect): Boolean =
    !(allenRelation(node.x, overlay.x) in DISJOINT || allenRelation(node.y, overlay.y) in DISJOINT)

private fun cleared(n: CheckedNode, overlays: List<Overlay>, vp: Viewport, dy: Double): Boolean {
    val r = Rect(n.rect.x, Interval(n.rect.y.start + dy, n.rect.y.end + dy))
    if (r.x.start < 0 || r.y.start < 0 || r.x.end > vp.widthPx || r.y.end > vp.heightPx) return false
    return overlays.none { isOccluded(r, it.rect) }
}

private fun isConflictNode(n: CheckedNode) = n.status == "CONFLICT" || n.epistemicType == "CONFLICT_DETECTED"

fun orderCheckedNodes(checked: List<CheckedNode>): List<CheckedNode> = checked.sortedWith(
    compareByDescending<CheckedNode> { isConflictNode(it) }
        .thenByDescending { it.criticalityWeight ?: 0.0 }
        .thenBy { it.id },
)

fun resolveCamera(checkedInput: List<CheckedNode>, overlays: List<Overlay>, vp: Viewport, margin: Double): CameraResult =
    resolveCameraLogged(checkedInput, overlays, vp, margin, null)

/** Same as [resolveCamera], and reports VIEWPORT_UNRESOLVED (Req 8.6) to [log] with the unresolved node ids. */
fun resolveCameraLogged(
    checkedInput: List<CheckedNode>,
    overlays: List<Overlay>,
    vp: Viewport,
    margin: Double,
    log: ((dy: Double, unresolved: List<String>) -> Unit)?,
): CameraResult {
    val checked = orderCheckedNodes(checkedInput)
    val candidates = LinkedHashSet<Double>()
    candidates.add(0.0)
    for (n in checked) for (o in overlays) {
        if (!isOccluded(n.rect, o.rect)) continue
        val c = if (o.anchor == "BOTTOM") -(n.rect.y.end - o.rect.y.start + margin) else o.rect.y.end - n.rect.y.start + margin
        candidates.add(if (c == 0.0) 0.0 else c)
    }
    val list = candidates.toList()
    val full = list.filter { dy -> checked.all { cleared(it, overlays, vp, dy) } }
        .sortedWith(compareBy<Double> { abs(it) }.thenBy { it })
    full.firstOrNull()?.let { return CameraResult(it, emptyList()) }

    fun prefix(dy: Double): Int {
        var count = 0
        for (n in checked) { if (!cleared(n, overlays, vp, dy)) break; count += 1 }
        return count
    }
    val scored = list.map { it to prefix(it) }
        .sortedWith(compareByDescending<Pair<Double, Int>> { it.second }.thenBy { abs(it.first) }.thenByDescending { it.first })
    val best = scored[0].first
    val unresolved = checked.filter { !cleared(it, overlays, vp, best) }.map { it.id }
    if (unresolved.isNotEmpty()) log?.invoke(best, unresolved)
    return CameraResult(best, unresolved)
}

private fun place(iv: Interval, lo: Double, hi: Double): Interval {
    val w = maxOf(iv.end - iv.start, MIN_TAP_TARGET + SIZE_EPSILON)
    val inside = iv.start >= lo && iv.start + w <= hi && iv.end - iv.start >= MIN_TAP_TARGET
    if (inside) return iv
    val start = minOf(maxOf(iv.start, lo), hi - w - SIZE_EPSILON)
    return Interval(start, start + w)
}

fun placeTapTargets(targets: List<TapTarget>, vp: Viewport): Array<TapTarget> {
    val w = vp.widthPx
    val h = vp.heightPx
    return targets.map { TapTarget(it.id, Rect(place(it.rect.x, 0.05 * w, 0.95 * w), place(it.rect.y, 0.45 * h, 0.95 * h))) }.toTypedArray()
}

/** Z_thumb = [0.05W, 0.95W] x [0.45H, 0.95H] (Req 8.7). */
fun thumbZone(vp: Viewport): Rect =
    Rect(Interval(0.05 * vp.widthPx, 0.95 * vp.widthPx), Interval(0.45 * vp.heightPx, 0.95 * vp.heightPx))

fun isInThumbZone(rect: Rect, vp: Viewport): Boolean {
    val z = thumbZone(vp)
    return rect.x.start >= z.x.start && rect.x.end <= z.x.end && rect.y.start >= z.y.start && rect.y.end <= z.y.end
}
