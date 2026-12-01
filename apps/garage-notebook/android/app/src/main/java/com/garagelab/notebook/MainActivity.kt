package com.garagelab.notebook

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Phone screen: a project picker with a New project button, one record button, the last headline and
 * answer, and follow-up buttons from the server.
 */
class MainActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private lateinit var api: ApiClient
    private lateinit var speaker: Speaker
    private var recognizer: SpeechRecognizer? = null

    private lateinit var projectSpinner: Spinner
    private var projectIds: List<String> = emptyList()
    private var projectNames: List<String> = emptyList()
    private var applyingProjects = false

    /** The kinds of project the server offers, for the New project dialog. */
    private var kindIds: List<String> = emptyList()
    private var kindLabels: List<String> = emptyList()

    private lateinit var serverField: EditText
    private lateinit var typedField: EditText
    private lateinit var headlineView: TextView
    private lateinit var replyCard: LinearLayout
    private lateinit var saidView: TextView
    private lateinit var saidCard: LinearLayout
    private lateinit var recordButton: Button
    private var micState = Ui.Mic.IDLE
    private lateinit var statusView: TextView
    private lateinit var followUps: LinearLayout

    private var currentRun: Int? = null
    private var pendingClarifyRun: Int? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        api = ApiClient({ serverField.text.toString() }, { Prefs.profileId(this) }, { Prefs.projectId(this) })
        speaker = Speaker(this)
        setContentView(buildLayout())
        val saved = Prefs.projectId(this)
        if (saved.isNotEmpty()) showProjects(listOf(saved), listOf(Prefs.projectName(this).ifBlank { saved }))
    }

    override fun onResume() {
        super.onResume()
        loadKinds()
        loadProjects()
    }

    /** "woodworking" is shown as "Woodworking". */
    private fun displayName(id: String): String = id.replace('_', ' ').replaceFirstChar { it.uppercase() }

    /** Asks the server which kinds of project it understands, for the New project dialog. */
    private fun loadKinds() {
        worker.execute {
            val result = api.getProfiles()
            runOnUiThread {
                if (result !is ApiResult.Ok) return@runOnUiThread
                val list = result.json.optJSONArray("profiles") ?: return@runOnUiThread
                kindIds = (0 until list.length()).map { list.getJSONObject(it).optString("id") }
                kindLabels = (0 until list.length()).map { list.getJSONObject(it).optString("name").ifBlank { kindIds[it] } }
            }
        }
    }

    /** Asks the server for the projects. Without an answer the saved one stays. */
    private fun loadProjects(select: String? = null) {
        worker.execute {
            val result = api.getProjects()
            runOnUiThread {
                if (result !is ApiResult.Ok) return@runOnUiThread
                val list = result.json.optJSONArray("projects") ?: return@runOnUiThread
                val ids = (0 until list.length()).map { list.getJSONObject(it).optString("id") }
                val names = (0 until list.length()).map { list.getJSONObject(it).optString("name").ifBlank { ids[it] } }
                showProjects(ids, names, select)
            }
        }
    }

    private fun showProjects(ids: List<String>, names: List<String>, select: String? = null) {
        projectIds = ids
        projectNames = names
        applyingProjects = true
        projectSpinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, names)
        val wanted = select ?: Prefs.projectId(this)
        val index = ids.indexOf(wanted)
        when {
            index >= 0 -> projectSpinner.setSelection(index)
            ids.isNotEmpty() -> projectSpinner.setSelection(ids.size - 1)
        }
        applyingProjects = false
        if (ids.isEmpty()) {
            statusView.text = "No project yet. Tap New project to start one."
        } else {
            val chosen = projectSpinner.selectedItemPosition
            if (chosen in ids.indices && ids[chosen] != Prefs.projectId(this)) Prefs.saveProject(this, ids[chosen], names[chosen])
        }
    }

    private fun chooseProject(position: Int) {
        if (applyingProjects || position !in projectIds.indices) return
        if (projectIds[position] == Prefs.projectId(this)) return
        Prefs.saveProject(this, projectIds[position], projectNames[position])
        // A different project has its own runs, so nothing in progress carries over.
        currentRun = null
        pendingClarifyRun = null
        followUps.removeAllViews()
        clearConversation()
        statusView.text = "Now narrating: ${projectNames[position]}."
    }

    /** A dialog for a name and a kind of project. The server makes the project and sends its id back. */
    private fun newProjectDialog() {
        if (kindIds.isEmpty()) {
            show("I cannot reach the notebook server to list the kinds of project.")
            loadKinds()
            return
        }
        val name = EditText(this).apply { hint = "Name, for example Indian club"; setSingleLine() }
        val kind = Spinner(this).apply {
            adapter = ArrayAdapter(this@MainActivity, android.R.layout.simple_spinner_dropdown_item, kindLabels)
            val saved = kindIds.indexOf(Prefs.profileId(this@MainActivity))
            if (saved >= 0) setSelection(saved)
        }
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 24, 48, 0)
            addView(name)
            addView(TextView(this@MainActivity).apply { text = "Kind of project"; textSize = 14f })
            addView(kind)
        }
        AlertDialog.Builder(this)
            .setTitle("New project")
            .setView(form)
            .setPositiveButton("Start") { _, _ -> createProject(name.text.toString().trim(), kindIds[kind.selectedItemPosition]) }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun createProject(name: String, kind: String) {
        if (name.isEmpty()) {
            show("Give the project a name.")
            return
        }
        Prefs.saveServerUrl(this, serverField.text.toString())
        worker.execute {
            val result = api.postProject(name, kind)
            runOnUiThread {
                when (result) {
                    is ApiResult.Unreachable -> show(UNREACHABLE)
                    is ApiResult.Rejected -> show(result.spoken)
                    is ApiResult.Ok -> {
                        val id = result.json.optString("id")
                        Prefs.saveProfileId(this, kind)
                        Prefs.saveProject(this, id, result.json.optString("name").ifBlank { name })
                        currentRun = null
                        pendingClarifyRun = null
                        followUps.removeAllViews()
                        clearConversation()
                        statusView.text = "Started project: $name."
                        loadProjects(id)
                    }
                }
            }
        }
    }

    private fun buildLayout(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val side = Ui.dp(this@MainActivity, 20)
            setPadding(side, Ui.dp(this@MainActivity, 36), side, Ui.dp(this@MainActivity, 28))
        }
        val title = TextView(this).apply {
            text = "Garage Lab Notebook"
            textSize = 24f
            typeface = android.graphics.Typeface.DEFAULT_BOLD
            setTextColor(Ui.color(this@MainActivity, R.color.text))
        }
        serverField = EditText(this).apply {
            setText(Prefs.serverUrl(this@MainActivity))
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setSingleLine()
        }
        Ui.input(this, serverField, "Notebook server address")
        serverField.visibility = View.GONE
        projectSpinner = Spinner(this).apply {
            contentDescription = "Project"
            onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) =
                    chooseProject(position)

                override fun onNothingSelected(parent: AdapterView<*>?) = Unit
            }
        }
        val projectCard = Ui.card(this).apply {
            addView(Ui.sectionLabel(this@MainActivity, "Project"))
            addView(projectSpinner)
            addView(Ui.pill(this@MainActivity, "New project") { newProjectDialog() }, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = Ui.dp(this@MainActivity, 8) })
        }
        recordButton = Button(this).apply {
            isAllCaps = false
            textSize = 18f
            typeface = android.graphics.Typeface.DEFAULT_BOLD
            stateListAnimator = null
            contentDescription = "Record narration"
            setOnClickListener { onMicTapped() }
        }
        setMic(Ui.Mic.IDLE)
        typedField = EditText(this)
        Ui.input(this, typedField, "Or type what you want to say")
        val send = Ui.pill(this, "Send", filled = true) { handleText(typedField.text.toString()) }
        val typedRow = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(typedField, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(send, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { marginStart = Ui.dp(this@MainActivity, 8) })
        }
        saidView = Ui.body(this, 15f, muted = true).apply { typeface = android.graphics.Typeface.create(typeface, android.graphics.Typeface.ITALIC) }
        saidCard = Ui.card(this).apply {
            visibility = View.GONE
            addView(Ui.sectionLabel(this@MainActivity, "You said"))
            addView(saidView)
        }
        headlineView = Ui.body(this, 18f)
        replyCard = Ui.card(this, raised = true).apply {
            visibility = View.GONE
            addView(Ui.sectionLabel(this@MainActivity, "Notebook"))
            addView(headlineView)
        }
        statusView = Ui.body(this, 14f, muted = true)
        followUps = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val timeline = Ui.pill(this, "Timeline and diff") {
            Prefs.saveServerUrl(this@MainActivity, serverField.text.toString())
            startActivity(Intent(this@MainActivity, TimelineActivity::class.java))
        }
        val serverToggle = Ui.pill(this, "Server address") {
            serverField.visibility = if (serverField.visibility == View.GONE) View.VISIBLE else View.GONE
        }
        val gap = { Ui.gap(this, 12) }
        listOf(
            title, gap(), projectCard, gap(),
            Ui.centered(this, recordButton, 168, 168), gap(), typedRow, gap(),
            saidCard, gap(), replyCard, gap(), statusView, gap(), followUps, gap(),
            timeline, gap(), serverToggle, gap(), serverField,
        ).forEach { root.addView(it) }
        return ScrollView(this).apply {
            setBackgroundColor(Ui.color(this@MainActivity, R.color.bg))
            isFillViewport = true
            addView(root)
        }
    }

    private fun setMic(state: Ui.Mic) {
        micState = state
        Ui.styleMic(this, recordButton, state)
    }

    /** Tapping while listening stops the recording; tapping while idle starts it. */
    private fun onMicTapped() {
        if (micState == Ui.Mic.LISTENING) recognizer?.stopListening() else startListening()
    }

    // ---- Voice input ----

    private fun startListening() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQUEST_AUDIO)
            return
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            show("Speech recognition is not available on this phone. Type the narration instead.")
            return
        }
        speaker.stop()
        recognizer?.destroy()
        recognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
            setRecognitionListener(object : RecognitionListener {
                override fun onResults(results: Bundle?) {
                    val heard = results
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                    if (heard.isNullOrBlank()) {
                        setMic(Ui.Mic.IDLE)
                        show("I did not hear anything.")
                    } else {
                        handleText(heard)
                    }
                }

                override fun onError(error: Int) {
                    setMic(Ui.Mic.IDLE)
                    show("I did not hear anything. Try again.")
                }

                override fun onReadyForSpeech(params: Bundle?) {
                    setMic(Ui.Mic.LISTENING)
                    show("Listening...")
                }
                override fun onBeginningOfSpeech() = Unit
                override fun onRmsChanged(rmsdB: Float) = Unit
                override fun onBufferReceived(buffer: ByteArray?) = Unit
                override fun onEndOfSpeech() = Unit
                override fun onPartialResults(partialResults: Bundle?) = Unit
                override fun onEvent(eventType: Int, params: Bundle?) = Unit
            })
            startListening(
                Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).putExtra(
                    RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM,
                ),
            )
        }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code == REQUEST_AUDIO && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            startListening()
        } else if (code == REQUEST_AUDIO) {
            show("Microphone permission is needed to record. You can still type.")
        }
    }

    // ---- Calls to the server ----

    private fun handleText(text: String) {
        if (text.isBlank()) return
        if (Prefs.projectId(this).isEmpty()) {
            show("Pick or start a project first.")
            return
        }
        Prefs.saveServerUrl(this, serverField.text.toString())
        val clarifyRun = pendingClarifyRun
        show("Sending...")
        saidView.text = text
        saidCard.visibility = View.VISIBLE
        setMic(Ui.Mic.THINKING)
        worker.execute {
            val result = if (clarifyRun != null) api.postClarify(clarifyRun, text) else api.postNarration(text)
            runOnUiThread { onNarrationResult(result, clarifyRun) }
        }
    }

    private fun showReply(text: String) {
        headlineView.text = text
        replyCard.visibility = if (text.isBlank()) View.GONE else View.VISIBLE
    }

    private fun clearConversation() {
        headlineView.text = ""
        replyCard.visibility = View.GONE
        saidCard.visibility = View.GONE
    }

    private fun onNarrationResult(result: ApiResult, clarifyRun: Int?) {
        setMic(Ui.Mic.IDLE)
        when (result) {
            is ApiResult.Unreachable -> show(UNREACHABLE)
            is ApiResult.Rejected -> show(result.spoken)
            is ApiResult.Ok -> if (clarifyRun != null) showClarification(result.json) else showEntry(result.json)
        }
    }

    private fun showEntry(json: JSONObject) {
        val isAnswer = json.optString("kind") == "answer"
        // A question-only narration stores no run, so there is no run to ask about or compare with.
        if (!isAnswer) currentRun = json.optInt("run_number")
        val headline = json.textOrEmpty("bluf_headline")
        val answers = spokenAnswers(json)
        // The screen shows each answer in full; the voice says the short spoken form.
        val fullAnswers = answerField(json, "full")
        showReply(
            if (isAnswer) {
                fullAnswers.ifEmpty { listOf(headline) }.joinToString("\n\n")
            } else if (fullAnswers.isEmpty()) headline else headline + "\n\n" + fullAnswers.joinToString("\n\n"),
        )
        statusView.text = if (isAnswer) "Project: ${Prefs.projectName(this)}" else json.textOrEmpty("voice_options")
        if (!isAnswer) {
            speaker.earcon(json.textOrEmpty("earcon"))
            speaker.speak(headline)
        } else {
            speaker.speak(headline)
        }
        if (!isAnswer) answers.forEach { speaker.speak(it) }

        val question = json.textOrEmpty("clarifying_question")
        pendingClarifyRun = if (question.isNotBlank() && !isAnswer) currentRun else null
        if (question.isNotBlank() && !isAnswer) {
            speaker.speak(question)
            statusView.text = question
        }

        followUps.removeAllViews()
        val pieces = answerPieces(json)
        if (pieces.isNotEmpty()) {
            followUps.addView(
                Button(this).apply {
                    text = "Read it"
                    setOnClickListener {
                        speaker.stop()
                        pieces.forEach { speaker.speak(it) }
                    }
                },
            )
        }
        val triggers = json.optJSONArray("grammar_triggers")
        for (i in 0 until (triggers?.length() ?: 0)) {
            val trigger = triggers!!.getJSONObject(i)
            followUps.addView(
                Button(this).apply {
                    text = trigger.optString("phrase")
                    setOnClickListener { runFollowUp(trigger.optString("mapped_action_id")) }
                },
            )
        }
    }

    /** The server's spoken form of each answer, which already says whether it is from the notebook or general advice. */
    private fun spokenAnswers(json: JSONObject): List<String> = answerField(json, "spoken")

    /** One text field of every answer; an older server without "full" falls back to the spoken form. */
    private fun answerField(json: JSONObject, field: String): List<String> {
        val list = json.optJSONArray("answers") ?: return emptyList()
        return (0 until list.length()).map {
            val item = list.getJSONObject(it)
            item.textOrEmpty(field).ifBlank { item.textOrEmpty("spoken") }
        }.filter { it.isNotBlank() }
    }

    /** The whole answers in pieces that end at sentence boundaries, for the "Read it" button. */
    private fun answerPieces(json: JSONObject): List<String> {
        val list = json.optJSONArray("answers") ?: return emptyList()
        val out = mutableListOf<String>()
        for (i in 0 until list.length()) {
            val chunks = list.getJSONObject(i).optJSONArray("chunks") ?: continue
            for (j in 0 until chunks.length()) out.add(chunks.getString(j))
        }
        return out.filter { it.isNotBlank() }
    }

    private fun showClarification(json: JSONObject) {
        pendingClarifyRun = null
        val reference = json.optInt("better_than_run")
        val rows = json.optJSONArray("comparison")
        val text = "Run ${json.optInt("run_number")} compared with run $reference. " + describeRows(rows)
        showReply(text)
        speaker.speak(text)
    }

    private fun runFollowUp(actionId: String) {
        val run = currentRun
        worker.execute {
            val result = when {
                actionId == "causal_trace" -> api.getCausal()
                actionId.startsWith("compare_run_") && run != null ->
                    api.getDiff(actionId.removePrefix("compare_run_").toIntOrNull() ?: run, run)
                else -> null
            }
            runOnUiThread {
                when {
                    actionId == "rerun_single" -> {
                        show("Say the one change you want to rerun.")
                        speaker.speak("Say the one change you want to rerun.")
                    }
                    result == null -> show("I cannot do that yet.")
                    result is ApiResult.Unreachable -> show(UNREACHABLE)
                    result is ApiResult.Rejected -> show(result.spoken)
                    result is ApiResult.Ok -> {
                        val text = result.json.textOrEmpty("answer").ifBlank {
                            describeRows(result.json.optJSONArray("rows"))
                        }
                        showReply(text)
                        speaker.speak(text)
                    }
                }
            }
        }
    }

    /** Turns server diff rows into a short sentence. Display only. */
    private fun describeRows(rows: org.json.JSONArray?): String {
        if (rows == null || rows.length() == 0) return "No values to compare."
        return (0 until rows.length()).joinToString(". ") { i ->
            val row = rows.getJSONObject(i)
            val delta = if (row.isNull("delta")) "" else ", change ${"%+.2f".format(row.getDouble("delta"))}"
            "${row.optString("attribute")}: ${row.optString("a", "none")} to ${row.optString("b", "none")}$delta"
        }
    }

    private fun show(message: String) = runOnUiThread {
        statusView.text = message
        if (message == UNREACHABLE) speaker.speak(message)
    }

    override fun onDestroy() {
        recognizer?.destroy()
        speaker.release()
        worker.shutdown()
        super.onDestroy()
    }

    /** A JSON null is empty text. org.json's optString would return the four letters "null". */
    private fun JSONObject.textOrEmpty(name: String): String = if (isNull(name)) "" else optString(name)

    private companion object {
        const val REQUEST_AUDIO = 1
        const val UNREACHABLE = "I can't reach the notebook server. Try again."
    }
}
