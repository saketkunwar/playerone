package com.example.capme.connect

import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.example.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Colours for the connect and settings screens, which are shown before any other screen exists. */
@Composable
private fun ConnectTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (isSystemInDarkTheme()) darkColorScheme() else lightColorScheme()) {
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) { content() }
    }
}

/** Reads the primary clip as text. The app never writes to the clipboard (Req 16.6). */
private fun readClipboardText(context: Context): String {
    val manager = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return ""
    val clip = manager.primaryClip ?: return ""
    if (clip.itemCount == 0) return ""
    return clip.getItemAt(0).coerceToText(context)?.toString().orEmpty()
}

private data class StatusLine(val text: String, val error: Boolean)

/**
 * Connect screen (Req 16.5): one Connect button that tests the connection and, only after a CONNECTED
 * result, hands the connection on to be saved. The masked token (Req 16.6) can be pasted from the clipboard.
 * Address and token move under "Advanced settings" once they are known.
 *
 * @param defaultAddress address to pre-fill when there is no stored connection (the debug build's default).
 * @param autoConnect run the connection test as soon as the screen appears (debug launch extras).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ConnectScreen(
    initial: Connection?,
    fetcher: StatusFetcher,
    onConnected: (Connection) -> Unit,
    modifier: Modifier = Modifier,
    defaultAddress: String = BuildConfig.CAPME_DEFAULT_ADDRESS,
    autoConnect: Boolean = false,
) {
    val context = LocalContext.current
    var address by remember { mutableStateOf(DefaultAddress.initial(initial?.address, defaultAddress)) }
    var token by remember { mutableStateOf(initial?.token.orEmpty()) }
    // Decided once from the start state, so a field does not jump while the user types in it.
    val layout = remember { ConnectLayout.of(DefaultAddress.isKnown(address), token.isNotBlank()) }
    var advancedOpen by rememberSaveable { mutableStateOf(false) }
    var showToken by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf<StatusLine?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    fun connect() {
        if (busy) return
        val base = BackendAddress.normalize(address)
        if (base == null) {
            status = StatusLine(ConnectMessages.ADDRESS_INVALID, error = true)
            if (layout.hasAdvanced) advancedOpen = true
            return
        }
        val secret = TokenInput.clean(token)
        busy = true
        status = StatusLine(ConnectMessages.TESTING, error = false)
        scope.launch {
            val result = withContext(Dispatchers.IO) { ConnectionTest.run(base, secret, fetcher) }
            busy = false
            status = StatusLine(ConnectMessages.describe(result), error = result != ConnectionResult.CONNECTED)
            if (result == ConnectionResult.CONNECTED) {
                onConnected(Connection(base, secret))
            } else if (layout.hasAdvanced && ConnectMessages.fieldToFix(result) != null) {
                advancedOpen = true
            }
        }
    }

    LaunchedEffect(autoConnect) { if (autoConnect) connect() }

    val addressField: @Composable () -> Unit = {
        OutlinedTextField(
            value = address,
            onValueChange = { address = it },
            label = { Text("Backend address (https://)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
        )
    }
    val tokenField: @Composable () -> Unit = {
        OutlinedTextField(
            value = token,
            onValueChange = { token = it },
            label = { Text("Bearer token") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
            visualTransformation = if (showToken) VisualTransformation.None else PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            trailingIcon = {
                TextButton(onClick = { showToken = !showToken }) { Text(if (showToken) "Hide" else "Show") }
            },
        )
        OutlinedButton(
            onClick = {
                val pasted = TokenInput.clean(readClipboardText(context))
                if (pasted.isEmpty()) {
                    status = StatusLine(ConnectMessages.CLIPBOARD_EMPTY, error = true)
                } else {
                    token = pasted
                    status = null
                }
            },
            modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
        ) { Text("Paste token") }
    }

    ConnectTheme {
        Scaffold(
            modifier = modifier,
            topBar = { TopAppBar(title = { Text("Connect to CAPME") }) },
            bottomBar = {
                // Pinned so that Connect and its result stay visible above the keyboard.
                Surface(
                    tonalElevation = 3.dp,
                    modifier = Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)),
                ) {
                    Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        status?.let {
                            Text(
                                it.text,
                                color = if (it.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                            )
                        }
                        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                        Button(
                            enabled = ConnectRules.canConnect(token, busy),
                            onClick = { connect() },
                            modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp),
                        ) { Text("Connect") }
                    }
                }
            },
        ) { inner ->
            Column(
                Modifier.fillMaxSize().padding(inner).verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("Link this phone to your CAPME backend with the access token from your desk.")
                if (layout.addressInline) addressField()
                if (layout.tokenInline) tokenField()
                if (layout.hasAdvanced) {
                    TextButton(onClick = { advancedOpen = !advancedOpen }) {
                        Text(if (advancedOpen) "Hide advanced settings" else "Advanced settings")
                    }
                    if (advancedOpen) {
                        if (!layout.addressInline) addressField()
                        if (!layout.tokenInline) tokenField()
                    } else if (!layout.addressInline) {
                        Text("Backend: ${address.trim()}", style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}

/** Settings entry (Req 16.8): change or delete the stored connection. The token is never shown. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ConnectionSettingsScreen(
    connection: Connection,
    onChange: () -> Unit,
    onDelete: () -> Unit,
    modifier: Modifier = Modifier,
    onBack: (() -> Unit)? = null,
    callBack: Boolean = true,
    onCallBack: (Boolean) -> Unit = {},
    voiceOn: Boolean = true,
    onVoiceOn: (Boolean) -> Unit = {},
) {
    ConnectTheme {
        Scaffold(modifier = modifier, topBar = {
            TopAppBar(
                title = { Text("Settings") },
                navigationIcon = { if (onBack != null) androidx.compose.material3.TextButton(onClick = onBack) { Text("Back") } },
            )
        }) { inner: PaddingValues ->
            Column(
                Modifier.fillMaxSize().padding(inner).verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("This phone is linked to this CAPME backend. Deleting the connection removes the stored token.")
                Text(connection.address, style = MaterialTheme.typography.titleMedium)
                Text("Token: ••••••••")
                androidx.compose.foundation.layout.Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("Call me back", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "Ring this phone when the agent needs an approval, is blocked, or needs a decision",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    androidx.compose.material3.Switch(checked = callBack, onCheckedChange = onCallBack)
                }
                androidx.compose.foundation.layout.Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("Voice output", style = MaterialTheme.typography.titleMedium)
                        Text(
                            "Read answers, approval requests and confirmations aloud. The text is always shown",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    androidx.compose.material3.Switch(checked = voiceOn, onCheckedChange = onVoiceOn)
                }
                Button(onClick = onChange, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("Change connection") }
                OutlinedButton(onClick = onDelete, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("Delete connection") }
            }
        }
    }
}
