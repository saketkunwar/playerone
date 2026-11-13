package capme.properties.`25_3`

import io.kotest.core.spec.style.StringSpec
import io.kotest.matchers.collections.shouldNotBeEmpty
import io.kotest.matchers.shouldBe
import io.kotest.property.Arb
import io.kotest.property.PropTestConfig
import io.kotest.property.arbitrary.int
import io.kotest.property.checkAll
import java.io.File
import java.lang.reflect.Constructor
import java.lang.reflect.Field
import java.lang.reflect.Modifier
import java.lang.reflect.ParameterizedType
import java.lang.reflect.Type
import java.lang.reflect.InvocationTargetException
import java.util.LinkedHashMap
import kotlin.math.max

private const val PROPERTY_SEED = 25320L
private const val NUM_RUNS = 80
private const val COMPILER_CLASS = "com.example.capme.agent.AgentViewCompiler"
private val COMPILE_METHOD_NAMES = setOf("compile", "render", "build")

/**
 * The fixtures are deliberately loaded from the unit-fixture directory rather than copied
 * into this locked harness. This keeps the Kotlin and TypeScript ports on the same inputs.
 */
private fun fixtureFiles(): List<File> {
    // Gradle runs unit tests with the module directory (src/android/app) as working
    // directory, so walk up from user.dir until the shared fixture directory is found.
    var dir: File? = File(System.getProperty("user.dir")).canonicalFile
    var root: File? = null
    while (dir != null && root == null) {
        val candidate = File(dir, "tests/unit/fixtures/agent_view")
        if (candidate.isDirectory) root = candidate
        dir = dir.parentFile
    }
    return root
        ?.listFiles { file -> file.isFile && file.extension == "json" }
        ?.sortedBy { it.name }
        ?: emptyList()
}

private class JsonParser(private val text: String) {
    private var offset = 0

    fun parse(): Any? {
        val value = parseValue()
        skipWhitespace()
        require(offset == text.length) { "Trailing JSON at offset $offset" }
        return value
    }

    private fun parseValue(): Any? {
        skipWhitespace()
        require(offset < text.length) { "Unexpected end of JSON" }
        return when (text[offset]) {
            '{' -> parseObject()
            '[' -> parseArray()
            '"' -> parseString()
            't' -> parseLiteral("true", true)
            'f' -> parseLiteral("false", false)
            'n' -> parseLiteral("null", null)
            else -> parseNumber()
        }
    }

    private fun parseObject(): Map<String, Any?> {
        expect('{')
        val result = LinkedHashMap<String, Any?>()
        skipWhitespace()
        if (consume('}')) return result
        while (true) {
            skipWhitespace()
            val key = parseString()
            skipWhitespace()
            expect(':')
            result[key] = parseValue()
            skipWhitespace()
            if (consume('}')) return result
            expect(',')
        }
    }

    private fun parseArray(): List<Any?> {
        expect('[')
        val result = mutableListOf<Any?>()
        skipWhitespace()
        if (consume(']')) return result
        while (true) {
            result += parseValue()
            skipWhitespace()
            if (consume(']')) return result
            expect(',')
        }
    }

    private fun parseString(): String {
        expect('"')
        val result = StringBuilder()
        while (offset < text.length) {
            val character = text[offset++]
            when (character) {
                '"' -> return result.toString()
                '\\' -> {
                    require(offset < text.length) { "Incomplete JSON escape" }
                    when (val escaped = text[offset++]) {
                        '"', '\\', '/' -> result.append(escaped)
                        'b' -> result.append('\b')
                        'f' -> result.append('\u000c')
                        'n' -> result.append('\n')
                        'r' -> result.append('\r')
                        't' -> result.append('\t')
                        'u' -> {
                            require(offset + 4 <= text.length) { "Incomplete unicode escape" }
                            result.append(text.substring(offset, offset + 4).toInt(16).toChar())
                            offset += 4
                        }
                        else -> error("Unknown JSON escape: $escaped")
                    }
                }
                else -> result.append(character)
            }
        }
        error("Unterminated JSON string")
    }

    private fun parseLiteral(literal: String, value: Any?): Any? {
        require(text.regionMatches(offset, literal, 0, literal.length)) { "Expected $literal" }
        offset += literal.length
        return value
    }

