package com.example.capme.session

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import com.example.capme.agent.AgentViewCompiler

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

/** One session: GLANCEABLE_MOBILE by default, DEEP_AUDIT_MOBILE after "Details"; prompt box, Stop, Back. */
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
    modifier: Modifier = Modifier,
) {
    val entry = sessions.sessions[sessionId]
    var details by remember { mutableStateOf(false) }
    var text by remember { mutableStateOf("") }
    val config = LocalConfiguration.current
    val density = LocalDensity.current.density
    Column(modifier.padding(top = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = onBack) { Text("Back") }
            OutlinedButton(onClick = { details = !details }) { Text(if (details) "Glance" else "Details") }
            if (entry != null && SessionControls.of(entry).stop) OutlinedButton(onClick = onStop) { Text("Stop") }
        }
        if (entry == null) {
            Text("Loading session...", Modifier.padding(16.dp))
            return@Column
        }
        val controls = SessionControls.of(entry)
        sessions.notice?.let { code ->
            Row(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(describeNotice(code, sessions.noticeText))
                OutlinedButton(onClick = onDismissNotice) { Text("Dismiss") }
            }
        }
        if (controls.usage) {
            Text(
                "Credits ${entry.usage.credits}, tokens ${entry.usage.tokens}, context ${entry.usage.contextPercent}%",
                Modifier.padding(horizontal = 16.dp),
            )
        }
        if (controls.modes.isNotEmpty()) {
            Row(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                controls.modes.forEach { m -> FilterChip(selected = false, onClick = { onSetMode(m) }, label = { Text(m) }) }
            }
        }
        val cell = if (details) "DEEP_AUDIT_MOBILE" else "GLANCEABLE_MOBILE"
        val widthPx = config.screenWidthDp * density.toDouble()
        val heightPx = config.screenHeightDp * density.toDouble()
        val input = sessions.viewInput(sessionId, cell, widthPx, heightPx, density.toDouble())
        val plan = input?.let { AgentViewCompiler.compile(it) }.orEmpty()
        if (!details) glanceFallbackText(plan, entry.turns)?.let { Text(it, Modifier.padding(horizontal = 16.dp)) }
        val body = Modifier.weight(1f)
        if (details) DeepAuditMobileSession(plan, actions, body) else GlanceableMobileSession(plan, actions, body)
        if (controls.prompt) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = text, onValueChange = { text = it }, modifier = Modifier.weight(1f), label = { Text("Prompt") })
                Button(onClick = { if (text.isNotBlank()) { onPrompt(text); text = "" } }) { Text("Send") }
            }
        }
    }
}
