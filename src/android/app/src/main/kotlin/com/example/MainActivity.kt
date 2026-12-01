package com.example

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.statusBarsPadding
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
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import kotlinx.coroutines.delay
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.capme.connect.AesGcmTokenCipher
import com.example.capme.earcon.AgentEarconRuntime
import com.example.capme.connect.ConnectScreen
import com.example.capme.connect.Connection
import com.example.capme.connect.DebugNav
import com.example.capme.connect.DebugNavParser
import com.example.capme.connect.DebugScreen
import com.example.capme.connect.LaunchExtras
import com.example.capme.connect.LaunchExtrasParser
import com.example.capme.connect.ConnectionSettingsScreen
import com.example.capme.connect.ConnectionStore
import com.example.capme.connect.OkHttpStatusFetcher
import com.example.capme.connect.SharedPrefsStore
import com.example.capme.projects.ProjectListScreen
import com.example.capme.projects.LinkState
import com.example.capme.projects.ProjectsClient
import com.example.capme.wire.ClientId
import com.example.capme.alert.AgentWatchService
import com.example.capme.alert.AppVisibility
import com.example.capme.voice.VoiceSettings
import com.example.capme.voice.rememberVoiceInput
import com.example.capme.voice.rememberVoiceOutput
import com.example.capme.alert.CallBackNotifier
import com.example.capme.alert.CallBackSettings
import com.example.capme.alert.CallBackText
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
    private val askNotifications = registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { }

    override fun onStart() {
        super.onStart()
        AppVisibility.foreground = true
        // Started while the app is on screen (Android does not allow starting it from the background). The service keeps
        // its own connection and stays quiet while the app is visible; it calls the person when the app is not.
        AgentWatchService.start(this)
    }

    override fun onStop() {
        AppVisibility.foreground = false
        super.onStop()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED
        ) askNotifications.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        // Debug builds only: `--es capme_test_alert <seconds>` shows the call-back screen once after that delay, without
        // spending any agent credit. The delay gives time to lock the phone first.
        val testDelay = if (BuildConfig.DEBUG) intent?.getStringExtra("capme_test_alert")?.toLongOrNull() else null
        if (testDelay != null) {
            android.os.Handler(mainLooper).postDelayed({
                CallBackNotifier.call(applicationContext, CallBackText.of(com.example.capme.earcon.EarconCue.PROMPT_HITL, "write infra/deploy-note.txt", "Evidence Desk")!!)
            }, testDelay * 1000)
        }
        // Debug builds only: `adb shell am start ... --es capme_address <url> --es capme_token <value>` fills the
        // connect screen and connects. Release builds get null here. Read once, and drop the token from the Intent.
        val extras: LaunchExtras? = if (savedInstanceState == null) {
            LaunchExtrasParser.parse(
                intent?.getStringExtra(LaunchExtrasParser.KEY_ADDRESS),
                intent?.getStringExtra(LaunchExtrasParser.KEY_TOKEN),
                BuildConfig.DEBUG,
                BuildConfig.CAPME_DEFAULT_ADDRESS,
            )
        } else null
        intent?.removeExtra(LaunchExtrasParser.KEY_TOKEN)
        // Debug builds only: `--es capme_screen projects|session|settings [--es capme_project NAME] [--es capme_prompt TEXT]`.
        val debugNav: DebugNav? = if (savedInstanceState == null) {
            DebugNavParser.parse(
                intent?.getStringExtra(DebugNavParser.KEY_SCREEN),
                intent?.getStringExtra(DebugNavParser.KEY_PROJECT),
                intent?.getStringExtra(DebugNavParser.KEY_PROMPT),
                BuildConfig.DEBUG,
                intent?.getStringExtra(DebugNavParser.KEY_START),
            )
        } else null
        val store = ConnectionStore(SharedPrefsStore(this), AesGcmTokenCipher.keystore())
        val fetcher = OkHttpStatusFetcher()
        setContent { com.example.capme.ui.CapmeTheme {
            var connection by remember { mutableStateOf<Connection?>(store.load()) }
            // Saved, so a rebuild of the activity (process death, a setting the manifest does not cover) returns to the same page.
            var page by rememberSaveable {
                mutableStateOf(
                    when {
                        extras != null -> Page.CHANGE
                        debugNav?.screen == DebugScreen.SETTINGS -> Page.SETTINGS
                        else -> Page.HOME
                    },
                )
            }
            val current = connection
            var callBackOn by remember { mutableStateOf(CallBackSettings.enabled(this@MainActivity)) }
            // One saved choice for every spoken output. The text is always shown.
            var voiceOn by remember { mutableStateOf(VoiceSettings.enabled(this@MainActivity)) }
            val setVoiceOn: (Boolean) -> Unit = { voiceOn = it; VoiceSettings.set(this@MainActivity, it) }
            val scope = rememberCoroutineScope()
            val earcons = remember { AgentEarconRuntime(this@MainActivity) }
            DisposableEffect(earcons) { onDispose { earcons.release() } }
            val client = remember { ProjectsClient(scope, ClientId.get(this@MainActivity), earcons::onCue) }
            val linkState by client.link.collectAsState(LinkState.Connecting)
            val projectsState by client.state.collectAsState()
            val sessionsState by client.sessions.collectAsState()
            var sessionId by rememberSaveable { mutableStateOf<String?>(null) }
            val voiceOut = rememberVoiceOutput()
            val latestState by rememberUpdatedState(sessionsState)
            val latestSession by rememberUpdatedState(sessionId)
            // What is said while an approval is waiting answers it: the backend's resolver decides what it means.
            // Otherwise it is a prompt to the open session.
            val voiceIn = rememberVoiceInput { heard ->
                voiceOut.stop()
                if (latestState.sessions.values.any { it.approvals.isNotEmpty() }) client.voiceTranscript(heard)
                else latestSession?.let { client.prompt(it, heard) }
            }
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
            // Debug launch path: open the named Project's session once the Project list has arrived. A session is
            // started only with `--es capme_start 1`, because starting spends agent credit.
            val latestSessions by rememberUpdatedState(projectsState.sessions)
            LaunchedEffect(projectsState.projects) {
                val nav = debugNav ?: return@LaunchedEffect
                if (nav.screen != DebugScreen.SESSION || nav.project == null) return@LaunchedEffect
                val list = projectsState.projects ?: return@LaunchedEffect
                val project = DebugNavParser.pick(list, nav.project) { it.name } ?: return@LaunchedEffect
                // The running session arrives in `agent.session` just after the list: wait for it briefly.
                var existing: String? = null
                for (i in 0 until 20) {
                    existing = latestSessions[project.projectId]
                    if (existing != null) break
                    delay(250)
                }
                if (existing != null) {
                    client.open(existing)
                    sessionId = existing
                    page = Page.SESSION
                } else if (nav.start) {
                    starting = project.projectId to null
                    client.send(SessionCommands.start(project, project.defaultBackend))
                }
            }
            var debugPrompted by remember { mutableStateOf(false) }
            LaunchedEffect(sessionId, sessionsState.sessions, debugPrompted) {
                val nav = debugNav ?: return@LaunchedEffect
                val id = sessionId ?: return@LaunchedEffect
                if (debugPrompted || nav.prompt == null || sessionsState.sessions[id] == null) return@LaunchedEffect
                debugPrompted = true
                client.prompt(id, nav.prompt)
            }
            // Approval requests and read-backs: always shown as text; spoken, and then listened for, only when voice
            // output is on. The call-back service does the same while the app is in the background.
            var lastApproval by rememberSaveable { mutableStateOf<String?>(null) }
            val gist = sessionsState.latestApprovalGist()
            LaunchedEffect(gist?.messageId) {
                val g = gist ?: return@LaunchedEffect
                if (g.messageId == lastApproval) return@LaunchedEffect
                lastApproval = g.messageId
                if (!voiceOn || !AppVisibility.foreground) return@LaunchedEffect
                voiceOut.speak(g.spoken, onDone = {
                    val waiting = latestState.sessions.values.any { s ->
                        s.approvals.any { it["proposal_id"] == g.proposalId && (it["allowed_surfaces"] as? List<*>)?.contains("VOICE") == true }
                    }
                    if (waiting && voiceOn) voiceIn.start()
                })
            }
            LaunchedEffect(sessionsState.notice, sessionsState.noticeText) {
                if (sessionsState.notice != "VOICE_CONFIRM" && sessionsState.notice != "VOICE_SAY") return@LaunchedEffect
                val text = sessionsState.noticeText ?: return@LaunchedEffect
                if (voiceOn && AppVisibility.foreground) voiceOut.speak(text, onDone = { if (voiceOn && latestState.sessions.values.any { it.approvals.isNotEmpty() }) voiceIn.start() })
            }
            val waitingForAnswer = sessionsState.sessions.values.any { it.approvals.isNotEmpty() }
            LaunchedEffect(waitingForAnswer) {
                if (!waitingForAnswer) {
                    voiceIn.stop()
                    if (sessionsState.notice == "VOICE_CONFIRM" || sessionsState.notice == "VOICE_SAY") client.clearNotice()
                }
            }
            Box(Modifier.fillMaxSize()) {
            when {
                current == null || page == Page.CHANGE -> ConnectScreen(
                    initial = extras?.let { Connection(it.address, it.token) } ?: current,
                    autoConnect = extras != null,
                    fetcher = fetcher,
                    onConnected = { store.save(it); connection = it; page = Page.HOME },
                )
                page == Page.SETTINGS -> ConnectionSettingsScreen(
                    connection = current,
                    onChange = { page = Page.CHANGE },
                    onBack = { page = Page.HOME },
                    callBack = callBackOn,
                    voiceOn = voiceOn,
                    onVoiceOn = setVoiceOn,
                    onCallBack = { callBackOn = it; CallBackSettings.set(this@MainActivity, it); if (it) AgentWatchService.start(this@MainActivity) else AgentWatchService.stop(this@MainActivity) },
                    onDelete = { store.delete(); connection = null; page = Page.HOME },
                )
                page == Page.SESSION && sessionId != null -> Box {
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
                        voiceIn = voiceIn,
                        voiceOut = voiceOut,
                        voiceOn = voiceOn,
                        onVoiceOn = setVoiceOn,
                    )
                }
                else -> Box { ProjectListScreen(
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
                    sessionStatus = { project -> projectsState.sessions[project.projectId]?.let { sessionsState.sessions[it]?.status } },
                    sessionHold = { project -> projectsState.sessions[project.projectId]?.let { sessionsState.sessions[it]?.hold } ?: 0 },
                ) }
            }
            if (voiceIn.listening || voiceIn.message != null) {
                // Listening is always visible, on every page.
                androidx.compose.material3.Surface(
                    modifier = Modifier.align(androidx.compose.ui.Alignment.TopCenter).fillMaxWidth().statusBarsPadding(),
                    tonalElevation = 6.dp,
                    color = androidx.compose.material3.MaterialTheme.colorScheme.primaryContainer,
                ) {
                    androidx.compose.material3.Text(
                        voiceIn.message ?: voiceIn.partial.ifBlank { "Listening... say approve or decline" },
                        modifier = Modifier.padding(16.dp),
                    )
                }
            }
            }
        } }
    }
}
