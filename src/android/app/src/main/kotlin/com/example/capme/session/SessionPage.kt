package com.example.capme.session

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import com.example.capme.agent.AgentViewCompiler
import com.example.capme.projects.StatusPill
import com.example.capme.ui.Spacing
import com.example.capme.ui.UiText
import com.example.capme.voice.SpokenForm
import com.example.capme.voice.VoiceInput
import com.example.capme.voice.VoiceOutput
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Switch
import androidx.compose.runtime.LaunchedEffect

/** What the session page may show, from the backend capabilities and the session status (Req 2.8). */
data class SessionControls(
    val stop: Boolean,
    val prompt: Boolean,
    val usage: Boolean,
    val modes: List<String>,
) {
    companion object {
        fun of(entry: SessionEntry): SessionControls {
            val caps = entry.caps
            return SessionControls(
                stop = entry.running,
                prompt = entry.accepting,
                usage = caps?.usage == true,
                modes = if (caps?.modes == true) caps.availableModes else emptyList(),
            )
        }
    }
}

/**
 * The latest agent text to show on the glance view when the compiled plan has no headline, which is the case when no
 * Presenter (LLM) is configured. It is labelled as unverified, like the agent text in the details view.
 */
fun glanceFallbackText(plan: List<Map<String, Any?>>, turns: List<Map<String, Any?>>): String? {
    val headline = plan.firstOrNull { it["type"] == "Headline" }?.get("text") as? String
    if (!headline.isNullOrBlank()) return null
    val text = turns.lastOrNull { !(it["agent_text"] as? String).isNullOrBlank() }?.get("agent_text") as? String ?: return null
    return "${AgentViewCompiler.AGENT_TEXT_LABEL}: $text"
}

