package capme.vanilla.agentview

import com.example.capme.agent.AgentViewCompiler
import com.squareup.moshi.Moshi
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

@Suppress("UNCHECKED_CAST")
class AgentViewCompilerVanillaTest : FunSpec({

    val adapter = Moshi.Builder().build().adapter(Any::class.java)

    fun parse(json: String): Map<String, Any?> = adapter.fromJson(json) as Map<String, Any?>

    fun types(plan: List<Map<String, Any?>>): List<String> = plan.map { it["type"] as String }

    fun find(plan: List<Map<String, Any?>>, type: String): Map<String, Any?> =
        plan.first { it["type"] == type }

    fun n(v: Any?): Long = (v as Number).toLong()

    fun input(
        cell: String,
        status: String = "RUNNING",
        turns: String = "[]",
        approvals: String = "[]",
        facts: String = "{}",
        csps: String = "{}",
        checks: String = "[]",
        usage: String = """{"credits":1.5,"tokens":1000,"context_percent":10}""",
        raw: String = "[]",
    ): Map<String, Any?> = parse(
        """{
          "session": {"status": "$status"},
          "turns": $turns,
          "pending_approvals": $approvals,
          "facts_by_turn": $facts,
          "csp_by_turn": $csps,
          "check_runs": $checks,
          "usage": $usage,
          "render_cell": "$cell",
          "viewport": {"widthPx": 1080, "heightPx": 2200, "density": 2.75},
          "raw_events": $raw
        }""",
    )

    val turns2 = """[
      {"turn_id":"t1","prompt":"first","plan":[{"text":"p1","status":"DONE"}],
       "tool_calls":[{"id":"c1","title":"run","status":"OK","output":"out1"}],
       "agent_text":"hello","decisions":[{"proposal_id":"a1","outcome":"APPROVED"}]},
      {"turn_id":"t2","prompt":"second","plan":[],"tool_calls":[],"agent_text":"bye","decisions":[]}
    ]"""

    val approvals = """[
      {"proposal_id":"p-late","created_at":"2026-01-02T00:00:00Z","summary":"late","allowed_surfaces":["TAP"],"files":[{"path":"b.kt","diff":"d2"}]},
      {"proposal_id":"p-early-voice","created_at":"2026-01-01T00:00:00Z","summary":"voice only","allowed_surfaces":["VOICE"],"files":[]},
      {"proposal_id":"p-mid","created_at":"2026-01-01T12:00:00Z","summary":"mid","allowed_surfaces":["TAP","VOICE"],"files":[{"path":"a.kt","diff":"d1"}]}
    ]"""

    val facts = """{
      "t1":{"rows":[{"label":"Files","value":"2"}],"files_changed":["b.kt","a.kt"],"ungated":["rm -rf x"]},
      "t2":{"rows":[],"files_changed":["a.kt","c.kt"],"ungated":["curl y","wget z"]}
    }"""

    val checks = """[
      {"command":"test","status":"PASS"},
      {"command":"lint","status":"FAIL"},
      {"command":"build","status":"STALE"},
      {"command":"fmt","status":"PASS"}
    ]"""

    context("status label") {
        test("every cell starts with a StatusLabel carrying the session status") {
            listOf(
                "KINETIC_MOBILE", "KINETIC_DESKTOP", "GLANCEABLE_MOBILE", "GLANCEABLE_DESKTOP",
                "DEEP_AUDIT_MOBILE", "DEEP_AUDIT_DESKTOP",
            ).forEach { cell ->
                val plan = AgentViewCompiler.compile(input(cell, status = "AWAITING_APPROVAL"))
                plan.first()["type"] shouldBe "StatusLabel"
                plan.first()["status"] shouldBe "AWAITING_APPROVAL"
                (plan.first()["text"] as String).isNotEmpty() shouldBe true
            }
        }

        test("status text is fixed per status and distinct") {
            val statuses = listOf("IDLE", "RUNNING", "AWAITING_APPROVAL", "ERROR", "CLOSED")
            val texts = statuses.map { AgentViewCompiler.statusText(it) }
            texts.toSet().size shouldBe statuses.size
            statuses.forEach { AgentViewCompiler.statusText(it) shouldBe AgentViewCompiler.statusText(it) }
        }
    }

    context("kinetic") {
        test("KINETIC cells produce only the status label") {
            listOf("KINETIC_MOBILE", "KINETIC_DESKTOP").forEach {
                val plan = AgentViewCompiler.compile(input(it, turns = turns2, approvals = approvals, facts = facts))
                types(plan) shouldBe listOf("StatusLabel")
            }
        }
    }

    context("glanceable") {
        test("block order with a tappable approval") {
            val plan = AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", turns = turns2, approvals = approvals, facts = facts))
            types(plan) shouldBe listOf("StatusLabel", "Headline", "Counters", "UngatedBanner", "ApprovalDock")
        }

        test("no ApprovalDock when no approval allows TAP") {
            val voiceOnly = """[{"proposal_id":"v","created_at":"2026-01-01T00:00:00Z","summary":"s","allowed_surfaces":["VOICE"],"files":[]}]"""
            val plan = AgentViewCompiler.compile(input("GLANCEABLE_DESKTOP", approvals = voiceOnly))
            types(plan) shouldBe listOf("StatusLabel", "Headline", "Counters", "UngatedBanner")
        }

        test("no ApprovalDock without approvals") {
            val plan = AgentViewCompiler.compile(input("GLANCEABLE_DESKTOP"))
            types(plan).contains("ApprovalDock") shouldBe false
        }

        test("headline is the bluf_headline of the latest CSP") {
            val csps = """{
              "t1":{"bluf_headline":"old headline","derivation":"d1","csp":{}},
              "t2":{"bluf_headline":"new headline","derivation":"d2","csp":{}}
            }"""
            val h = find(AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", turns = turns2, csps = csps)), "Headline")
            h["text"] shouldBe "new headline"
            h["derivation"] shouldBe "d2"
            h["turn_id"] shouldBe "t2"
        }

        test("headline skips a turn that has no CSP") {
            val csps = """{"t1":{"bluf_headline":"only one","derivation":"d1","csp":{}}}"""
            val h = find(AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", turns = turns2, csps = csps)), "Headline")
            h["text"] shouldBe "only one"
            h["turn_id"] shouldBe "t1"
        }

        test("headline is empty without any CSP") {
            val h = find(AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", turns = turns2)), "Headline")
            h["text"] shouldBe ""
            h["derivation"] shouldBe null
            h["turn_id"] shouldBe null
        }

        test("headline reports presenter unavailable on a system error CSP") {
            val csps = """{"t2":{"system_error":true,"bluf_headline":"ignored"}}"""
            val h = find(AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", turns = turns2, csps = csps)), "Headline")
            h["text"] shouldBe "Presenter unavailable"
            h["derivation"] shouldBe null
        }

        test("counters count distinct changed files, approvals, ungated and checks") {
            val c = find(
                AgentViewCompiler.compile(
                    input("GLANCEABLE_DESKTOP", turns = turns2, approvals = approvals, facts = facts, checks = checks),
                ),
                "Counters",
            )
            n(c["files_changed"]) shouldBe 3L
            n(c["pending_approvals"]) shouldBe 3L
            n(c["ungated"]) shouldBe 3L
            n(c["checks_pass"]) shouldBe 2L
            n(c["checks_fail"]) shouldBe 1L
            n(c["checks_stale"]) shouldBe 1L
        }

        test("counters are zero for an empty session") {
            val c = find(AgentViewCompiler.compile(input("GLANCEABLE_DESKTOP")), "Counters")
            listOf("files_changed", "pending_approvals", "ungated", "checks_pass", "checks_fail", "checks_stale")
                .forEach { n(c[it]) shouldBe 0L }
        }

        test("ungated banner shows count and first item") {
            val b = find(AgentViewCompiler.compile(input("GLANCEABLE_DESKTOP", turns = turns2, facts = facts)), "UngatedBanner")
            n(b["count"]) shouldBe 3L
            b["first"] shouldBe "rm -rf x"
        }

        test("ungated banner has null first when nothing ungated") {
            val b = find(AgentViewCompiler.compile(input("GLANCEABLE_DESKTOP")), "UngatedBanner")
            n(b["count"]) shouldBe 0L
            b["first"] shouldBe null
        }

        test("dock targets the oldest approval that allows TAP") {
            val d = find(
                AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", approvals = approvals)),
                "ApprovalDock",
            )
            d["proposal_id"] shouldBe "p-mid"
            d["allowed_surfaces"] shouldBe listOf("TAP", "VOICE")
        }

        test("dock has Approve, Decline and Pin for Desk controls with rects") {
            val d = find(AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", approvals = approvals)), "ApprovalDock")
            val controls = d["controls"] as List<Map<String, Any?>>
            controls.map { it["id"] } shouldBe listOf("approve", "decline", "pin")
            controls.map { it["label"] } shouldBe listOf("Approve", "Decline", "Pin for Desk")
            controls.forEach { c ->
                val rect = c["rect"] as Map<String, Any?>
                val x = rect["x"] as Map<String, Any?>
                val y = rect["y"] as Map<String, Any?>
                ((x["end"] as Number).toDouble() > (x["start"] as Number).toDouble()) shouldBe true
                ((y["end"] as Number).toDouble() > (y["start"] as Number).toDouble()) shouldBe true
            }
        }

        test("dock controls lie inside the viewport") {
            val d = find(AgentViewCompiler.compile(input("GLANCEABLE_MOBILE", approvals = approvals)), "ApprovalDock")
            val controls = d["controls"] as List<Map<String, Any?>>
            controls.forEach { c ->
                val rect = c["rect"] as Map<String, Any?>
                val x = rect["x"] as Map<String, Any?>
                val y = rect["y"] as Map<String, Any?>
                ((x["start"] as Number).toDouble() >= 0.0) shouldBe true
                ((x["end"] as Number).toDouble() <= 1080.0) shouldBe true
                ((y["start"] as Number).toDouble() >= 0.0) shouldBe true
                ((y["end"] as Number).toDouble() <= 2200.0) shouldBe true
            }
        }
    }

    context("deep audit") {
        val expectedTypes = listOf(
            "StatusLabel", "UngatedBanner", "ApprovalCard", "ApprovalCard", "ApprovalCard",
            "Timeline", "FactsPanel", "CspPanel", "ChecksPanel", "UsageBar", "RawPanel",
        )

        test("block order on desktop and mobile") {
            listOf("DEEP_AUDIT_DESKTOP", "DEEP_AUDIT_MOBILE").forEach {
                val plan = AgentViewCompiler.compile(
                    input(it, turns = turns2, approvals = approvals, facts = facts, checks = checks),
                )
                types(plan) shouldBe expectedTypes
            }
        }

        test("with no approvals no ApprovalCard is emitted") {
            val plan = AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP"))
            types(plan) shouldBe listOf(
                "StatusLabel", "UngatedBanner", "Timeline", "FactsPanel", "CspPanel", "ChecksPanel", "UsageBar", "RawPanel",
            )
        }

        test("approval cards are oldest first") {
            val plan = AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", approvals = approvals))
            plan.filter { it["type"] == "ApprovalCard" }.map { it["proposal_id"] } shouldBe
                listOf("p-early-voice", "p-mid", "p-late")
        }

        test("diff mode is SIDE_BY_SIDE on desktop and UNIFIED on mobile") {
            AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", approvals = approvals))
                .filter { it["type"] == "ApprovalCard" }.forEach { it["diff_mode"] shouldBe "SIDE_BY_SIDE" }
            AgentViewCompiler.compile(input("DEEP_AUDIT_MOBILE", approvals = approvals))
                .filter { it["type"] == "ApprovalCard" }.forEach { it["diff_mode"] shouldBe "UNIFIED" }
        }

        test("approval card carries summary, surfaces and files") {
            val card = AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", approvals = approvals))
                .first { it["proposal_id"] == "p-mid" }
            card["summary"] shouldBe "mid"
            card["allowed_surfaces"] shouldBe listOf("TAP", "VOICE")
            val files = card["files"] as List<Map<String, Any?>>
            files.size shouldBe 1
            files[0]["path"] shouldBe "a.kt"
            files[0]["diff"] shouldBe "d1"
        }

        test("timeline order within a turn and across turns") {
            val tl = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", turns = turns2)), "Timeline")
            val items = tl["items"] as List<Map<String, Any?>>
            items.map { it["type"] } shouldBe
                listOf("Prompt", "Plan", "ToolCall", "AgentText", "Decision", "Prompt", "AgentText")
            items.map { it["turn_id"] } shouldBe listOf("t1", "t1", "t1", "t1", "t1", "t2", "t2")
        }

        test("agent text blocks carry the unverified label") {
            val tl = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", turns = turns2)), "Timeline")
            val texts = (tl["items"] as List<Map<String, Any?>>).filter { it["type"] == "AgentText" }
            texts.size shouldBe 2
            texts.forEach { it["label"] shouldBe "Agent says (unverified)" }
            texts.map { it["text"] } shouldBe listOf("hello", "bye")
        }

        test("tool output is collapsed on mobile only") {
            fun toolCall(cell: String) =
                (find(AgentViewCompiler.compile(input(cell, turns = turns2)), "Timeline")["items"] as List<Map<String, Any?>>)
                    .first { it["type"] == "ToolCall" }
            toolCall("DEEP_AUDIT_MOBILE")["output_collapsed"] shouldBe true
            toolCall("DEEP_AUDIT_DESKTOP")["output_collapsed"] shouldBe false
            toolCall("DEEP_AUDIT_DESKTOP")["output"] shouldBe "out1"
            toolCall("DEEP_AUDIT_DESKTOP")["status"] shouldBe "OK"
        }

        test("facts panel lists rows per turn") {
            val fp = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", turns = turns2, facts = facts)), "FactsPanel")
            val ts = fp["turns"] as List<Map<String, Any?>>
            ts.map { it["turn_id"] } shouldBe listOf("t1", "t2")
            val rows = ts[0]["rows"] as List<Map<String, Any?>>
            rows.size shouldBe 1
            rows[0]["label"] shouldBe "Files"
            rows[0]["value"] shouldBe "2"
            (ts[1]["rows"] as List<*>).size shouldBe 0
        }

        test("csp panel layout is a 50 percent bottom sheet on mobile and full on desktop") {
            find(AgentViewCompiler.compile(input("DEEP_AUDIT_MOBILE")), "CspPanel")["layout"] shouldBe "BOTTOM_SHEET_50"
            find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP")), "CspPanel")["layout"] shouldBe "FULL"
            find(AgentViewCompiler.compile(input("DEEP_AUDIT_MOBILE")), "CspPanel")["engine_cell"] shouldBe "DEEP_AUDIT_MOBILE"
        }

        test("csp panel marks a turn VERIFIED when a CSP exists") {
            val csps = """{"t1":{"bluf_headline":"h","csp":{"k":"v"}}}"""
            val cp = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", turns = turns2, csps = csps)), "CspPanel")
            val ts = cp["turns"] as List<Map<String, Any?>>
            ts[0]["state"] shouldBe "VERIFIED"
            ts[0]["csp"] shouldBe mapOf("k" to "v")
        }

        test("csp panel falls back to unverified facts and labelled agent text without a CSP") {
            val cp = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", turns = turns2, facts = facts)), "CspPanel")
            val t = (cp["turns"] as List<Map<String, Any?>>)[0]
            t["state"] shouldBe "UNVERIFIED"
            val fm = t["final_message"] as Map<String, Any?>
            fm["label"] shouldBe "Agent says (unverified)"
            fm["text"] shouldBe "hello"
            (t["facts"] as List<*>).size shouldBe 1
        }

        test("csp panel treats a system error CSP as unverified") {
            val csps = """{"t1":{"system_error":true}}"""
            val cp = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", turns = turns2, csps = csps)), "CspPanel")
            (cp["turns"] as List<Map<String, Any?>>)[0]["state"] shouldBe "UNVERIFIED"
        }

        test("checks panel flags STALE runs") {
            val runs = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", checks = checks)), "ChecksPanel")["runs"]
                as List<Map<String, Any?>>
            runs.map { it["command"] } shouldBe listOf("test", "lint", "build", "fmt")
            runs.map { it["stale"] } shouldBe listOf(false, false, true, false)
            runs.map { it["status"] } shouldBe listOf("PASS", "FAIL", "STALE", "PASS")
        }

        test("usage bar warns at 80 percent and above") {
            fun bar(pct: Int) = find(
                AgentViewCompiler.compile(
                    input("DEEP_AUDIT_DESKTOP", usage = """{"credits":2,"tokens":50,"context_percent":$pct}"""),
                ),
                "UsageBar",
            )
            bar(79)["warning"] shouldBe false
            bar(80)["warning"] shouldBe true
            bar(100)["warning"] shouldBe true
            n(bar(79)["context_percent"]) shouldBe 79L
            n(bar(79)["tokens"]) shouldBe 50L
            n(bar(79)["credits"]) shouldBe 2L
        }

        test("raw panel is collapsed and serialises events as compact JSON") {
            val raw = """[{"a":1,"b":"x"},{"c":[true,null]}]"""
            val rp = find(AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", raw = raw)), "RawPanel")
            rp["collapsed"] shouldBe true
            rp["events"] shouldBe listOf("""{"a":1,"b":"x"}""", """{"c":[true,null]}""")
        }

        test("ungated banner appears in deep audit too") {
            val b = find(AgentViewCompiler.compile(input("DEEP_AUDIT_MOBILE", turns = turns2, facts = facts)), "UngatedBanner")
            n(b["count"]) shouldBe 3L
            b["first"] shouldBe "rm -rf x"
        }
    }

    context("purity") {
        test("compiling twice yields equal plans for every cell") {
            listOf(
                "KINETIC_MOBILE", "GLANCEABLE_MOBILE", "GLANCEABLE_DESKTOP", "DEEP_AUDIT_MOBILE", "DEEP_AUDIT_DESKTOP",
            ).forEach { cell ->
                val i = input(cell, turns = turns2, approvals = approvals, facts = facts, checks = checks)
                AgentViewCompiler.compile(i) shouldBe AgentViewCompiler.compile(i)
            }
        }

        test("input is not mutated") {
            val i = input("DEEP_AUDIT_DESKTOP", turns = turns2, approvals = approvals, facts = facts)
            val copy = input("DEEP_AUDIT_DESKTOP", turns = turns2, approvals = approvals, facts = facts)
            AgentViewCompiler.compile(i)
            i shouldBe copy
        }

        test("approval order in the input does not change the plan") {
            val reversed = """[
              {"proposal_id":"p-mid","created_at":"2026-01-01T12:00:00Z","summary":"mid","allowed_surfaces":["TAP","VOICE"],"files":[{"path":"a.kt","diff":"d1"}]},
              {"proposal_id":"p-early-voice","created_at":"2026-01-01T00:00:00Z","summary":"voice only","allowed_surfaces":["VOICE"],"files":[]},
              {"proposal_id":"p-late","created_at":"2026-01-02T00:00:00Z","summary":"late","allowed_surfaces":["TAP"],"files":[{"path":"b.kt","diff":"d2"}]}
            ]"""
            AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", approvals = approvals)) shouldBe
                AgentViewCompiler.compile(input("DEEP_AUDIT_DESKTOP", approvals = reversed))
        }

        test("empty input compiles without throwing") {
            val plan = AgentViewCompiler.compile(emptyMap())
            plan[0]["type"] shouldBe "StatusLabel"
        }
    }
})
