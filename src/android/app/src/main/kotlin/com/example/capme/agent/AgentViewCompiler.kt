package com.example.capme.agent

import com.example.capme.allen.Interval
import com.example.capme.viewport.Rect
import com.example.capme.viewport.TapTarget
import com.example.capme.viewport.Viewport
import com.example.capme.viewport.placeTapTargets

/**
 * Agent_View_Compiler (design A12, Req 14). Pure: same input, same plan.
 * Kotlin port of src/desktop/src/agent/compiler.ts. Input is the parsed fixture `input` object
 * (JSON maps, lists, strings, numbers); the plan is a list of blocks tagged by `type`.
 */
object AgentViewCompiler {
    const val AGENT_TEXT_LABEL = "Agent says (unverified)"
    const val CONTEXT_WARNING_PERCENT = 80

    private val STATUS_TEXT = mapOf(
        "IDLE" to "Idle",
        "RUNNING" to "Working",
        "AWAITING_APPROVAL" to "Waiting for your approval",
        "ERROR" to "Error",
        "CLOSED" to "Closed",
    )

    fun statusText(status: String): String = STATUS_TEXT[status] ?: status

    @Suppress("UNCHECKED_CAST")
    private fun obj(v: Any?): Map<String, Any?> = (v as? Map<String, Any?>) ?: emptyMap()

    private fun list(v: Any?): List<Any?> = (v as? List<Any?>) ?: emptyList()

    private fun str(v: Any?): String = (v as? String) ?: ""

    private fun dbl(v: Any?): Double = (v as? Number)?.toDouble() ?: 0.0

    /** JSON number: integral values print as integers, matching the TypeScript port. */
    private fun num(d: Double): Number =
        if (d.isFinite() && d == Math.floor(d) && Math.abs(d) < 9.0e15) d.toLong() else d

    private fun numOf(v: Any?): Number = num(dbl(v))

    private fun block(type: String, vararg fields: Pair<String, Any?>): Map<String, Any?> {
        val m = LinkedHashMap<String, Any?>()
        m["type"] = type
        fields.forEach { m[it.first] = it.second }
        return m
    }

    private fun isMobile(cell: String) = cell.endsWith("_MOBILE")

    private fun oldestFirst(approvals: List<Any?>): List<Map<String, Any?>> =
        approvals.map { obj(it) }.sortedWith(
            compareBy<Map<String, Any?>> { str(it["created_at"]) }.thenBy { str(it["proposal_id"]) },
        )

    private fun turnsOf(input: Map<String, Any?>) = list(input["turns"]).map { obj(it) }

    private fun factsOf(input: Map<String, Any?>, turnId: String): Map<String, Any?> =
        obj(obj(input["facts_by_turn"])[turnId])

    private fun ungatedItems(input: Map<String, Any?>): List<String> =
        turnsOf(input).flatMap { list(factsOf(input, str(it["turn_id"]))["ungated"]).map(::str) }

    private fun changedFiles(input: Map<String, Any?>): List<String> {
        val seen = LinkedHashSet<String>()
        for (t in turnsOf(input)) list(factsOf(input, str(t["turn_id"]))["files_changed"]).forEach { seen.add(str(it)) }
        return seen.sorted()
    }

    private fun factRows(input: Map<String, Any?>, turnId: String): List<Any?> =
        list(factsOf(input, turnId)["rows"]).map {
            val r = obj(it)
            linkedMapOf<String, Any?>("label" to r["label"], "value" to r["value"])
        }

    private fun statusLabel(input: Map<String, Any?>): Map<String, Any?> {
        val status = str(obj(input["session"])["status"])
        return block("StatusLabel", "status" to status, "text" to statusText(status))
    }

    private fun ungatedBanner(input: Map<String, Any?>): Map<String, Any?> {
        val items = ungatedItems(input)
        return block("UngatedBanner", "count" to items.size, "first" to items.firstOrNull())
    }