/** One session: Glance by default, Details on the switch; prompt box at the bottom, Stop and Back in the top bar. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SessionPage(
    sessions: SessionsState,
    sessionId: String,
    onBack: () -> Unit,
    onPrompt: (String) -> Unit,
    onStop: () -> Unit,
    onSetMode: (String) -> Unit,
    actions: SessionActions,
    onDismissNotice: () -> Unit,
    voiceIn: VoiceInput,
    voiceOut: VoiceOutput,
    /** The saved Voice output choice (text is always shown; this decides whether it is also read aloud). */
    voiceOn: Boolean,
    onVoiceOn: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
) {
    val entry = sessions.sessions[sessionId]
    var details by rememberSaveable { mutableStateOf(false) }
    var text by rememberSaveable { mutableStateOf("") }
    val config = LocalConfiguration.current
    val density = LocalDensity.current.density
    val controls = entry?.let { SessionControls.of(it) }
    // Speak only when a turn finishes while this page is open: the session must be seen running first, and the answer
    // is spoken when its facts (with the Presenter headline) arrive. Opening an old session never speaks.
    var sawRunning by remember { mutableStateOf(false) }
    var pendingSpeak by remember { mutableStateOf(false) }
    val running = entry?.running == true
    val latestFacts = entry?.facts?.keys?.maxOrNull()
    LaunchedEffect(running) {
        if (running) sawRunning = true else if (sawRunning) { sawRunning = false; pendingSpeak = true }
    }
    LaunchedEffect(latestFacts, pendingSpeak) {
        if (pendingSpeak && entry != null && latestFacts != null) {
            pendingSpeak = false
            if (voiceOn) {
                val line = spokenAnswer(entry, sessions)
                if (line.isNotBlank()) voiceOut.speak(line)
            }
        }
    }
    Scaffold(
        modifier = modifier,
        topBar = {
            TopAppBar(
                title = { Text(entry?.title?.takeIf { it.isNotBlank() } ?: "Session", maxLines = 1) },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
                actions = {
                    if (entry != null) StatusPill(UiText.sessionStatus(entry.status, entry.hold), UiText.statusKind(entry.status, entry.hold))
                    if (controls?.stop == true) TextButton(onClick = onStop) { Text("Stop") }
                },
            )
        },
        bottomBar = {
            if (controls?.prompt == true) {
                Surface(
                    tonalElevation = 3.dp,
                    modifier = Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom)),
                ) {
                    Column(Modifier.padding(horizontal = Spacing.screen, vertical = Spacing.small), verticalArrangement = Arrangement.spacedBy(Spacing.small)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                voiceIn.message ?: if (voiceIn.listening) (voiceIn.partial.ifBlank { "Listening..." }) else "Voice output",
                                style = MaterialTheme.typography.bodyMedium,
                                color = if (voiceIn.message != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.weight(1f),
                            )
                            Switch(checked = voiceOn, onCheckedChange = { onVoiceOn(it); if (!it) voiceOut.stop() })
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Spacing.small), verticalAlignment = Alignment.CenterVertically) {
                            OutlinedTextField(
                                value = text,
                                onValueChange = { text = it },
                                modifier = Modifier.weight(1f),
                                placeholder = { Text("Ask or tell the agent") },
                                maxLines = 3,
                            )
                            FilledTonalButton(
                                onClick = { voiceOut.stop(); voiceIn.toggle() },
                                modifier = Modifier.heightIn(min = 56.dp),
                            ) { Text(if (voiceIn.listening) "Stop" else "Talk") }
                            Button(
                                onClick = { if (text.isNotBlank()) { onPrompt(text); text = "" } },
                                enabled = text.isNotBlank(),
                                modifier = Modifier.heightIn(min = 56.dp),
                            ) { Text("Send") }
                        }
                    }
                }
            }
        },
    ) { inner ->
        if (entry == null || controls == null) {
            Box(Modifier.fillMaxSize().padding(inner), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
            return@Scaffold
        }
        Column(Modifier.fillMaxSize().padding(inner), verticalArrangement = Arrangement.spacedBy(Spacing.small)) {
            SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(horizontal = Spacing.screen)) {
                listOf("Glance", "Details").forEachIndexed { i, label ->
                    SegmentedButton(
                        selected = (i == 1) == details,
                        onClick = { details = i == 1 },
                        shape = SegmentedButtonDefaults.itemShape(i, 2),
                    ) { Text(label) }
                }
            }
            sessions.notice?.let { code ->
                Card(
                    Modifier.padding(horizontal = Spacing.screen),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer),
                ) {
                    Row(Modifier.padding(start = Spacing.screen), verticalAlignment = Alignment.CenterVertically) {
                        Text(describeNotice(code, sessions.noticeText), Modifier.weight(1f), color = MaterialTheme.colorScheme.onSecondaryContainer)
                        TextButton(onClick = onDismissNotice) { Text("Dismiss") }
                    }
                }
            }
            if (controls.modes.isNotEmpty()) {
                Row(Modifier.padding(horizontal = Spacing.screen), horizontalArrangement = Arrangement.spacedBy(Spacing.small)) {
                    controls.modes.forEach { m -> FilterChip(selected = false, onClick = { onSetMode(m) }, label = { Text(UiText.mode(m)) }) }
                }
            }
            val cell = if (details) "DEEP_AUDIT_MOBILE" else "GLANCEABLE_MOBILE"
            val widthPx = config.screenWidthDp * density.toDouble()
            val heightPx = config.screenHeightDp * density.toDouble()
            val input = sessions.viewInput(sessionId, cell, widthPx, heightPx, density.toDouble())
            val plan = input?.let { AgentViewCompiler.compile(it) }.orEmpty()
            val fallback = if (!details) glanceFallbackText(plan, entry.turns) else null
            val body = Modifier.weight(1f)
            if (details) {
                DeepAuditMobileSession(plan, actions, body)
            } else {
                GlanceableMobileSession(plan, actions, body, fallbackText = fallback, preview = ApprovalPreview.of(entry.approvals, GlanceModel.from(plan).dockProposalId, GlanceModel.from(plan).dockProposalId?.let { sessions.approvalGist(it) }), answer = latestAnswer(entry, sessions))
            }
            if (controls.usage) {
                Text(
                    UiText.usageLine(entry.usage.credits, entry.usage.tokens, entry.usage.contextPercent),
                    Modifier.padding(horizontal = Spacing.screen),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

/**
 * What is said aloud when a turn ends: the Presenter's headline (the answer itself) when there is one, otherwise the
 * short form of the agent's last message.
 */
internal fun spokenAnswer(entry: SessionEntry, sessions: SessionsState): String {
    val latest = entry.facts.keys.maxOrNull()
    val id = latest?.let { entry.facts[it]?.presenterMessageId }
    val headline = id?.let { sessions.csp[it] }?.let { (it["spoken_projection"] as? Map<*, *>)?.get("bluf_headline") as? String }
    if (!headline.isNullOrBlank()) return SpokenForm.of(headline)
    val text = entry.turns.lastOrNull { !(it["agent_text"] as? String).isNullOrBlank() }?.get("agent_text") as? String
    return text?.let { SpokenForm.of(it) }.orEmpty()
}

/** The released CSP of the newest turn, as the parts the phone shows. An older turn's answer is not shown as current. */
internal fun latestAnswer(entry: SessionEntry, sessions: SessionsState): PresentedAnswerModel? {
    val id = entry.facts.maxByOrNull { it.key }?.value?.presenterMessageId ?: return null
    return PresentedAnswerModel.from(sessions.csp[id])
}
