package com.example.capme.projects

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

/**
 * Project list (Req 1.6): non-archived Projects, each with a backend choice and a start button.
 * There is no create or edit control. [openSessionId] is the id of a running session of the Project, if known.
 */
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
    modifier: Modifier = Modifier,
) {
    Column(modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Projects")
        when (link) {
            LinkState.Connecting -> if (projects == null) Text("Connecting...")
            LinkState.Connected -> Unit
            is LinkState.Failed -> {
                Text("Connection failed: ${link.reason}")
                Button(onClick = onRetry) { Text("Retry") }
            }
        }
        if (notice != null) {
            Text(notice)
            OutlinedButton(onClick = onDismissNotice) { Text("Dismiss") }
        }
        if (projects == null) {
            if (link == LinkState.Connected) Text("Loading Projects...")
        } else if (projects.isEmpty()) Text("No Projects. Create one on the desktop.")
        LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            items(projects.orEmpty(), key = { it.projectId }) { project ->
                ProjectRow(project, onStart, onOpen, openSessionId(project))
            }
        }
        OutlinedButton(onClick = onSettings) { Text("Settings") }
    }
}

@Composable
private fun ProjectRow(
    project: ProjectSummary,
    onStart: (ProjectSummary, BackendChoice) -> Unit,
    onOpen: (String) -> Unit,
    sessionId: String?,
) {
    var backend by remember(project.projectId) { mutableStateOf(project.defaultBackend) }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(project.name)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BackendChoice.entries.forEach { choice ->
                FilterChip(selected = backend == choice, onClick = { backend = choice }, label = { Text(choice.wire) })
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { onStart(project, backend) }) { Text("Start session") }
            if (sessionId != null) OutlinedButton(onClick = { onOpen(sessionId) }) { Text("Open session") }
        }
    }
}
