package com.example.capme.alert

import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.MainActivity
import com.example.capme.ui.CapmeTheme
import com.example.capme.voice.VoiceOutput
import com.example.capme.voice.VoiceSettings

/**
 * The call-back screen: shown over the lock screen with the screen turned on. It always shows why the agent
 * needs the person, in text; it also says it aloud when voice output is on. It does not answer anything: Open
 * CAPME goes to the session, where the request is answered by tap or by voice.
 */
class NeedsYouActivity : ComponentActivity() {
    private var voice: VoiceOutput? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        val title = intent.getStringExtra(EXTRA_TITLE) ?: "CAPME needs you"
        val body = intent.getStringExtra(EXTRA_BODY) ?: "The agent is waiting for you."
        if (VoiceSettings.enabled(this)) {
            voice = VoiceOutput(this).also { v ->
                // The engine starts asynchronously; speak shortly after it is ready.
                window.decorView.postDelayed({ v.speak("$title. $body") }, 1200)
            }
        }
        setContent {
            CapmeTheme {
                Column(
                    Modifier.fillMaxSize().padding(24.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text("CAPME", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                    Text(title, style = MaterialTheme.typography.headlineMedium)
                    Text(body, style = MaterialTheme.typography.bodyLarge)
                    Button(
                        onClick = { open() },
                        modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp),
                    ) { Text("Open CAPME") }
                    OutlinedButton(
                        onClick = { dismiss() },
                        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp),
                    ) { Text("Later") }
                }
            }
        }
    }

    private fun open() {
        cancelNotification()
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
        finish()
    }

    private fun dismiss() {
        cancelNotification()
        finish()
    }

    private fun cancelNotification() {
        getSystemService(NotificationManager::class.java).cancel(7102)
    }

    override fun onDestroy() {
        voice?.shutdown()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_TITLE = "capme_alert_title"
        const val EXTRA_BODY = "capme_alert_body"

        fun intent(context: Context, text: CallBackText): Intent =
            Intent(context, NeedsYouActivity::class.java)
                .putExtra(EXTRA_TITLE, text.title)
                .putExtra(EXTRA_BODY, text.body)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}