    private fun headline(input: Map<String, Any?>): Map<String, Any?> {
        val turns = turnsOf(input)
        val csps = obj(input["csp_by_turn"])
        for (i in turns.indices.reversed()) {
            val turnId = str(turns[i]["turn_id"])
            if (!csps.containsKey(turnId) || csps[turnId] == null) continue
            val csp = obj(csps[turnId])
            if (csp["system_error"] == true) {
                return block("Headline", "text" to "Presenter unavailable", "derivation" to null, "turn_id" to turnId)
            }
            return block(
                "Headline",
                "text" to (csp["bluf_headline"] as? String ?: ""),
                "derivation" to csp["derivation"],
                "turn_id" to turnId,
            )
        }
        return block("Headline", "text" to "", "derivation" to null, "turn_id" to null)
    }

    private fun counters(input: Map<String, Any?>): Map<String, Any?> {
        val runs = list(input["check_runs"]).map { obj(it) }
        fun count(s: String) = runs.count { it["status"] == s }
        return block(
            "Counters",
            "files_changed" to changedFiles(input).size,
            "pending_approvals" to list(input["pending_approvals"]).size,
            "ungated" to ungatedItems(input).size,
            "checks_pass" to count("PASS"),
            "checks_fail" to count("FAIL"),
            "checks_stale" to count("STALE"),
        )
    }

    private fun rectMap(r: Rect): Map<String, Any?> = linkedMapOf(
        "x" to linkedMapOf<String, Any?>("start" to num(r.x.start), "end" to num(r.x.end)),
        "y" to linkedMapOf<String, Any?>("start" to num(r.y.start), "end" to num(r.y.end)),
    )

    private fun approvalDock(input: Map<String, Any?>): Map<String, Any?>? {
        val target = oldestFirst(list(input["pending_approvals"]))
            .firstOrNull { list(it["allowed_surfaces"]).contains("TAP") } ?: return null
        val vpIn = obj(input["viewport"])
        val vp = Viewport(dbl(vpIn["widthPx"]), dbl(vpIn["heightPx"]), dbl(vpIn["density"]))
        val w = vp.widthPx
        val h = vp.heightPx
        val slot = (0.9 * w) / 3
        val defs = listOf("approve" to "Approve", "decline" to "Decline", "pin" to "Pin for Desk")
        val raw = defs.mapIndexed { i, d ->
            TapTarget(
                d.first,
                Rect(
                    Interval(0.05 * w + i * slot, 0.05 * w + (i + 1) * slot),
                    Interval(0.8 * h, 0.8 * h + 64),
                ),
            )
        }
        val placed = placeTapTargets(raw, vp)
        val controls = defs.mapIndexed { i, d ->
            linkedMapOf<String, Any?>("id" to d.first, "label" to d.second, "rect" to rectMap((placed.getOrNull(i) ?: raw[i]).rect))
        }
        return block(
            "ApprovalDock",
            "proposal_id" to target["proposal_id"],
            "allowed_surfaces" to list(target["allowed_surfaces"]).toList(),
            "controls" to controls,
        )
    }

    private fun approvalCard(a: Map<String, Any?>, mode: String): Map<String, Any?> = block(
        "ApprovalCard",
        "proposal_id" to a["proposal_id"],
        "summary" to a["summary"],
        "diff_mode" to mode,
        "allowed_surfaces" to list(a["allowed_surfaces"]).toList(),
        "files" to list(a["files"]).map {
            val f = obj(it)
            linkedMapOf<String, Any?>("path" to f["path"], "diff" to f["diff"])
        },
    )

    private fun timeline(input: Map<String, Any?>, collapsed: Boolean): Map<String, Any?> {
        val items = mutableListOf<Map<String, Any?>>()
        for (t in turnsOf(input)) {
            val tid = t["turn_id"]
            items += block("Prompt", "turn_id" to tid, "text" to t["prompt"])
            for (p in list(t["plan"]).map { obj(it) }) {
                items += block("Plan", "turn_id" to tid, "text" to p["text"], "status" to p["status"])
            }
            for (c in list(t["tool_calls"]).map { obj(it) }) {
                items += block(
                    "ToolCall",
                    "turn_id" to tid,
                    "id" to c["id"],
                    "title" to c["title"],
                    "status" to c["status"],
                    "output" to str(c["output"]),
                    "output_collapsed" to collapsed,
                )
            }
            items += block("AgentText", "turn_id" to tid, "label" to AGENT_TEXT_LABEL, "text" to t["agent_text"])
            for (d in list(t["decisions"]).map { obj(it) }) {
                items += block("Decision", "turn_id" to tid, "proposal_id" to d["proposal_id"], "outcome" to d["outcome"])
            }
        }
        return block("Timeline", "items" to items)
    }

