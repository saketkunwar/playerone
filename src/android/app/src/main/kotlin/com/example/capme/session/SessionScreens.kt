package com.example.capme.session

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Everything the session views can ask the host to do. Approvals carry the proposal id. */
class SessionActions(
    val onApprove: (String) -> Unit,
    val onDecline: (String) -> Unit,
    /** Null hides Pin for Desk: pinning needs a CSP message_id, which an agent approval does not have. */
    val onPin: ((String) -> Unit)?,
    val onOpenOnDesk: () -> Unit,
)

/** GLANCEABLE_MOBILE (Req 14.4): status label, headline, counters, thumb-zone dock. All text is plain Text (Req 14.7). */
@Composable
fun GlanceableMobileSession(plan: List<Map<String, Any?>>, actions: SessionActions, modifier: Modifier = Modifier) {
    val glance = GlanceModel.from(plan)
    Column(modifier.fillMaxSize().padding(16.dp)) {
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(glance.statusText, fontSize = 20.sp)
            Text(glance.headline, fontSize = 28.sp)
            glance.counters().forEach { (label, n) ->
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(label)
                    Text(n.toString())
                }
            }
            OutlinedButton(onClick = actions.onOpenOnDesk) { Text("Open on desk") }
        }
        glance.dockProposalId?.let { id ->
            // Bottom of the screen = thumb zone.
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { actions.onApprove(id) }, modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("Approve") }
                OutlinedButton(onClick = { actions.onDecline(id) }, modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("Decline") }
                actions.onPin?.let { pin ->
                    OutlinedButton(onClick = { pin(id) }, modifier = Modifier.weight(1f).heightIn(min = 64.dp)) { Text("Pin for Desk") }
                }
            }
        }
    }
}

/** DEEP_AUDIT_MOBILE (Req 14.3): bottom-sheet layout (lower half), unified diffs, tool output collapsed by default. */
@Composable
fun DeepAuditMobileSession(plan: List<Map<String, Any?>>, actions: SessionActions, modifier: Modifier = Modifier) {
    Column(modifier.fillMaxSize()) {
        Box(Modifier.weight(1f).fillMaxWidth().padding(16.dp), contentAlignment = Alignment.BottomStart) {
            Text(GlanceModel.from(plan).statusText, fontSize = 20.sp)
        }
        Column(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            OutlinedButton(onClick = actions.onOpenOnDesk) { Text("Open on desk") }
            plan.forEach { block -> DeepBlock(block, actions) }
        }
    }
}

@Suppress("UNCHECKED_CAST")
private fun listOfMaps(v: Any?): List<Map<String, Any?>> = (v as? List<Any?>).orEmpty().mapNotNull { it as? Map<String, Any?> }

@Composable
private fun DeepBlock(block: Map<String, Any?>, actions: SessionActions) {
    when (block["type"]) {
        "UngatedBanner" -> if (((block["count"] as? Number)?.toInt() ?: 0) > 0) {
            Text("Ungated actions: ${block["count"]}. First: ${block["first"] ?: ""}")
        }
        "ApprovalCard" -> {
            val id = block["proposal_id"] as? String ?: ""
            Text(block["summary"] as? String ?: "")
            listOfMaps(block["files"]).forEach { f ->
                Text(f["path"] as? String ?: "")
                DiffText(f["diff"] as? String ?: "")
            }
            val tap = (block["allowed_surfaces"] as? List<*>)?.contains("TAP") == true
            if (tap) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { actions.onApprove(id) }) { Text("Approve") }
                OutlinedButton(onClick = { actions.onDecline(id) }) { Text("Decline") }
                actions.onPin?.let { pin -> OutlinedButton(onClick = { pin(id) }) { Text("Pin for Desk") } }
            }
        }
        "Timeline" -> listOfMaps(block["items"]).forEach { TimelineItem(it) }
        "ChecksPanel" -> listOfMaps(block["runs"]).forEach { Text("${it["status"]}: ${it["command"]}") }
        "UsageBar" -> Text("Credits ${block["credits"]}, tokens ${block["tokens"]}, context ${block["context_percent"]}%")
        else -> Unit
    }
}

@Composable
private fun TimelineItem(item: Map<String, Any?>) {
    when (item["type"]) {
        "Prompt" -> Text("You: ${item["text"] ?: ""}")
        "Plan" -> Text("Plan (${item["status"] ?: ""}): ${item["text"] ?: ""}")
        "AgentText" -> Text("${item["label"]}: ${item["text"] ?: ""}")
        "Decision" -> Text("Decision: ${item["outcome"] ?: ""}")
        "ToolCall" -> {
            // Collapsed by default when output_collapsed is true (Req 14.3).
            var open by remember(item["id"]) { mutableStateOf(item["output_collapsed"] != true) }
            Text("${item["title"] ?: ""} (${item["status"] ?: ""})")
            val out = item["output"] as? String ?: ""
            if (out.isNotEmpty()) {
                OutlinedButton(onClick = { open = !open }) { Text(if (open) "Hide output" else "Show output") }
                if (open) Text(out, fontFamily = FontFamily.Monospace, fontSize = 12.sp)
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
