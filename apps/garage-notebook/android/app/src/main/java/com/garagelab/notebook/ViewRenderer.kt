package com.garagelab.notebook

import android.content.Context
import android.graphics.Typeface
import android.view.View
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TableLayout
import android.widget.TableRow
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/**
 * Draws a view document the server sends: a tree of components (stack, section, timeline, table,
 * graph, metric_tiles) and the data each one is bound to. It knows shapes of data, not what the data
 * means. A component or shape it does not know is shown as plain text instead of failing.
 */
object ViewRenderer {
    private const val OK = 0xFF5FCB8A.toInt()
    private const val WARN = 0xFFFFB454.toInt()
    private const val FAIL = 0xFFFF7B72.toInt()
    private const val MUTED = 0xFFA39A8E.toInt()

    /** Builds the views for ``document``, or null if it is not a document this renderer can read. */
    fun render(context: Context, document: JSONObject?): View? {
        val root = document?.optJSONObject("spec")?.optJSONObject("root") ?: return null
        val data = document.optJSONObject("data") ?: JSONObject()
        return node(context, root, data)
    }

    private fun node(context: Context, node: JSONObject, data: JSONObject): View {
        val kind = node.optString("kind")
        val title = node.optString("title")
        val column = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 8, 0, 8)
        }
        if (title.isNotBlank()) column.addView(heading(context, title))

        val children = node.optJSONArray("children")
        if (children != null && children.length() > 0) {
            for (i in 0 until children.length()) {
                column.addView(node(context, children.getJSONObject(i), data))
            }
            return column
        }

        val bind = node.optString("bind")
        val entry = if (bind.isBlank() || data.isNull(bind)) null else data.optJSONObject(bind)
        val value = entry?.optJSONObject("value")
        if (value == null) {
            if (bind.isNotBlank()) column.addView(plain(context, "Nothing to show.", MUTED))
            return column
        }
        val props = node.optJSONObject("props")
        when (kind) {
            "metric_tiles" -> column.addView(tiles(context, value.optJSONArray("tiles")))
            "timeline" -> column.addView(timeline(context, value.optJSONArray("items"), props?.optInt("max_items", 200) ?: 200))
            "table" -> column.addView(table(context, value, props?.optInt("max_rows", 200) ?: 200))
            "graph" -> column.addView(chain(context, value))
            "item_list" -> column.addView(bullets(context, value.optJSONArray("items")))
            "text" -> column.addView(plain(context, value.optString("markdown"), null))
            else -> column.addView(byShape(context, entry.optString("shape"), value))
        }
        return column
    }

    private fun byShape(context: Context, shape: String, value: JSONObject): View = when (shape) {
        "metrics" -> tiles(context, value.optJSONArray("tiles"))
        "timeline" -> timeline(context, value.optJSONArray("items"), 200)
        "table" -> table(context, value, 200)
        "graph" -> chain(context, value)
        "list" -> bullets(context, value.optJSONArray("items"))
        else -> plain(context, value.toString(), MUTED)
    }

    private fun heading(context: Context, text: String) = TextView(context).apply {
        this.text = text
        textSize = 16f
        setTypeface(typeface, Typeface.BOLD)
        setPadding(0, 12, 0, 4)
    }

    private fun plain(context: Context, text: String, color: Int?) = TextView(context).apply {
        this.text = text
        textSize = 14f
        if (color != null) setTextColor(color)
    }

    private fun statusColor(status: String?): Int? = when (status) {
        "ok" -> OK
        "warn" -> WARN
        "fail" -> FAIL
        else -> null
    }

    private fun statusWord(status: String?): String = when (status) {
        "ok" -> "ok"
        "warn" -> "check"
        "fail" -> "problem"
        else -> ""
    }

    private fun tiles(context: Context, tiles: JSONArray?): View {
        val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        for (i in 0 until (tiles?.length() ?: 0)) {
            val tile = tiles!!.getJSONObject(i)
            val unit = tile.optString("unit")
            val cell = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(0, 4, 32, 4)
            }
            val number = TextView(context).apply {
                text = (tile.opt("value")?.toString() ?: "") + if (unit.isNotBlank()) " $unit" else ""
                textSize = 22f
                setTypeface(typeface, Typeface.BOLD)
                statusColor(tile.optString("status"))?.let { setTextColor(it) }
            }
            val label = TextView(context).apply {
                text = tile.optString("label")
                textSize = 12f
                setTextColor(MUTED)
            }
            cell.addView(number)
            cell.addView(label)
            row.addView(cell)
        }
        return HorizontalScrollView(context).apply { addView(row) }
    }

    private fun timeline(context: Context, items: JSONArray?, limit: Int): View {
        val column = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        val count = minOf(items?.length() ?: 0, limit)
        if (count == 0) column.addView(plain(context, "No runs yet.", MUTED))
        for (i in 0 until count) {
            val item = items!!.getJSONObject(i)
            val flagged = item.optString("kind") == "conflict"
            column.addView(TextView(context).apply {
                text = (if (flagged) "! " else "  ") + item.optString("text")
                textSize = 14f
                setPadding(0, 6, 0, 6)
                if (flagged) {
                    setTextColor(WARN)
                    contentDescription = "Needs a look. " + item.optString("text")
                }
            })
        }
        return column
    }

    private fun table(context: Context, value: JSONObject, limit: Int): View {
        val columns = value.optJSONArray("columns") ?: JSONArray()
        val rows = value.optJSONArray("rows") ?: JSONArray()
        val grid = TableLayout(context).apply { isShrinkAllColumns = false }
        val header = TableRow(context)
        for (c in 0 until columns.length()) {
            header.addView(cell(context, columns.getJSONObject(c).optString("label"), bold = true))
        }
        grid.addView(header)
        for (r in 0 until minOf(rows.length(), limit)) {
            val cells = rows.getJSONObject(r).optJSONObject("cells") ?: JSONObject()
            val line = TableRow(context)
            for (c in 0 until columns.length()) {
                val column = columns.getJSONObject(c)
                val raw = cells.opt(column.optString("key"))
                val text = when {
                    raw == null || raw == JSONObject.NULL -> ""
                    column.optString("type") == "status" -> statusWord(raw.toString())
                    raw is Double -> if (raw % 1.0 == 0.0) raw.toLong().toString() else "%+.2f".format(raw).trimStart('+')
                    else -> raw.toString()
                }
                val color = if (column.optString("type") == "status") statusColor(raw?.toString()) else null
                line.addView(cell(context, text, color = color))
            }
            grid.addView(line)
        }
        return HorizontalScrollView(context).apply { addView(grid) }
    }

    private fun cell(context: Context, text: String, bold: Boolean = false, color: Int? = null) =
        TextView(context).apply {
            this.text = text
            textSize = 13f
            maxWidth = 640
            setPadding(8, 4, 16, 4)
            if (bold) setTypeface(typeface, Typeface.BOLD)
            if (color != null) setTextColor(color)
        }

    /** A graph of runs is shown as the chain it is: "Run 1 -> Run 2 -> ...", with a mark on flagged ones. */
    private fun chain(context: Context, value: JSONObject): View {
        val nodes = value.optJSONArray("nodes") ?: JSONArray()
        val labels = (0 until nodes.length()).map { i ->
            val n = nodes.getJSONObject(i)
            n.optString("label") + if (n.optString("status") == "warn") " (!)" else ""
        }
        return HorizontalScrollView(context).apply {
            addView(plain(context, labels.joinToString("  ->  ").ifBlank { "No runs yet." }, null))
        }
    }

    private fun bullets(context: Context, items: JSONArray?): View {
        val column = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        for (i in 0 until (items?.length() ?: 0)) {
            val item = items!!.getJSONObject(i)
            column.addView(plain(context, "- " + item.optString("text"), statusColor(item.optString("status"))))
        }
        return column
    }
}
