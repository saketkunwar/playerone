package com.example

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.capme.connect.AesGcmTokenCipher
import com.example.capme.earcon.AgentEarconRuntime
import com.example.capme.connect.ConnectScreen
import com.example.capme.connect.Connection
import com.example.capme.connect.ConnectionSettingsScreen
import com.example.capme.connect.ConnectionStore
import com.example.capme.connect.OkHttpStatusFetcher
import com.example.capme.connect.SharedPrefsStore
import com.example.capme.projects.ProjectListScreen
import com.example.capme.projects.LinkState
import com.example.capme.projects.ProjectsClient
import com.example.capme.wire.ClientId
import com.example.capme.projects.SessionCommands
import com.example.capme.session.SessionActions
import com.example.capme.session.describeNotice
import com.example.capme.session.SessionPage

private enum class Page { HOME, SETTINGS, CHANGE, SESSION }

/**
 * Start-up (Req 16.5): the connect screen if there is no stored connection, else the Project list.
 * No other screen opens until a connection test has succeeded.
 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = ConnectionStore(SharedPrefsStore(this), AesGcmTokenCipher.keystore())
        val fetcher = OkHttpStatusFetcher()
        setContent {
            var connection by remember { mutableStateOf<Connection?>(store.load()) }
            var page by remember { mutableStateOf(Page.HOME) }
            val current = connection
            val scope = rememberCoroutineScope()
            val earcons = remember { AgentEarconRuntime(this@MainActivity) }
            DisposableEffect(earcons) { onDispose { earcons.release() } }
            val client = remember { ProjectsClient(scope, ClientId.get(this@MainActivity), earcons::onCue) }
            val linkState by client.link.collectAsState(LinkState.Connecting)
            val projectsState by client.state.collectAsState()
            val sessionsState by client.sessions.collectAsState()
            var sessionId by remember { mutableStateOf<String?>(null) }
            /** Set by "Start session": the Project and the session it had before, to spot the new one. */
            var starting by remember { mutableStateOf<Pair<String, String?>?>(null) }
            val online = current != null && (page == Page.HOME || page == Page.SESSION)
            DisposableEffect(current, online) {
                if (current != null && online) client.start(current)
                onDispose { client.stop() }
            }
            LaunchedEffect(projectsState.sessions, starting) {
                val wait = starting ?: return@LaunchedEffect
                val id = projectsState.sessions[wait.first]
                if (id != null && id != wait.second) {
                    starting = null
                    sessionId = id
                    page = Page.SESSION
                }
            }
            when {
                current == null || page == Page.CHANGE -> ConnectScreen(
                    initial = current,
                    fetcher = fetcher,
                    onConnected = { store.save(it); connection = it; page = Page.HOME },
                )
                page == Page.SETTINGS -> ConnectionSettingsScreen(
                    connection = current,
                    onChange = { page = Page.CHANGE },
                    onDelete = { store.delete(); connection = null; page = Page.HOME },
                )
                page == Page.SESSION && sessionId != null -> {
                    val id = sessionId.orEmpty()
                    SessionPage(
                        sessions = sessionsState,
                        sessionId = id,
                        onBack = { page = Page.HOME },
                        onPrompt = { client.prompt(id, it) },
                        onStop = { client.cancel(id) },
                        onSetMode = { client.setMode(id, it) },
                        actions = SessionActions(
                            onApprove = { client.answer(it, true) },
                            onDecline = { client.answer(it, false) },
                            onPin = null,
                            onOpenOnDesk = { client.deskOpen(id, sessionsState.sessions[id]?.turnsEnded ?: 0) },
                        ),
                        onDismissNotice = { client.clearNotice() },
                    )
                }
                else -> ProjectListScreen(
                    projects = projectsState.projects,
                    link = linkState,
                    notice = sessionsState.notice?.let { describeNotice(it, sessionsState.noticeText) },
                    onDismissNotice = { client.clearNotice() },
                    onRetry = { current?.let { client.stop(); client.start(it) } },
                    onStart = { project, backend ->
                        starting = project.projectId to projectsState.sessions[project.projectId]
                        client.send(SessionCommands.start(project, backend))
                    },
                    onOpen = { id ->
                        client.open(id)
                        sessionId = id
                        page = Page.SESSION
                    },
                    onSettings = { page = Page.SETTINGS },
                    openSessionId = { project -> projectsState.sessions[project.projectId] },
                )
            }
        }
    }
}
