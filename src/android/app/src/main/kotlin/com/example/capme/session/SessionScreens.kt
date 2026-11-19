package com.example.capme.session

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.capme.ui.Spacing
import com.example.capme.ui.UiText

/** Everything the session views can ask the host to do. Approvals carry the proposal id. */
class SessionActions(
    val onApprove: (String) -> Unit,
    val onDecline: (String) -> Unit,
    /** Null hides Pin for Desk: pinning needs a CSP message_id, which an agent approval does not have. */
    val onPin: ((String) -> Unit)?,
    val onOpenOnDesk: () -> Unit,
)

/**
 * GLANCEABLE_MOBILE (Req 14.4): status label, headline, counters, thumb-zone dock. All text is plain Text (Req 14.7).
 * [preview] shows the start of the real diff or command above Approve and Decline (Req 9.12).
 */
@Composable
fun GlanceableMobileSession(
    plan: List<Map<String, Any?>>,
    actions: SessionActions,
    modifier: Modifier = Modifier,
    fallbackText: String? = null,
    preview: ApprovalPreview? = null,
    answer: PresentedAnswerModel? = null,
) {
    val glance = GlanceModel.from(plan)
    Column(modifier.fillMaxSize().padding(horizontal = Spacing.screen)) {
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Spacing.gap)) {
            if (glance.statusText.isNotBlank()) {
                Text(UiText.sessionStatus(glance.statusText), style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
            }
            if (glance.headline.isNotBlank()) {
                Text(glance.headline, style = MaterialTheme.typography.headlineSmall)
            } else if (!fallbackText.isNullOrBlank()) {
                // The agent's own words, not a verified headline: normal body size, markdown marks removed.
                Text(UiText.plainText(fallbackText), style = MaterialTheme.typography.bodyLarge)
            } else {
                Text(
                    "Nothing to show yet. Ask the agent something below.",
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (answer != null) PresentedAnswer(answer)
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.padding(horizontal = Spacing.screen, vertical = Spacing.small)) {
                    val counters = glance.counters()
                    counters.forEachIndexed { i, (label, n) ->
                        Row(Modifier.fillMaxWidth().padding(vertical = 10.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(label, style = MaterialTheme.typography.bodyLarge)
                            Text(
                                n.toString(),
                                style = MaterialTheme.typography.titleMedium,
                                color = if (n > 0 && label != "Checks passing" && label != "Files changed") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                            )
                        }
                        if (i < counters.lastIndex) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                }
            }
            OutlinedButton(onClick = actions.onOpenOnDesk, modifier = Modifier.fillMaxWidth().heightIn(min = Spacing.control)) { Text("Open on desk") }
        }
        glance.dockProposalId?.let { id ->
            Card(
                Modifier.fillMaxWidth().padding(top = Spacing.small),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer),
            ) {
                Column(Modifier.padding(Spacing.gap), verticalArrangement = Arrangement.spacedBy(Spacing.small)) {
                    if (preview?.gist != null) {
                        // The engine's gist of the request, always as text. The command or diff is in Details.
                        Text(preview.gist.headline, style = MaterialTheme.typography.titleMedium)
                        if (preview.gist.prompt.isNotBlank()) Text(preview.gist.prompt, style = MaterialTheme.typography.bodyMedium)
                        if (preview.detail.isNotBlank()) {
                            Text(preview.detail, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, maxLines = 3)
                        }
                        Text("The full command or change is in Details", style = MaterialTheme.typography.labelMedium)
                    } else if (preview != null) {
                        Text(preview.title, style = MaterialTheme.typography.titleSmall)
                        if (preview.summary.isNotBlank()) Text(preview.summary, style = MaterialTheme.typography.bodyMedium)
                        preview.lines.forEach { Text(it, fontFamily = FontFamily.Monospace, fontSize = 12.sp, maxLines = 1) }
                        if (preview.truncated) Text("More in Details", style = MaterialTheme.typography.labelMedium)
                    } else {
                        Text("The agent is asking for approval", style = MaterialTheme.typography.titleSmall)
                    }
                    // Bottom of the screen = thumb zone.
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Spacing.small)) {
                        Button(onClick = { actions.onApprove(id) }, modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("Approve") }
                        OutlinedButton(onClick = { actions.onDecline(id) }, modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("Decline") }
                        actions.onPin?.let { pin ->
                            OutlinedButton(onClick = { pin(id) }, modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("Pin for desk") }
                        }
                    }
                }
            }
        }
    }
}