    private fun parseNumber(): Number {
        val start = offset
        if (text[offset] == '-') offset++
        while (offset < text.length && text[offset].isDigit()) offset++
        if (offset < text.length && text[offset] == '.') {
            offset++
            while (offset < text.length && text[offset].isDigit()) offset++
        }
        if (offset < text.length && (text[offset] == 'e' || text[offset] == 'E')) {
            offset++
            if (offset < text.length && (text[offset] == '+' || text[offset] == '-')) offset++
            while (offset < text.length && text[offset].isDigit()) offset++
        }
        val raw = text.substring(start, offset)
        return if (raw.contains('.') || raw.contains('e', true)) raw.toDouble() else raw.toLong()
    }

    private fun skipWhitespace() {
        while (offset < text.length && text[offset].isWhitespace()) offset++
    }

    private fun expect(character: Char) {
        skipWhitespace()
        require(offset < text.length && text[offset] == character) {
            "Expected '$character' at offset $offset"
        }
        offset++
    }

    private fun consume(character: Char): Boolean {
        skipWhitespace()
        if (offset < text.length && text[offset] == character) {
            offset++
            return true
        }
        return false
    }
}

private fun jsonString(value: Any?): String = when (value) {
    null -> "null"
    is String -> buildString {
        append('"')
        value.forEach { character ->
            when (character) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000c' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (character.code < 0x20) {
                    append("\\u%04x".format(character.code))
                } else {
                    append(character)
                }
            }
        }
        append('"')
    }
    is Boolean -> value.toString()
    is Number -> when (value) {
        is Float, is Double -> value.toDouble().toString()
        else -> value.toString()
    }
    is Map<*, *> -> value.entries
        .sortedBy { it.key.toString() }
        .joinToString(prefix = "{", postfix = "}") { (key, item) ->
            jsonString(key.toString()) + ":" + jsonString(item)
        }
    is Iterable<*> -> value.joinToString(prefix = "[", postfix = "]", transform = ::jsonString)
    is Array<*> -> value.joinToString(prefix = "[", postfix = "]", transform = ::jsonString)
    else -> jsonString(reflectObject(value))
}

private fun reflectObject(value: Any): Map<String, Any?> {
    if (value.javaClass.isEnum) return mapOf("value" to (value as Enum<*>).name)
    val result = LinkedHashMap<String, Any?>()
    allInstanceFields(value.javaClass).forEach { field ->
        field.isAccessible = true
        result[field.name] = field.get(value)
    }
    if (result.isNotEmpty()) return result

    value.javaClass.methods
        .filter { method ->
            method.parameterCount == 0 &&
                method.name.startsWith("get") &&
                method.name != "getClass"
        }
        .sortedBy { it.name }
        .forEach { method ->
            val name = method.name.removePrefix("get").replaceFirstChar { it.lowercase() }
            result[name] = method.invoke(value)
        }
    return result
}

private fun allInstanceFields(type: Class<*>): List<Field> {
    val fields = mutableListOf<Field>()
    var current: Class<*>? = type
    while (current != null && current != Any::class.java) {
        fields += current.declaredFields.filter {
            !Modifier.isStatic(it.modifiers) && !it.isSynthetic
        }
        current = current.superclass
    }
    return fields
}

private class CompilerBridge {
    private val compilerClass = Class.forName(COMPILER_CLASS)
    private val receiver: Any?
    private val compileMethod = compilerClass.methods
        .filter { it.name in COMPILE_METHOD_NAMES && it.parameterCount == 1 }
        .sortedBy { it.name }
        .firstOrNull()
        ?: error("$COMPILER_CLASS must expose a one-argument compile/render/build method")

    init {
        receiver = if (Modifier.isStatic(compileMethod.modifiers)) {
            null
        } else {
            compilerClass.fields.firstOrNull { it.name == "INSTANCE" }?.get(null)
                ?: compilerClass.constructors.firstOrNull { it.parameterCount == 0 }
                    ?.newInstance()
                ?: error("$COMPILER_CLASS must be an object or have a no-argument constructor")
        }
    }

    fun compile(input: Map<String, Any?>, source: String): Any? {
        val argument = adapt(input, source, compileMethod.genericParameterTypes[0], compileMethod.parameterTypes[0])
        return try {
            compileMethod.invoke(receiver, argument)
        } catch (error: InvocationTargetException) {
            throw AssertionError("AgentViewCompiler rejected a shared fixture", error.targetException)
        }
    }

