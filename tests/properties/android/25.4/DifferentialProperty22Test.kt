package capme.properties.`25_4`

import io.kotest.core.spec.style.FunSpec
import io.kotest.property.Arb
import io.kotest.property.arbitrary.int
import io.kotest.property.checkAll
import java.io.File
import java.nio.charset.StandardCharsets
import java.util.concurrent.TimeUnit

/** Property 22: the Kotlin and TypeScript D-4 ports agree on canonical JSON. */
class DifferentialProperty22Test : FunSpec({
    test("Property 22: batched TypeScript/Kotlin differential and locked fixtures") {
        val cases = (0 until 30).map { i -> compileCase(i) }
        val fixtureData = readFixtures()
        val fixtureCases = fixtureData.map { it.first }
        val fixtureExpected = fixtureData.map { it.second }
        val auxiliary = auxiliaryCases()
        val all = cases + fixtureCases + auxiliary
        val tsResults = runTypeScript(all)
        require(tsResults.size == all.size)

        cases.forEachIndexed { index, input ->
            val kotlinPlan = invokeCase(input)
            val tsPlan = tsResults[index]
            require(D4Reflection.canonical(kotlinPlan) == D4Reflection.canonical(tsPlan)) {
                "compile differential mismatch at generated case $index"
            }
        }
        fixtureCases.forEachIndexed { index, input ->
            val expected = fixtureExpected[index]
            val kotlinPlan = invokeCase(input)
            val tsPlan = tsResults[cases.size + index]
            require(D4Reflection.canonical(kotlinPlan) == expected) { "Kotlin fixture mismatch ${fixtureCases[index].cell}" }
            require(D4Reflection.canonical(tsPlan) == expected) { "TypeScript fixture mismatch ${fixtureCases[index].cell}" }
        }
        auxiliary.forEachIndexed { index, input ->
            val expected = D4Reflection.canonical(invokeCase(input))
            val actual = D4Reflection.canonical(tsResults[cases.size + fixtureCases.size + index])
            require(expected == actual) { "D-4 auxiliary differential mismatch at $index (${input.operation})" }
        }
    }
})

private data class CompileInput(
    val csp: String,
    val cell: String,
    val viewport: String,
    val settings: String,
    val operation: String = "compile",
    val operationArgs: List<String> = emptyList(),
) {
    fun json(): String = if (operation == "compile") {
        "{\"op\":\"compile\",\"csp\":$csp,\"render_cell\":\"$cell\",\"viewport\":$viewport,\"settings\":$settings}"
    } else {
        "{\"op\":\"$operation\",\"args\":[${operationArgs.joinToString(",")}]}"
    }
}

private fun invokeCase(input: CompileInput): Any? = when (input.operation) {
    "compile" -> D4Reflection.output(D4Reflection.invoke("compiler", "compile", listOf(input.csp, quote(input.cell), input.viewport, input.settings)))
    "prune" -> D4Reflection.output(D4Reflection.invoke("pruner", "prune", input.operationArgs))
    "resolveCamera" -> D4Reflection.output(D4Reflection.invoke("viewport", "resolveCamera", input.operationArgs))
    "placeTapTargets" -> D4Reflection.output(D4Reflection.invoke("viewport", "placeTapTargets", input.operationArgs))
    "activeSurfaces" -> D4Reflection.output(D4Reflection.invoke("compiler", "activeSurfaces", input.operationArgs))
    "statusColour" -> D4Reflection.output(D4Reflection.invokeNullable("compiler", "statusColour", input.operationArgs))
    else -> error("unknown D-4 operation ${input.operation}")
}

private fun compileKotlin(input: CompileInput): Any? = invokeCase(input)

private fun runTypeScript(inputs: List<CompileInput>): List<Any?> {
    val root = repoRoot()
    // tsx is installed in src/desktop/node_modules only, so npx must start there. The driver is an
    // ESM file (.mts) that imports the TypeScript D-4 facade by absolute file URL.
    val desktop = File(root, "src/desktop")
    val facade = File(desktop, "src/compiler/index.ts").toPath().toUri().toString()
    val driver = File.createTempFile("capme-p22-", ".mts")
    driver.deleteOnExit()
    driver.writeText(TS_DRIVER.replace("__FACADE_URL__", facade), StandardCharsets.UTF_8)
    val command = listOf("npx", "--no-install", "tsx", driver.absolutePath)
    val process = try {
        ProcessBuilder(command).directory(desktop).redirectErrorStream(true).start()
    } catch (e: Exception) {
        error("Property 22 requires node and npx --no-install tsx; process could not start: ${e.message}")
    }
    val payload = "[${inputs.joinToString(",") { it.json() }}]"
    process.outputStream.use { it.write(payload.toByteArray(StandardCharsets.UTF_8)) }
    // Read before waiting so a large output cannot fill the pipe and block the child.
    val output = process.inputStream.bufferedReader().readText()
    require(process.waitFor(90, TimeUnit.SECONDS)) { "TypeScript differential child process timed out" }
    driver.delete()
    require(process.exitValue() == 0) { "TypeScript differential failed: $output" }
    return jsonList(D4Reflection.parse(output))
}

private fun repoRoot(): File {
    var dir = File(System.getProperty("user.dir")).canonicalFile
    while (dir.parentFile != null && !File(dir, "src/desktop").isDirectory) dir = dir.parentFile
    require(File(dir, "src/desktop").isDirectory) { "cannot locate repository root for TypeScript differential" }
    return dir
}

