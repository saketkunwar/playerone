package com.example.capme.projects

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.example.capme.ui.ConnectionBadges
import com.example.capme.ui.LinkKind
import com.example.capme.ui.LocalStatusPalette
import com.example.capme.ui.Spacing
import com.example.capme.ui.StatusKind
import com.example.capme.ui.UiText

/** A tinted chip with a dot and a label: connection state, and the status of a Project or a session. */
@Composable
fun StatusPill(label: String, kind: StatusKind, modifier: Modifier = Modifier) {
    val palette = LocalStatusPalette.current
    val tone = when (kind) {
        StatusKind.OK, StatusKind.WORKING -> palette.ok
        StatusKind.DONE -> palette.done
        StatusKind.ACTIVE -> MaterialTheme.colorScheme.primary
        StatusKind.WARN -> palette.warn
        StatusKind.BAD -> MaterialTheme.colorScheme.error
        StatusKind.NEUTRAL -> MaterialTheme.colorScheme.outline
    }
    // The dot of a working agent pulses, so that "working" is visible at a glance.
    val pulse by rememberInfiniteTransition(label = "status-pulse").animateFloat(
        initialValue = 1f,
        targetValue = 0.35f,
        animationSpec = infiniteRepeatable(tween(durationMillis = 700), RepeatMode.Reverse),
        label = "status-pulse-alpha",
    )
    val dotAlpha = if (kind == StatusKind.WORKING) pulse else 1f
    Row(
        modifier
            .background(tone.copy(alpha = 0.14f), RoundedCornerShape(50))
            .border(1.dp, tone.copy(alpha = 0.45f), RoundedCornerShape(50))
            .padding(horizontal = 12.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(7.dp),
    ) {
        Box(Modifier.size(10.dp).background(tone.copy(alpha = dotAlpha), CircleShape))
        Text(label, style = MaterialTheme.typography.labelLarge, color = tone, fontWeight = FontWeight.Bold)
    }
}

private fun LinkKind.asStatus(): StatusKind = when (this) {
    LinkKind.ONLINE -> StatusKind.OK
    LinkKind.CONNECTING -> StatusKind.ACTIVE
    LinkKind.OFFLINE -> StatusKind.BAD
}

/**
 * Project list (Req 1.6): non-archived Projects as cards, each with a backend choice and one start button.
 * There is no create or edit control. [openSessionId] is the id of a running session of the Project, if known.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProjectListScreen(
    /** Null until the first `project.list` has arrived. */
    projects: List<ProjectSummary>?,
    onStart: (ProjectSummary, BackendChoice) -> Unit,
    onOpen: (String) -> Unit,
    onSettings: () -> Unit,
    link: LinkState = LinkState.Connected,
    onRetry: () -> Unit = {},
    /** A refusal or error the backend sent (for example AGENT_START_FAILED), shown until dismissed. */
    notice: String? = null,
    onDismissNotice: () -> Unit = {},
    openSessionId: (ProjectSummary) -> String? = { null },
    sessionStatus: (ProjectSummary) -> String? = { null },
    sessionHold: (ProjectSummary) -> Int = { 0 },
    modifier: Modifier = Modifier,
) {
    val badge = ConnectionBadges.of(link, everConnected = projects != null)
    Scaffold(
        modifier = modifier,
        topBar = {
            TopAppBar(
                title = { Text("Projects") },
                actions = {
                    StatusPill(badge.label, badge.kind.asStatus())
                    TextButton(onClick = onSettings) { Text("Settings") }
                },
            )
        },
    ) { inner ->
        Column(
            Modifier.fillMaxSize().padding(inner).padding(horizontal = Spacing.screen),
            verticalArrangement = Arrangement.spacedBy(Spacing.gap),
        ) {
            if (link is LinkState.Failed) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                    Column(Modifier.padding(Spacing.screen), verticalArrangement = Arrangement.spacedBy(Spacing.small)) {
                        Text(UiText.OFFLINE_HELP, color = MaterialTheme.colorScheme.onErrorContainer)
                        Button(onClick = onRetry, modifier = Modifier.heightIn(min = Spacing.control)) { Text("Retry") }
                    }
                }
            }
            if (notice != null) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                    Row(Modifier.padding(start = Spacing.screen), verticalAlignment = Alignment.CenterVertically) {
                        Text(notice, Modifier.weight(1f), color = MaterialTheme.colorScheme.onSecondaryContainer)
                        TextButton(onClick = onDismissNotice) { Text("Dismiss") }
                    }
                }
            }
            when {
                projects == null -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    if (link !is LinkState.Failed) CircularProgressIndicator()
                }
                projects.isEmpty() -> Box(Modifier.fillMaxSize().padding(Spacing.screen), contentAlignment = Alignment.Center) {
                    Text(UiText.PROJECTS_EMPTY, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                else -> LazyColumn(
                    Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(Spacing.gap),
                    contentPadding = PaddingValues(bottom = Spacing.screen),
                ) {
                    items(projects, key = { it.projectId }) { project ->
                        ProjectCard(project, onStart, onOpen, openSessionId(project), sessionStatus(project), sessionHold(project))
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ProjectCard(
    project: ProjectSummary,
    onStart: (ProjectSummary, BackendChoice) -> Unit,
    onOpen: (String) -> Unit,
    sessionId: String?,
    sessionStatus: String?,
    sessionHold: Int = 0,
) {
    var backend by remember(project.projectId) { mutableStateOf(project.defaultBackend) }
    val choices = BackendChoice.entries
    Card(
        Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
    ) {
        Column(Modifier.padding(Spacing.screen), verticalArrangement = Arrangement.spacedBy(Spacing.gap)) {
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(project.name, style = MaterialTheme.typography.titleLarge)
                if (project.root.isNotBlank()) {
                    Text(
                        UiText.shortenPath(project.root),
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            StatusPill(UiText.projectStatus(sessionStatus, sessionHold), UiText.projectStatusKind(sessionStatus, sessionHold))
            SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
                choices.forEachIndexed { i, choice ->
                    SegmentedButton(
                        selected = backend == choice,
                        onClick = { backend = choice },
                        shape = SegmentedButtonDefaults.itemShape(i, choices.size),
                        modifier = Modifier.heightIn(min = Spacing.control),
                    ) { Text(UiText.backend(choice)) }
                }
            }
            if (sessionId != null) {
                Row(horizontalArrangement = Arrangement.spacedBy(Spacing.small)) {
                    Button(
                        onClick = { onOpen(sessionId) },
                        modifier = Modifier.weight(1f).heightIn(min = 52.dp),
                    ) { Text("Open session") }
                    OutlinedButton(
                        onClick = { onStart(project, backend) },
                        modifier = Modifier.weight(1f).heightIn(min = 52.dp),
                    ) { Text("New session") }
                }
            } else {
                Button(
                    onClick = { onStart(project, backend) },
                    modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
                ) { Text("Start session") }
            }
        }
    }
}
