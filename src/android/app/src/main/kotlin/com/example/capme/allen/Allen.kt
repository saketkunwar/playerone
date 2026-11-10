package com.example.capme.allen

/** Allen interval algebra (Req 7.8, 8.1). Port of desktop/src/allen/index.ts. */
data class Interval(val start: Double, val end: Double)

val ALL_ALLEN_RELATIONS: List<String> = listOf("<", ">", "m", "mi", "o", "oi", "s", "si", "d", "di", "f", "fi", "=")

fun allenRelation(a: Interval, b: Interval): String = when {
    a.end < b.start -> "<"
    a.end == b.start -> "m"
    a.start > b.end -> ">"
    a.start == b.end -> "mi"
    a.start == b.start && a.end == b.end -> "="
    a.start == b.start -> if (a.end < b.end) "s" else "si"
    a.end == b.end -> if (a.start > b.start) "f" else "fi"
    a.start > b.start && a.end < b.end -> "d"
    a.start < b.start && a.end > b.end -> "di"
    a.start < b.start -> "o"
    else -> "oi"
}

private val table: Map<String, Set<String>> by lazy {
    val intervals = buildList {
        for (s in 0 until 6) for (e in s + 1 until 6) add(Interval(s.toDouble(), e.toDouble()))
    }
    val result = HashMap<String, MutableSet<String>>()
    for (a in intervals) for (b in intervals) {
        val r1 = allenRelation(a, b)
        for (c in intervals) {
            result.getOrPut("$r1|${allenRelation(b, c)}") { HashSet() }.add(allenRelation(a, c))
        }
    }
    result
}

fun composeRelation(r1: String, r2: String): List<String> {
    val set = table["$r1|$r2"]
    return ALL_ALLEN_RELATIONS.filter { set?.contains(it) == true }
}

fun composeRelations(s: List<String>, t: List<String>): List<String> {
    val out = HashSet<String>()
    for (a in s) for (b in t) out.addAll(composeRelation(a, b))
    return ALL_ALLEN_RELATIONS.filter { it in out }
}
