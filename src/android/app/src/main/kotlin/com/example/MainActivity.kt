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
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.capme.connect.AesGcmTokenCipher
import com.example.capme.connect.ConnectScreen
import com.example.capme.connect.Connection
import com.example.capme.connect.ConnectionSettingsScreen
import com.example.capme.connect.ConnectionStore
import com.example.capme.connect.OkHttpStatusFetcher
import com.example.capme.connect.SharedPrefsStore
import com.example.capme.projects.ProjectListScreen
import com.example.capme.projects.ProjectsClient
import com.example.capme.projects.SessionCommands

private enum class Page { HOME, SETTINGS, CHANGE }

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
            val client = remember { ProjectsClient(scope) }
            val projectsState by client.state.collectAsState()
            DisposableEffect(current, page) {
                if (current != null && page == Page.HOME) client.start(current)
                onDispose { client.stop() }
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
                else -> ProjectListScreen(
                    projects = projectsState.projects,
                    onStart = { project, backend -> client.send(SessionCommands.start(project, backend)) },
                    onOpen = { id -> client.send(SessionCommands.open(id)) },
                    onSettings = { page = Page.SETTINGS },
                    openSessionId = { project -> projectsState.sessions[project.projectId] },
                )
            }
        }
    }
}
