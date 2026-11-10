package capme.properties.`25_4`

import com.squareup.moshi.JsonAdapter
import com.squareup.moshi.JsonReader
import com.squareup.moshi.Moshi
import com.squareup.moshi.Types
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import okio.Buffer
import java.io.File
import java.lang.reflect.Method
import java.lang.reflect.Modifier
import java.lang.reflect.Type
import java.net.URL
import java.net.URLClassLoader

/** Test-only adapter for the D-4 pure-function boundary.
 *
 * The implementation task intentionally supplies no logic stub.  The harness therefore
 * resolves the public Kotlin functions by their D-4 names and uses Moshi against their
 * declared parameter types.  This keeps the locked tests independent of incidental data
 * class names while still invoking the actual compiler, pruner, and viewport functions.
 */
internal object D4Reflection {
    private val moshi = Moshi.Builder().add(KotlinJsonAdapterFactory()).build()

    fun invoke(packagePart: String, name: String, arguments: List<String>): Any? {
        val method = findMethod(packagePart, name, arguments.size)
        val values = arguments.mapIndexed { i, json ->
            val adapter = moshi.adapter<Any>(method.genericParameterTypes[i])
            adapter.fromJson(json) ?: error("null argument $i for $packagePart.$name")
        }.toTypedArray()
        val receiver = if (Modifier.isStatic(method.modifiers)) null else {
            method.declaringClass.getDeclaredField("INSTANCE").get(null)
        }
        return method.invoke(receiver, *values)
    }

    fun invokeNullable(packagePart: String, name: String, arguments: List<String>): Any? {
        val method = findMethod(packagePart, name, arguments.size)
        val values = arguments.mapIndexed { i, json ->
            if (json == "null") null else moshi.adapter<Any>(method.genericParameterTypes[i]).fromJson(json)
        }.toTypedArray()
        val receiver = if (Modifier.isStatic(method.modifiers)) null else {
            method.declaringClass.getDeclaredField("INSTANCE").get(null)
        }
        return method.invoke(receiver, *values)
    }

    fun output(value: Any?): Any? {
        if (value == null) return null
        val adapter: JsonAdapter<Any> = moshi.adapter(value.javaClass)
        return parse(adapter.toJson(value))
    }

    fun parse(json: String): Any? = readAny(JsonReader.of(Buffer().writeUtf8(json)))

    fun canonical(value: Any?): String = when (value) {
        null -> "null"
        is Map<*, *> -> value.entries.sortedBy { it.key.toString() }
            .joinToString(prefix = "{", postfix = "}") {
                quote(it.key.toString()) + ":" + canonical(it.value)
            }
        is List<*> -> value.joinToString(prefix = "[", postfix = "]", transform = ::canonical)
        is String -> quote(value)
        is Boolean -> value.toString()
        is Number -> {
            val d = value.toDouble()
            if (d.isFinite() && d == d.toLong().toDouble()) d.toLong().toString() else d.toString()
        }
        else -> quote(value.toString())
    }

    private fun quote(s: String): String = buildString {
        append('"')
        s.forEach { c ->
            when (c) {
                '\\' -> append("\\\\")
                '"' -> append("\\\"")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (c.code < 0x20) append("\\u%04x".format(c.code)) else append(c)
            }
        }
        append('"')
    }

    private fun readAny(r: JsonReader): Any? = when (r.peek()) {
        JsonReader.Token.NULL -> { r.nextNull<Any>(); null }
        JsonReader.Token.BOOLEAN -> r.nextBoolean()
        JsonReader.Token.STRING -> r.nextString()
        JsonReader.Token.NUMBER -> r.nextString().toDouble()
        JsonReader.Token.BEGIN_ARRAY -> buildList {
            r.beginArray(); while (r.hasNext()) add(readAny(r)); r.endArray()
        }
        JsonReader.Token.BEGIN_OBJECT -> buildMap {
            r.beginObject(); while (r.hasNext()) put(r.nextName(), readAny(r)); r.endObject()
        }
        else -> error("unexpected JSON token ${r.peek()}")
    }

    private fun findMethod(packagePart: String, name: String, arity: Int): Method {
        val candidates = classes(packagePart).flatMap { it.declaredMethods.asIterable() }
            .filter { it.name == name && it.parameterCount == arity && !it.isSynthetic }
        return candidates.firstOrNull() ?: error("D-4 function $packagePart.$name/$arity is missing")
    }

    private fun classes(packagePart: String): List<Class<*>> {
        val pkg = "com.example.capme.$packagePart"
        val path = pkg.replace('.', '/')
        val loader = Thread.currentThread().contextClassLoader
        val names = linkedSetOf<String>()
        loader.getResources(path).toList().forEach { url ->
            if (url.protocol == "file") File(url.toURI()).listFiles()?.forEach { f ->
                if (f.name.endsWith(".class")) names += "$pkg.${f.name.removeSuffix(".class")}"
            }
        }
        // Kotlin top-level declarations use these stable file-facade names when the
        // implementation keeps one public function per component package.
        names += "$pkg.${packagePart.replaceFirstChar { it.uppercase() }}Kt"
        return names.mapNotNull { runCatching { Class.forName(it, true, loader) }.getOrNull() }
    }
}

internal fun jsonMap(value: Any?): Map<String, Any?> = value as? Map<String, Any?>
    ?: error("expected JSON object, got $value")

internal fun jsonList(value: Any?): List<Any?> = value as? List<Any?>
    ?: error("expected JSON array, got $value")
