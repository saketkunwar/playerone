package com.garagelab.notebook

import android.app.Activity
import android.graphics.Typeface
import android.os.Bundle
import android.view.View
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Landscape screen: the run timeline and a two-run comparison, drawn from the view documents the
 * server sends. A Back button leads to the phone screen (the system back gesture does the same).
 */
class TimelineActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private lateinit var api: ApiClient
    private lateinit var titleView: TextView
    private lateinit var timelineHolder: LinearLayout
    private lateinit var diffHolder: LinearLayout
    private lateinit var spinnerA: Spinner
    private lateinit var spinnerB: Spinner
    private lateinit var compareButton: Button
    private var runNumbers: List<Int> = emptyList()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        api = ApiClient({ Prefs.serverUrl(this) }, { Prefs.profileId(this) }, { Prefs.projectId(this) })
        setContentView(buildLayout())
        loadRuns()
    }

    private fun buildLayout(): View {
        val back = Button(this).apply {
            text = "< Back"
            contentDescription = "Back to the narration screen"
            minimumHeight = 120
            setOnClickListener { finish() }
        }
        val refresh = Button(this).apply {
            text = "Refresh"
            setOnClickListener { loadRuns() }
        }
        titleView = TextView(this).apply {
            textSize = 18f
            setTypeface(typeface, Typeface.BOLD)
            setPadding(24, 0, 24, 0)
            text = "Timeline - ${Prefs.projectName(this@TimelineActivity).ifBlank { displayName(Prefs.profileId(this@TimelineActivity)) }}"
        }
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            addView(back)
            addView(titleView, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(refresh)
        }

        timelineHolder = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val left = ScrollView(this).apply { addView(timelineHolder) }

        spinnerA = Spinner(this)
        spinnerB = Spinner(this)
        compareButton = Button(this).apply { text = "Compare"; setOnClickListener { compareRuns() } }
        val seed = Button(this).apply { text = "Load demo runs"; setOnClickListener { seedDemo() } }
        diffHolder = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val right = ScrollView(this).apply {
            addView(LinearLayout(this@TimelineActivity).apply {
                orientation = LinearLayout.VERTICAL
                listOf(spinnerA, spinnerB, compareButton, seed, diffHolder).forEach { addView(it) }
            })
        }

        val panes = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(left, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1f))
            addView(right, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1f))
        }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 16, 24, 16)
            addView(bar)
            addView(panes, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        }
    }

    /** "woodworking" is shown as "Woodworking". */
    private fun displayName(id: String): String = id.replace('_', ' ').replaceFirstChar { it.uppercase() }

    private fun message(holder: LinearLayout, text: String) {
        holder.removeAllViews()
        holder.addView(TextView(this).apply { this.text = text; textSize = 14f })
    }

    private fun loadRuns() {
        message(timelineHolder, "Loading...")
        worker.execute {
            val result = api.getRuns()
            runOnUiThread {
                when (result) {
                    is ApiResult.Unreachable -> message(timelineHolder, UNREACHABLE)
                    is ApiResult.Rejected -> message(timelineHolder, result.spoken)
                    is ApiResult.Ok -> showRuns(result.json)
                }
            }
        }
    }

    private fun showRuns(json: JSONObject) {
        val runs = json.optJSONArray("runs") ?: JSONArray()
        val numbers = (0 until runs.length()).map { runs.getJSONObject(it).optInt("run_number") }
        runNumbers = numbers
        titleView.text = "Timeline - " + json.optString("project_name").ifBlank {
            displayName(json.optString("profile", Prefs.profileId(this)))
        }

        timelineHolder.removeAllViews()
        val drawn = ViewRenderer.render(this, json.optJSONObject("view"))
        if (drawn != null && numbers.isNotEmpty()) timelineHolder.addView(drawn) else timelineHolder.addView(textList(runs))

        val adapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, numbers.map { "Run $it" })
        spinnerA.adapter = adapter
        spinnerB.adapter = adapter
        if (numbers.size > 1) spinnerB.setSelection(1)
        compareButton.isEnabled = numbers.size > 1
    }

    /** The plain list, used when there are no runs or the server sent no view document. */
    private fun textList(runs: JSONArray): View {
        val lines = StringBuilder()
        for (i in 0 until runs.length()) {
            val run = runs.getJSONObject(i)
            val mark = if (run.optBoolean("has_conflict")) "[CHECK]" else "[ok]   "
            lines.append("Run ").append(run.optInt("run_number")).append("  ").append(mark).append("\n    ")
                .append(run.optString("bluf_headline")).append("\n")
        }
        return TextView(this).apply {
            typeface = Typeface.MONOSPACE
            textSize = 14f
            text = if (runs.length() == 0) "No runs yet. Load the demo runs, or record one." else lines.toString()
        }
    }

    private fun compareRuns() {
        if (runNumbers.size < 2) {
            message(diffHolder, "Need at least two runs.")
            return
        }
        val a = runNumbers[spinnerA.selectedItemPosition]
        val b = runNumbers[spinnerB.selectedItemPosition]
        message(diffHolder, "Loading...")
        worker.execute {
            val result = api.getDiff(a, b)
            runOnUiThread {
                when (result) {
                    is ApiResult.Unreachable -> message(diffHolder, UNREACHABLE)
                    is ApiResult.Rejected -> message(diffHolder, result.spoken)
                    is ApiResult.Ok -> showDiff(a, b, result.json)
                }
            }
        }
    }

    private fun showDiff(a: Int, b: Int, json: JSONObject) {
        diffHolder.removeAllViews()
        val drawn = ViewRenderer.render(this, json.optJSONObject("view"))
        if (drawn != null) {
            diffHolder.addView(drawn)
        } else {
            diffHolder.addView(TextView(this).apply {
                typeface = Typeface.MONOSPACE
                textSize = 14f
                text = diffTable(a, b, json.optJSONArray("rows"))
            })
        }
    }

    private fun diffTable(a: Int, b: Int, rows: JSONArray?): String {
        val table = StringBuilder("%-14s %-10s %-10s %s\n".format("", "Run $a", "Run $b", "Change"))
        for (i in 0 until (rows?.length() ?: 0)) {
            val row = rows!!.getJSONObject(i)
            val delta = if (row.isNull("delta")) "" else "%+.2f".format(row.getDouble("delta"))
            table.append(
                "%-14s %-10s %-10s %s\n".format(
                    row.optString("attribute"), row.optString("a", "-"), row.optString("b", "-"), delta,
                ),
            )
        }
        return table.toString()
    }

    private fun seedDemo() {
        worker.execute {
            val result = api.postSeed()
            runOnUiThread {
                if (result is ApiResult.Rejected) message(diffHolder, result.spoken) else loadRuns()
            }
        }
    }

    override fun onDestroy() {
        worker.shutdown()
        super.onDestroy()
    }

    private companion object {
        const val UNREACHABLE = "I can't reach the notebook server. Try again."
    }
}