    private fun adapt(value: Any?, source: String, genericType: Type, target: Class<*>): Any? {
        if (value == null) return null
        if (target == String::class.java) return source
        if (Map::class.java.isAssignableFrom(target) || target == Any::class.java) return value
        if (target.isAssignableFrom(value.javaClass)) return value
        if (target.isEnum) {
            return target.enumConstants.first { (it as Enum<*>).name == value.toString() }
        }
        if (target == Int::class.javaPrimitiveType || target == Int::class.java) {
            return (value as Number).toInt()
        }
        if (target == Long::class.javaPrimitiveType || target == Long::class.java) {
            return (value as Number).toLong()
        }
        if (target == Double::class.javaPrimitiveType || target == Double::class.java) {
            return (value as Number).toDouble()
        }
        if (target == Float::class.javaPrimitiveType || target == Float::class.java) {
            return (value as Number).toFloat()
        }
        if (target == Boolean::class.javaPrimitiveType || target == Boolean::class.java) {
            return value as Boolean
        }
        if (target.isArray && value is List<*>) {
            val array = java.lang.reflect.Array.newInstance(target.componentType, value.size)
            value.forEachIndexed { index, item ->
                java.lang.reflect.Array.set(array, index, adapt(item, source, target.componentType, target.componentType))
            }
            return array
        }
        if (value is List<*> && Collection::class.java.isAssignableFrom(target)) return value
        if (value is Map<*, *>) return constructDataObject(value, source, target)
        return value
    }

    private fun constructDataObject(value: Map<*, *>, source: String, target: Class<*>): Any {
        val constructor = target.declaredConstructors
            .filterIsInstance<Constructor<*>>()
            .maxByOrNull { it.parameterCount }
            ?: error("Cannot construct ${target.name} from a fixture")
        constructor.isAccessible = true
        val fields = allInstanceFields(target)
        val arguments = constructor.parameterTypes.mapIndexed { index, parameterType ->
            val fieldName = fields.getOrNull(index)?.name
            val raw = fieldName?.let { value[it] }
                ?: value.entries.elementAtOrNull(index)?.value
            adapt(raw, source, constructor.genericParameterTypes[index], parameterType)
        }.toTypedArray()
        return constructor.newInstance(*arguments)
    }
}

private fun fixtureInputAndExpected(file: File): Pair<Map<String, Any?>, Any?> {
    val root = JsonParser(file.readText()).parse() as? Map<*, *>
        ?: error("${file.name} must contain a JSON object")
    @Suppress("UNCHECKED_CAST")
    val input = root["input"] as? Map<String, Any?>
        ?: error("${file.name} is missing an object input")
    return input to root["expected_plan"]
}

private fun assertAgentTextLabels(value: Any?) {
    when (value) {
        is Map<*, *> -> {
            val marker = listOf(value["type"], value["kind"], value["block"])
                .filterIsInstance<String>()
                .any { it.replace("_", "").replace(" ", "").equals("agenttext", ignoreCase = true) }
            if (marker) value["label"] shouldBe "Agent says (unverified)"
            value.values.forEach(::assertAgentTextLabels)
        }
        is Iterable<*> -> value.forEach(::assertAgentTextLabels)
        is Array<*> -> value.forEach(::assertAgentTextLabels)
    }
}

class AgentViewCompilerPropertyTest : StringSpec({
    val fixtures = fixtureFiles()

    "Property A20: every shared Agent_View fixture matches and rehydrates identically" {
        fixtures.shouldNotBeEmpty()
        val compiler = CompilerBridge()
        fixtures.forEach { fixture ->
            val (input, expected) = fixtureInputAndExpected(fixture)
            val first = compiler.compile(input, fixture.readText())
            val second = compiler.compile(input, fixture.readText())
            jsonString(first) shouldBe jsonString(expected)
            jsonString(second) shouldBe jsonString(first)
            assertAgentTextLabels(first)
        }
    }

    "Property A20: generated fixture selections remain deterministic" {
        fixtures.shouldNotBeEmpty()
        val compiler = CompilerBridge()
        checkAll(
            PropTestConfig(iterations = max(NUM_RUNS, fixtures.size), seed = PROPERTY_SEED),
            Arb.int(0..fixtures.lastIndex),
        ) { index ->
            val fixture = fixtures[index]
            val (input, _) = fixtureInputAndExpected(fixture)
            val first = jsonString(compiler.compile(input, fixture.readText()))
            val second = jsonString(compiler.compile(input, fixture.readText()))
            first shouldBe second
        }
    }
})