private val TS_DRIVER = """
import * as p from '__FACADE_URL__';
import { readFileSync } from 'node:fs';
const sort = (x) => Array.isArray(x) ? x.map(sort) : (x && typeof x === 'object' ? Object.fromEntries(Object.keys(x).sort().map(k => [k, sort(x[k])])) : x);
const input = JSON.parse(readFileSync(0, 'utf8'));
const out = input.map(i => {
  const op = i.op || 'compile';
  if (typeof p[op] !== 'function') throw new Error('missing compiler export: ' + op);
  const args = op === 'compile' ? [i.csp, i.render_cell, i.viewport, i.settings] : i.args;
  return sort(p[op](...args));
});
process.stdout.write(JSON.stringify(out));
""".trimIndent()

private fun compileCase(i: Int): CompileInput {
    val cell = cells[i % cells.size]
    val topology = if (i % 2 == 0) ",\"visual_topology\":{\"nodes\":[{\"id\":\"a\",\"status\":\"CRITICAL\",\"criticality_weight\":0.9,\"epistemic_type\":\"DIRECT_EXTRACTION\",\"provenance_span_ids\":[]}],\"edges\":[],\"topology_kind\":\"CAUSAL_DAG\"}" else ""
    return CompileInput(baseCsp(topology, i % 3 == 0), cell, viewport(i), settings(i % 2 == 0))
}

private val cells = listOf("KINETIC_MOBILE", "KINETIC_DESKTOP", "GLANCEABLE_MOBILE", "GLANCEABLE_DESKTOP", "DEEP_AUDIT_MOBILE", "DEEP_AUDIT_DESKTOP")
private fun readFixtures(): List<Pair<CompileInput, String>> {
    val dir = repoRoot().resolve("tests/properties/android/25.3/fixtures/render")
    val files = dir.listFiles { file -> file.extension == "json" }?.sortedBy { it.name } ?:
        error("locked render fixture directory is missing: $dir")
    require(files.isNotEmpty()) { "locked render fixture directory is empty" }
    return files.map { file ->
        val root = jsonMap(D4Reflection.parse(file.readText()))
        val input = jsonMap(root["input"])
        val expected = D4Reflection.canonical(root["expected_plan"])
        CompileInput(
            D4Reflection.canonical(input["csp"]),
            input["render_cell"] as String,
            D4Reflection.canonical(input["viewport"]),
            D4Reflection.canonical(input["settings"]),
        ) to expected
    }
}

private fun viewport(i: Int): String = "{\"widthPx\":${800 + i},\"heightPx\":${600 + i},\"density\":1.0}"
private fun settings(allow: Boolean): String = "{\"allowedSurfaces\":[${if (allow) "\"TAP\"" else ""}]}"
private fun quote(s: String): String = "\"${s.replace("\\", "\\\\").replace("\"", "\\\"")}\""

private fun baseCsp(topology: String, proposal: Boolean): String =
    "{\"csp_version\":\"1.0.0\",\"message_id\":\"00000000-0000-4000-8000-000000000001\",\"epistemic_summary\":{\"dominant_derivation\":\"DIRECT_EXTRACTION\",\"has_unresolved_conflict\":false,\"earcon_cue\":\"CHIME_VERIFIED\"},\"spoken_projection\":{\"bluf_headline\":\"A verified result with clear provenance\",\"voice_options_prompt\":\"What next?\",\"grammar_triggers\":[]},\"provenance_ledger\":[{\"span_id\":\"s1\",\"source_title\":\"Source\",\"byte_start\":0,\"byte_end\":6,\"text\":\"source\"}],\"audit_claims\":[],\"comparative_matrix\":{\"entities\":[],\"attributes\":[]}$topology${if (proposal) ",\"hitl_proposal\":{\"target_resource\":\"r\",\"target_scope\":\"s\",\"state_before\":\"a\",\"state_after\":\"b\",\"human_rationale\":\"because\"}" else ""}}"

private fun auxiliaryCases(): List<CompileInput> {
    val graph = "{\"nodes\":[{\"id\":\"a\",\"status\":\"CONFLICT\",\"criticality_weight\":1.0,\"epistemic_type\":\"CONFLICT_DETECTED\",\"provenance_span_ids\":[]}],\"edges\":[],\"topology_kind\":\"CAUSAL_DAG\"}"
    val checked = "[{\"id\":\"a\",\"rect\":{\"x\":{\"start\":10,\"end\":90},\"y\":{\"start\":500,\"end\":600}},\"status\":\"CONFLICT\",\"criticality_weight\":1.0,\"epistemic_type\":\"CONFLICT_DETECTED\"}]"
    val overlays = "[{\"rect\":{\"x\":{\"start\":0,\"end\":400},\"y\":{\"start\":500,\"end\":800}},\"anchor\":\"BOTTOM\"}]"
    val vp = "{\"widthPx\":400,\"heightPx\":800,\"density\":1.0}"
    val targets = "[{\"id\":\"approve\",\"rect\":{\"x\":{\"start\":0,\"end\":40},\"y\":{\"start\":0,\"end\":40}}}]"
    return listOf(
        CompileInput("{}", "", "{}", "", "prune", listOf(graph, quote("MOBILE_PORTRAIT_TOUCH"))),
        CompileInput("{}", "", "{}", "", "resolveCamera", listOf(checked, overlays, vp, "8")),
        CompileInput("{}", "", "{}", "", "placeTapTargets", listOf(targets, vp)),
        CompileInput("{}", "", "{}", "", "activeSurfaces", listOf(quote("DEEP_AUDIT_MOBILE"))),
        CompileInput("{}", "", "{}", "", "activeSurfaces", listOf(quote("KINETIC_DESKTOP"))),
        CompileInput("{}", "", "{}", "", "statusColour", listOf(quote("DIRECT_EXTRACTION"))),
        CompileInput("{}", "", "{}", "", "statusColour", listOf(quote("CONFLICT_DETECTED"))),
        CompileInput("{}", "", "{}", "", "statusColour", listOf("null")),
    )
}