/** DEEP_AUDIT_MOBILE (Req 14.3): unified diffs, tool output collapsed by default. */
@Composable
fun DeepAuditMobileSession(plan: List<Map<String, Any?>>, actions: SessionActions, modifier: Modifier = Modifier) {
    Column(
        modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Spacing.screen),
        verticalArrangement = Arrangement.spacedBy(Spacing.gap),
    ) {
        val status = GlanceModel.from(plan).statusText
        if (status.isNotBlank()) Text(UiText.sessionStatus(status), style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
        OutlinedButton(onClick = actions.onOpenOnDesk, modifier = Modifier.fillMaxWidth().heightIn(min = Spacing.control)) { Text("Open on desk") }
        plan.forEach { block -> DeepBlock(block, actions) }
    }
}

@Suppress("UNCHECKED_CAST")
private fun listOfMaps(v: Any?): List<Map<String, Any?>> = (v as? List<Any?>).orEmpty().mapNotNull { it as? Map<String, Any?> }

@Composable
private fun DeepBlock(block: Map<String, Any?>, actions: SessionActions) {
    when (block["type"]) {
        "UngatedBanner" -> if (((block["count"] as? Number)?.toInt() ?: 0) > 0) {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                Text(
                    "Changes made outside approval: ${block["count"]}. First: ${block["first"] ?: ""}",
                    Modifier.padding(Spacing.gap),
                    color = MaterialTheme.colorScheme.onErrorContainer,
                )
            }
        }
        "ApprovalCard" -> {
            val id = block["proposal_id"] as? String ?: ""
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                Column(Modifier.padding(Spacing.gap), verticalArrangement = Arrangement.spacedBy(Spacing.small)) {
                    Text(block["summary"] as? String ?: "", style = MaterialTheme.typography.titleSmall)
                    listOfMaps(block["files"]).forEach { f ->
                        Text(f["path"] as? String ?: "", style = MaterialTheme.typography.labelLarge)
                        DiffText(f["diff"] as? String ?: "")
                    }
                    val tap = (block["allowed_surfaces"] as? List<*>)?.contains("TAP") == true
                    if (tap) Row(horizontalArrangement = Arrangement.spacedBy(Spacing.small)) {
                        Button(onClick = { actions.onApprove(id) }, modifier = Modifier.heightIn(min = Spacing.control)) { Text("Approve") }
                        OutlinedButton(onClick = { actions.onDecline(id) }, modifier = Modifier.heightIn(min = Spacing.control)) { Text("Decline") }
                        actions.onPin?.let { pin -> OutlinedButton(onClick = { pin(id) }, modifier = Modifier.heightIn(min = Spacing.control)) { Text("Pin for desk") } }
                    }
                }
            }
        }
        "Timeline" -> listOfMaps(block["items"]).forEach { TimelineItem(it) }
        "ChecksPanel" -> listOfMaps(block["runs"]).forEach { Text("${it["status"]}: ${it["command"]}", style = MaterialTheme.typography.bodyMedium) }
        "UsageBar" -> Text(
            "Credits ${block["credits"]}, tokens ${block["tokens"]}, context ${block["context_percent"]}%",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        else -> Unit
    }
}

@Composable
private fun TimelineItem(item: Map<String, Any?>) {
    when (item["type"]) {
        "Prompt" -> Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer)) {
            Text("${item["text"] ?: ""}", Modifier.padding(Spacing.gap), color = MaterialTheme.colorScheme.onPrimaryContainer)
        }
        "Plan" -> Text("Plan (${item["status"] ?: ""}): ${item["text"] ?: ""}", style = MaterialTheme.typography.bodyMedium)
        "AgentText" -> Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
            Column(Modifier.padding(Spacing.gap), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("${item["label"] ?: ""}", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text("${item["text"] ?: ""}")
            }
        }
        "Decision" -> Text("Decision: ${item["outcome"] ?: ""}", style = MaterialTheme.typography.labelLarge)
        "ToolCall" -> {
            // Collapsed by default when output_collapsed is true (Req 14.3).
            var open by remember(item["id"]) { mutableStateOf(item["output_collapsed"] != true) }
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("${item["title"] ?: ""} (${item["status"] ?: ""})", style = MaterialTheme.typography.labelLarge)
                val out = item["output"] as? String ?: ""
                if (out.isNotEmpty()) {
                    TextButton(onClick = { open = !open }) { Text(if (open) "Hide output" else "Show output") }
                    if (open) Text(out, fontFamily = FontFamily.Monospace, fontSize = 12.sp)
                }
            }
        }
        else -> Unit
    }
}

@Composable
private fun DiffText(diff: String) {
    Column(Modifier.fillMaxWidth()) {
        UnifiedDiff.classify(diff).forEach { line ->
            val bg = when (line.kind) {
                DiffLineKind.ADDED -> Color(0x3300AA00)
                DiffLineKind.REMOVED -> Color(0x33CC0000)
                DiffLineKind.HUNK -> Color(0x330000CC)
                DiffLineKind.CONTEXT -> Color.Transparent
            }
            Text(line.text, Modifier.fillMaxWidth().background(bg), fontFamily = FontFamily.Monospace, fontSize = 12.sp)
        }
    }
}
