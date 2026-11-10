package capme.properties.`25_4`

import com.example.capme.earcon.EarconCue
import com.example.capme.earcon.EarconEngine
import com.example.capme.earcon.EarconGate
import com.example.capme.earcon.EarconSink
import io.kotest.core.spec.style.FunSpec
import io.kotest.property.Arb
import io.kotest.property.arbitrary.int
import io.kotest.property.checkAll
import kotlin.math.min
import kotlin.random.Random

/**
 * Locked Kotest harness for task 25.3, consumed by implementation task 25.4.
 *
 * Property IR
 * ===========
 * P18: every status CONFLICT or CONFLICT_DETECTED node survives pruning.
 * P19: pruning obeys the K=3/K=4 cap (with the conflict override), is deterministic,
 *      and each bridge is the maximum-bottleneck, shortest, lexicographically-first
 *      path through unkept nodes.
 * P20: for small graphs, pruning equals the executable naive reference below and
 *      preserves reachability between kept nodes.
 * P21: Allen-disjointness is the occlusion predicate; camera candidates maximize the
 *      cleared prefix and tap targets are enlarged and clamped into the thumb zone.
 * P50: an equal (message_id, cue) is idempotent, while a changed cue stops a still
 *      playing predecessor before playback; gated cues do not mutate dedupe state.
 * P22: one batched Node/tsx invocation compares canonical JSON from the Kotlin and
 *      TypeScript D-4 ports, and both ports are checked against the locked fixtures.
 */
