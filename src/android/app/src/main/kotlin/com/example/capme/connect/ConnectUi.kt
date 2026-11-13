package com.example.capme.connect

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private fun describe(result: ConnectionResult): String = when (result) {
    ConnectionResult.CONNECTED -> "Connected"
    ConnectionResult.UNREACHABLE -> "Unreachable: no network path to the backend"
    ConnectionResult.TLS_FAILED -> "TLS failed: the certificate was not accepted"
    ConnectionResult.TOKEN_REJECTED -> "Token rejected (HTTP 401)"
    ConnectionResult.NOT_CAPME -> "Not a CAPME backend"
}

/**
 * Connect screen (Req 16.5): address and masked token. Saving, and so leaving this screen,
 * happens only after a connection test returns CONNECTED. Used for first run and for changing a connection.
 */
@Composable
fun ConnectScreen(
    initial: Connection?,
    fetcher: StatusFetcher,
    onConnected: (Connection) -> Unit,
    modifier: Modifier = Modifier,
) {
    var address by remember { mutableStateOf(initial?.address ?: "https://") }
    var token by remember { mutableStateOf(initial?.token ?: "") }
    var status by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    Column(modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Connect to CAPME")
        OutlinedTextField(
            value = address,
            onValueChange = { address = it },
            label = { Text("Backend address (https://)") },
            singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
        )
        OutlinedTextField(
            value = token,
            onValueChange = { token = it },
            label = { Text("Bearer token") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
        )
        Button(
            enabled = !busy && token.isNotEmpty(),
            onClick = {
                val base = BackendAddress.normalize(address)
                if (base == null) {
                    status = "Only https:// addresses are accepted"
                    return@Button
                }
                busy = true
                status = "Testing..."
                scope.launch {
                    val result = withContext(Dispatchers.IO) { ConnectionTest.run(base, token, fetcher) }
                    busy = false
                    status = describe(result)
                    if (result == ConnectionResult.CONNECTED) onConnected(Connection(base, token))
                }
            },
        ) { Text("Test connection") }
        status?.let { Text(it) }
    }
}

/** Settings entry (Req 16.8): change or delete the stored connection. */
@Composable
fun ConnectionSettingsScreen(
    connection: Connection,
    onChange: () -> Unit,
    onDelete: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Connection")
        Text(connection.address)
        Text("Token: ••••••••")
        Button(onClick = onChange) { Text("Change connection") }
        OutlinedButton(onClick = onDelete) { Text("Delete connection") }
    }
}