    private fun factsPanel(input: Map<String, Any?>): Map<String, Any?> = block(
        "FactsPanel",
        "turns" to turnsOf(input).map {
            val tid = str(it["turn_id"])
            linkedMapOf<String, Any?>("turn_id" to tid, "rows" to factRows(input, tid))
        },
    )

    private fun cspPanel(input: Map<String, Any?>, cell: String): Map<String, Any?> {
        val csps = obj(input["csp_by_turn"])
        return block(
            "CspPanel",
            "engine_cell" to cell,
            "layout" to if (isMobile(cell)) "BOTTOM_SHEET_50" else "FULL",
            "turns" to turnsOf(input).map { t ->
                val tid = str(t["turn_id"])
                val csp = csps[tid]
                if (csp == null || obj(csp)["system_error"] == true) {
                    linkedMapOf<String, Any?>(
                        "turn_id" to tid,
                        "state" to "UNVERIFIED",
                        "facts" to factRows(input, tid),
                        "final_message" to linkedMapOf<String, Any?>("label" to AGENT_TEXT_LABEL, "text" to t["agent_text"]),
                    )
                } else {
                    linkedMapOf<String, Any?>("turn_id" to tid, "state" to "VERIFIED", "csp" to obj(csp)["csp"])
                }
            },
        )
    }

    private fun checksPanel(input: Map<String, Any?>): Map<String, Any?> = block(
        "ChecksPanel",
        "runs" to list(input["check_runs"]).map {
            val c = obj(it)
            linkedMapOf<String, Any?>("command" to c["command"], "status" to c["status"], "stale" to (c["status"] == "STALE"))
        },
    )

    private fun usageBar(input: Map<String, Any?>): Map<String, Any?> {
        val u = obj(input["usage"])
        return block(
            "UsageBar",
            "credits" to numOf(u["credits"]),
            "tokens" to numOf(u["tokens"]),
            "context_percent" to numOf(u["context_percent"]),
            "warning" to (dbl(u["context_percent"]) >= CONTEXT_WARNING_PERCENT),
        )
    }

    private fun rawPanel(input: Map<String, Any?>): Map<String, Any?> =
        block("RawPanel", "collapsed" to true, "events" to list(input["raw_events"]).map { stringify(it) })

    /** Compact JSON in insertion order, like JSON.stringify. */
    private fun stringify(v: Any?): String = when (v) {
        null -> "null"
        is String -> quote(v)
        is Boolean -> v.toString()
        is Number -> if (v is Double || v is Float) num(v.toDouble()).toString() else v.toString()
        is Map<*, *> -> v.entries.joinToString(",", "{", "}") { quote(it.key.toString()) + ":" + stringify(it.value) }
        is Iterable<*> -> v.joinToString(",", "[", "]") { stringify(it) }
        else -> quote(v.toString())
    }

    private fun quote(s: String): String = buildString {
        append('"')
        for (ch in s) {
            when (ch) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000c' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (ch.code < 0x20) append("\\u%04x".format(ch.code)) else append(ch)
            }
        }
        append('"')
    }

    fun compile(input: Map<String, Any?>): List<Map<String, Any?>> {
        val cell = str(input["render_cell"])
        val plan = mutableListOf(statusLabel(input))
        if (cell.startsWith("KINETIC")) return plan

        if (cell.startsWith("GLANCEABLE")) {
            plan += headline(input)
            plan += counters(input)
            plan += ungatedBanner(input)
            approvalDock(input)?.let { plan += it }
            return plan
        }

        val mobile = isMobile(cell)
        plan += ungatedBanner(input)
        for (a in oldestFirst(list(input["pending_approvals"]))) {
            plan += approvalCard(a, if (mobile) "UNIFIED" else "SIDE_BY_SIDE")
        }
        plan += timeline(input, mobile)
        plan += factsPanel(input)
        plan += cspPanel(input, cell)
        plan += checksPanel(input)
        plan += usageBar(input)
        plan += rawPanel(input)
        return plan
    }
}