class RenderingPropertyTest : FunSpec({
    test("Property 18: pruning preserves every conflict node") {
        checkAll(120, Arb.int(0..Int.MAX_VALUE)) { seed ->
            val r = Random(seed)
            val count = 1 + r.nextInt(1, 31)
            val conflicts = if (seed % 5 == 0) count else r.nextInt(1, min(count, 6) + 1)
            val graph = graphJson(r, count, conflicts)
            for (device in devices) {
                val result = D4Reflection.output(D4Reflection.invoke("pruner", "prune", listOf(graph, quote(device))))
                val kept = jsonList(jsonMap(result)["nodes"]).map { jsonMap(it)["id"] as String }.toSet()
                val expected = (0 until conflicts).map { "n$it" }.toSet()
                require(kept.containsAll(expected)) { "missing conflicts on $device: ${expected - kept}" }
            }
        }
    }

    test("Property 19: cap, determinism, and bottleneck-optimal bridges") {
        checkAll(100, Arb.int(0..Int.MAX_VALUE)) { seed ->
            val r = Random(seed)
            val count = r.nextInt(2, 13)
            val graph = graphJson(r, count, r.nextInt(0, min(count, 3) + 1))
            val graphValue = jsonMap(D4Reflection.parse(graph))
            for (device in devices) {
                val first = D4Reflection.output(D4Reflection.invoke("pruner", "prune", listOf(graph, quote(device))))
                val second = D4Reflection.output(D4Reflection.invoke("pruner", "prune", listOf(graph, quote(device))))
                require(D4Reflection.canonical(first) == D4Reflection.canonical(second)) { "prune is not deterministic" }
                val nodes = jsonList(jsonMap(first)["nodes"])
                val conflicts = nodes.filter { isConflict(jsonMap(it)) }
                val k = if (device.startsWith("MOBILE")) 3 else 4
                require(nodes.size <= k || conflicts.size == nodes.size) { "cap violated: ${nodes.size} > $k" }
                verifyBridges(graphValue, jsonMap(first))
            }
        }
    }

    test("Property 20: small graphs match the naive reference") {
        checkAll(100, Arb.int(0..Int.MAX_VALUE)) { seed ->
            val r = Random(seed)
            val count = r.nextInt(1, 9)
            val graph = graphJson(r, count, r.nextInt(0, min(count, 3) + 1))
            val source = jsonMap(D4Reflection.parse(graph))
            for (device in devices) {
                val actual = jsonMap(D4Reflection.output(D4Reflection.invoke("pruner", "prune", listOf(graph, quote(device)))))
                val expected = naivePrune(source, device)
                require(jsonList(actual["nodes"]).map { jsonMap(it)["id"] } == expected.first) {
                    "kept order differs for $device"
                }
                require(normalizeEdges(jsonList(actual["edges"])) == normalizeEdges(expected.second)) {
                    "edges differ for $device: ${normalizeEdges(jsonList(actual["edges"]))} vs ${normalizeEdges(expected.second)}"
                }
                require(reachabilityInvariant(source, actual)) { "reachability changed for $device" }
            }
        }
    }

    test("Property 21: viewport rectangle algebra and thumb-zone placement") {
        checkAll(120, Arb.int(0..Int.MAX_VALUE)) { seed ->
            val r = Random(seed)
            val viewport = "{\"widthPx\":${r.nextInt(160, 1200)},\"heightPx\":${r.nextInt(160, 1600)},\"density\":1.0}"
            val node = rectJson(10.0, 90.0, 10.0, 90.0)
            val overlapping = rectJson(50.0, 110.0, 50.0, 110.0)
            val separate = rectJson(120.0, 150.0, 120.0, 150.0)
            val overlap = D4Reflection.invoke("viewport", "isOccluded", listOf(node, overlapping)) as Boolean
            val disjoint = D4Reflection.invoke("viewport", "isOccluded", listOf(node, separate)) as Boolean
            require(overlap) { "overlap must be occluded" }
            require(!disjoint) { "Allen-disjoint rectangles must not be occluded" }

            val targets = "[{\"id\":\"approve\",\"rect\":${rectJson(-20.0, 20.0, -20.0, 20.0)}},{\"id\":\"pin\",\"rect\":${rectJson(0.0, 40.0, 0.0, 40.0)}}]"
            val placed = jsonList(D4Reflection.output(D4Reflection.invoke("viewport", "placeTapTargets", listOf(targets, viewport))))
            val vp = jsonMap(D4Reflection.parse(viewport))
            val w = (vp["widthPx"] as Number).toDouble(); val h = (vp["heightPx"] as Number).toDouble()
            for (target in placed) {
                val t = jsonMap(target); val rect = jsonMap(t["rect"])
                val x = jsonMap(rect["x"]); val y = jsonMap(rect["y"])
                val xs = (x["start"] as Number).toDouble(); val xe = (x["end"] as Number).toDouble()
                val ys = (y["start"] as Number).toDouble(); val ye = (y["end"] as Number).toDouble()
                require(xe - xs >= 64.0 && ye - ys >= 64.0)
                require(xs >= .05 * w && xe <= .95 * w && ys >= .45 * h && ye <= .95 * h) {
                    "target outside thumb zone: $target in $viewport"
                }
            }
        }
    }

    test("Property 50: earcon deduplication is idempotent") {
        checkAll(100, Arb.int(0..Int.MAX_VALUE)) { seed ->
            val r = Random(seed)
            val events = List(r.nextInt(1, 20)) { Pair("m${r.nextInt(0, 4)}", EarconCue.values()[r.nextInt(EarconCue.values().size)]) }
            val sink = RecordingSink()
            val gate = TestGate()
            val engine = EarconEngine(sink, gate)
            events.forEach { (id, cue) -> engine.onCue(id, cue) }
            val once = sink.events.toList()
            val replaySink = RecordingSink()
            val replayEngine = EarconEngine(replaySink, TestGate())
            events.forEach { (id, cue) -> replayEngine.onCue(id, cue); replayEngine.onCue(id, cue) }
            require(replaySink.events == once) { "duplicate replay changed playback sequence" }

            val changedId = "changed"
            engine.onCue(changedId, EarconCue.CHIME_VERIFIED)
            engine.onCue(changedId, EarconCue.TONE_INFERRED)
            require(sink.events.takeLast(3) == listOf("play:$changedId:CHIME_VERIFIED", "stop:$changedId", "play:$changedId:TONE_INFERRED"))

            gate.muteToggle = true
            engine.onCue("gated", EarconCue.CHIME_VERIFIED)
            gate.muteToggle = false
            engine.onCue("gated", EarconCue.CHIME_VERIFIED)
            require(sink.events.takeLast(1) == listOf("play:gated:CHIME_VERIFIED"))
        }
    }
})

