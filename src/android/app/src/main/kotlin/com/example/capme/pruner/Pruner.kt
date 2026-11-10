package com.example.capme.pruner

import com.example.capme.allen.ALL_ALLEN_RELATIONS
import com.example.capme.allen.Interval
import com.example.capme.allen.allenRelation
import com.example.capme.allen.composeRelations
import com.squareup.moshi.Json
import java.time.Instant

/** Graph_Pruner (Req 7). Port of desktop/src/pruner/index.ts. */
data class TopologyNode(
    val id: String,
    val status: String,
    @Json(name = "criticality_weight") val criticalityWeight: Double,
    @Json(name = "epistemic_type") val epistemicType: String,
    @Json(name = "provenance_span_ids") val provenanceSpanIds: List<String>? = null,
    val label: String? = null,
    @Json(name = "concept_key") val conceptKey: String? = null,
    @Json(name = "valid_from") val validFrom: String? = null,
    @Json(name = "valid_to") val validTo: String? = null,
)

data class TopologyEdge(
    val source: String,
    val target: String,
    val weight: Double,
    val kind: String? = null,
    val label: String? = null,
)

data class VisualTopology(
    @Json(name = "topology_kind") val topologyKind: String? = null,
    val nodes: List<TopologyNode>,
    val edges: List<TopologyEdge>,
)

/** Original kept-kept edge (kind null) or a bridge (kind "BRIDGE"). */
data class PrunedEdge(
    val source: String,
    val target: String,
    val weight: Double,
    val kind: String? = null,
    val label: String? = null,
    val k: Int? = null,
    val viaIds: List<String>? = null,
    val allenRelations: List<String>? = null,
)

data class PrunedGraph(val layout: String, val nodes: List<TopologyNode>, val edges: List<PrunedEdge>)

fun isConflict(n: TopologyNode): Boolean = n.status == "CONFLICT" || n.epistemicType == "CONFLICT_DETECTED"

val nodeOrder: Comparator<TopologyNode> = Comparator { a, b ->
    val ac = if (isConflict(a)) 0 else 1
    val bc = if (isConflict(b)) 0 else 1
    when {
        ac != bc -> ac - bc
        a.criticalityWeight != b.criticalityWeight -> b.criticalityWeight.compareTo(a.criticalityWeight)
        else -> a.id.compareTo(b.id)
    }
}

private val byWeightThenId: Comparator<TopologyNode> =
    compareByDescending<TopologyNode> { it.criticalityWeight }.thenBy { it.id }

private fun selectKept(nodes: List<TopologyNode>, k: Int): List<TopologyNode> {
    val retained = nodes.filter {
        it.status == "CRITICAL" || it.status == "CONFLICT" || it.status == "WARNING" ||
            it.epistemicType == "CONFLICT_DETECTED" || it.criticalityWeight >= 0.75
    }
    if (retained.isEmpty()) {
        val first = nodes.sortedWith(byWeightThenId).firstOrNull()
        return if (first == null) emptyList() else listOf(first)
    }
    val conflicts = retained.filter(::isConflict)
    if (conflicts.size >= k) return conflicts
    if (retained.size <= k) return retained
    val others = retained.filter { !isConflict(it) }.sortedWith(byWeightThenId)
    return conflicts + others.take(k - conflicts.size)
}

private class Out(val to: Int, val w: Double)

private fun intervalOf(n: TopologyNode?): Interval? {
    if (n == null || (n.validFrom == null && n.validTo == null)) return null
    return try {
        val start = if (n.validFrom == null) Double.NEGATIVE_INFINITY else Instant.parse(n.validFrom).toEpochMilli().toDouble()
        val end = if (n.validTo == null) Double.POSITIVE_INFINITY else Instant.parse(n.validTo).toEpochMilli().toDouble()
        Interval(start, end)
    } catch (e: Exception) {
        null
    }
}