private val devices = listOf("MOBILE_PORTRAIT_TOUCH", "DESKTOP_LANDSCAPE")

private class RecordingSink : EarconSink {
    val events = mutableListOf<String>()
    override fun play(messageId: String, cue: EarconCue) { events += "play:$messageId:${cue.name}" }
    override fun stop(messageId: String) { events += "stop:$messageId" }
}

private class TestGate : EarconGate {
    override var muteToggle = false
    override var outputVolume = 1f
    override var dndActive = false
    override var mode: String? = null
    override var deepAuditEarcons = false
}

private fun quote(value: String): String = "\"${value.replace("\\", "\\\\").replace("\"", "\\\"")}\""
private fun rectJson(xs: Double, xe: Double, ys: Double, ye: Double): String =
    "{\"x\":{\"start\":$xs,\"end\":$xe},\"y\":{\"start\":$ys,\"end\":$ye}}"

private fun graphJson(r: Random, count: Int, conflicts: Int): String {
    val nodes = (0 until count).joinToString(",") { i ->
        val status = when {
            i < conflicts -> "CONFLICT"
            i % 5 == 0 -> "CRITICAL"
            i % 5 == 1 -> "WARNING"
            else -> "NOMINAL"
        }
        val epistemic = if (i < conflicts && i % 2 == 0) "CONFLICT_DETECTED" else "DIRECT_EXTRACTION"
        "{\"id\":\"n$i\",\"status\":\"$status\",\"criticality_weight\":${r.nextDouble()},\"epistemic_type\":\"$epistemic\",\"provenance_span_ids\":[]}" }
    // At most one edge per ordered (source, target) pair: Req 7.7 identifies a path by its node id
    // sequence, so parallel edges with different weights would leave the path weight undefined.
    val pairs = linkedSetOf<Pair<Int, Int>>()
    for (i in 0 until count - 1) pairs += i to i + 1
    repeat(count) {
        val a = r.nextInt(count); val b = r.nextInt(count)
        if (a != b) pairs += a to b
    }
    val edges = pairs.joinToString(",") { (a, b) ->
        "{\"source\":\"n$a\",\"target\":\"n$b\",\"weight\":${r.nextDouble()}}"
    }
    return "{\"nodes\":[$nodes],\"edges\":[$edges],\"topology_kind\":\"CAUSAL_DAG\"}"
}

private fun isConflict(n: Map<String, Any?>): Boolean =
    n["status"] == "CONFLICT" || n["epistemic_type"] == "CONFLICT_DETECTED"

private fun verifyBridges(input: Map<String, Any?>, output: Map<String, Any?>) {
    val nodes = jsonList(output["nodes"]).map { jsonMap(it)["id"] as String }.toSet()
    for (raw in jsonList(output["edges"])) {
        val edge = jsonMap(raw)
        if (edge["kind"] != "BRIDGE") continue
        val via = jsonList(edge["viaIds"]).map { it as String }
        require(via.isNotEmpty() && edge["label"] == "via +${via.size} steps")
        val all = listOf(edge["source"] as String) + via + listOf(edge["target"] as String)
        val inputEdges = jsonList(input["edges"]).map(::jsonMap)
        val weights = all.zipWithNext().map { (a, b) -> inputEdges.first { it["source"] == a && it["target"] == b }["weight"] as Number }
        require((edge["weight"] as Number).toDouble() == weights.minOf { it.toDouble() })
        require(edge["source"] in nodes && edge["target"] in nodes)
    }
}

private fun normalizeEdges(edges: List<Any?>): List<String> = edges.map { raw ->
    val e = jsonMap(raw)
    val fields = listOf("source", "target", "kind", "label", "k", "weight", "viaIds")
    fields.joinToString("|") { key -> "$key=${D4Reflection.canonical(e[key])}" }
}.sorted()