fun prune(topology: VisualTopology, device: String): PrunedGraph {
    val mobile = device == "MOBILE_PORTRAIT_TOUCH"
    val layout = if (mobile) "TD" else "LR"
    val keep = selectKept(topology.nodes, if (mobile) 3 else 4).sortedWith(nodeOrder)
    val keepIds = keep.map { it.id }.toSet()

    val all = topology.nodes
    val index = HashMap<String, Int>()
    all.forEachIndexed { i, n -> index[n.id] = i }
    val isKept = BooleanArray(all.size) { all[it].id in keepIds }
    val out = List(all.size) { ArrayList<Out>() }
    val inc = List(all.size) { ArrayList<Out>() }
    for (e in topology.edges) {
        val s = index[e.source] ?: continue
        val t = index[e.target] ?: continue
        out[s].add(Out(t, e.weight))
        inc[t].add(Out(s, e.weight))
    }

    val edges = ArrayList<PrunedEdge>()
    for (e in topology.edges) {
        if (e.source in keepIds && e.target in keepIds) {
            edges.add(PrunedEdge(e.source, e.target, e.weight, e.kind, e.label))
        }
    }
    val temporal = topology.topologyKind == "TEMPORAL_TIMELINE"
    val sortedKept = keepIds.sorted()
    val n = all.size

    for (uId in sortedKept) {
        val u = index[uId]!!
        val width = DoubleArray(n) { Double.NEGATIVE_INFINITY }
        val done = BooleanArray(n)
        for (o in out[u]) if (!isKept[o.to] && o.w > width[o.to]) width[o.to] = o.w
        while (true) {
            var best = -1
            var bw = Double.NEGATIVE_INFINITY
            for (i in 0 until n) {
                if (!done[i] && !isKept[i] && width[i] > bw) { bw = width[i]; best = i }
            }
            if (best < 0) break
            done[best] = true
            for (o in out[best]) {
                if (isKept[o.to]) continue
                val nw = minOf(bw, o.w)
                if (nw > width[o.to]) width[o.to] = nw
            }
        }
        for (vId in sortedKept) {
            if (vId == uId) continue
            val v = index[vId]!!
            var bStar = Double.NEGATIVE_INFINITY
            for (i in inc[v]) {
                if (isKept[i.to] || width[i.to] == Double.NEGATIVE_INFINITY) continue
                bStar = maxOf(bStar, minOf(width[i.to], i.w))
            }
            if (bStar == Double.NEGATIVE_INFINITY) continue
            val dist = IntArray(n) { -1 }
            var frontier = ArrayList<Int>()
            for (i in inc[v]) {
                if (!isKept[i.to] && i.w >= bStar && dist[i.to] == -1) { dist[i.to] = 1; frontier.add(i.to) }
            }
            while (frontier.isNotEmpty()) {
                val next = ArrayList<Int>()
                for (x in frontier) for (i in inc[x]) {
                    if (!isKept[i.to] && i.w >= bStar && dist[i.to] == -1) { dist[i.to] = dist[x] + 1; next.add(i.to) }
                }
                frontier = next
            }
            fun pick(from: Int, want: Int?): Int {
                var chosen = -1
                for (o in out[from]) {
                    if (isKept[o.to] || o.w < bStar) continue
                    val d = dist[o.to]
                    if (d < 1 || (want != null && d != want)) continue
                    if (chosen < 0 || d < dist[chosen] || (d == dist[chosen] && all[o.to].id < all[chosen].id)) chosen = o.to
                }
                return chosen
            }
            var cur = pick(u, null)
            if (cur < 0) continue
            val path = arrayListOf(cur)
            while (dist[cur] > 1) { cur = pick(cur, dist[cur] - 1); path.add(cur) }
            val viaIds = path.map { all[it].id }
            edges.add(
                PrunedEdge(
                    source = uId, target = vId, weight = bStar, kind = "BRIDGE",
                    label = "via +${viaIds.size} steps", k = viaIds.size, viaIds = viaIds,
                    allenRelations = if (temporal) bridgeAllen(listOf(uId) + viaIds + listOf(vId), all, index) else null,
                ),
            )
        }
    }
    return PrunedGraph(layout, keep, edges)
}

private fun bridgeAllen(chain: List<String>, all: List<TopologyNode>, index: Map<String, Int>): List<String> {
    var acc: List<String>? = null
    for (i in 0 until chain.size - 1) {
        val a = intervalOf(index[chain[i]]?.let { all[it] })
        val b = intervalOf(index[chain[i + 1]]?.let { all[it] })
        if (a == null || b == null) return ALL_ALLEN_RELATIONS
        val rel = allenRelation(a, b)
        acc = if (acc == null) listOf(rel) else composeRelations(acc, listOf(rel))
    }
    return acc ?: ALL_ALLEN_RELATIONS
}