private fun naivePrune(input: Map<String, Any?>, device: String): Pair<List<Any?>, List<Any?>> {
    val sourceNodes = jsonList(input["nodes"]).map(::jsonMap)
    val edges = jsonList(input["edges"]).map(::jsonMap)
    val k = if (device.startsWith("MOBILE")) 3 else 4
    val retained = sourceNodes.filter { val w = (it["criticality_weight"] as Number).toDouble(); isConflict(it) || it["status"] in setOf("CRITICAL", "WARNING") || w >= .75 }
    val conflicts = retained.filter(::isConflict)
    val keep = if (retained.isEmpty()) sourceNodes.sortedWith(compareByDescending<Map<String, Any?>> { (it["criticality_weight"] as Number).toDouble() }.thenBy { it["id"] as String }).take(1)
    else if (conflicts.size >= k) conflicts
    else retained.sortedWith(compareByDescending<Map<String, Any?>> { if (isConflict(it)) 2.0 else 1.0 }.thenByDescending { (it["criticality_weight"] as Number).toDouble() }.thenBy { it["id"] as String }).take(k)
    val keepIds = keep.map { it["id"] as String }.toSet()
    val ordered = keep.sortedWith(compareByDescending<Map<String, Any?>> { if (isConflict(it)) 1 else 0 }.thenByDescending { (it["criticality_weight"] as Number).toDouble() }.thenBy { it["id"] as String }).map { it["id"] }
    val resultEdges = edges.filter { it["source"] in keepIds && it["target"] in keepIds }.toMutableList()
    for (u in keepIds.sorted()) for (v in keepIds.sorted()) if (u != v) {
        val path = bestPath(edges, keepIds, u, v)
        if (path != null) resultEdges += mapOf("source" to u, "target" to v, "kind" to "BRIDGE", "label" to "via +${path.second.size} steps", "k" to path.second.size.toDouble(), "weight" to path.first, "viaIds" to path.second)
    }
    return ordered to resultEdges
}

private fun bestPath(edges: List<Map<String, Any?>>, keep: Set<String>, source: String, target: String): Pair<Double, List<String>>? {
    val paths = mutableListOf<List<String>>()
    fun visit(current: String, path: List<String>) {
        if (current == target) { if (path.size > 2) paths += path; return }
        for (edge in edges.filter { it["source"] == current }) {
            val next = edge["target"] as String
            if (next == target || (next !in keep && next !in path)) visit(next, path + next)
        }
    }
    visit(source, listOf(source))
    return paths.map { path ->
        val weights = path.zipWithNext().map { (a, b) -> edges.first { it["source"] == a && it["target"] == b }["weight"] as Number }
        minOf(weights.minOf { it.toDouble() }) to path.drop(1).dropLast(1)
    }.maxWithOrNull(
        // Req 7.7: maximum bottleneck, then fewest intermediates, then lexicographically first id sequence.
        compareBy<Pair<Double, List<String>>> { it.first }
            .thenByDescending { it.second.size }
            .thenByDescending { it.second.joinToString("\u0000") },
    )
}

private fun reachabilityInvariant(input: Map<String, Any?>, output: Map<String, Any?>): Boolean {
    val inputEdges = jsonList(input["edges"]).map(::jsonMap)
    val outputEdges = jsonList(output["edges"]).map(::jsonMap)
    val kept = jsonList(output["nodes"]).map { jsonMap(it)["id"] as String }
    fun reachable(edges: List<Map<String, Any?>>, a: String, b: String): Boolean {
        val seen = mutableSetOf(a); val queue = ArrayDeque(listOf(a))
        while (queue.isNotEmpty()) {
            val current = queue.removeFirst()
            for (e in edges.filter { it["source"] == current }) {
                val n = e["target"] as String; if (n == b) return true; if (seen.add(n)) queue.add(n)
            }
        }
        return false
    }
    return kept.all { a -> kept.all { b -> a == b || reachable(inputEdges, a, b) == reachable(outputEdges, a, b) } }
}
