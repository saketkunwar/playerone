package com.example.capme.alert

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.example.MainActivity
import com.example.capme.connect.AesGcmTokenCipher
import com.example.capme.connect.ConnectionStore
import com.example.capme.connect.SharedPrefsStore
import com.example.capme.earcon.AgentCue
import com.example.capme.earcon.EarconCue
import com.example.capme.projects.ProjectsClient
import com.example.capme.wire.ClientId
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import java.util.UUID

/** The words of a call-back: what the phone shows and says when the agent needs the person. Pure. */
data class CallBackText(val title: String, val body: String) {
    val spoken: String get() = "$title. $body"

    companion object {
        /** Null for cues that never call the person (a finished turn, verified chimes). */
        fun of(cue: EarconCue, summary: String?, project: String?): CallBackText? {
            val where = project?.takeIf { it.isNotBlank() }?.let { " in $it" }.orEmpty()
            val detail = summary?.replace(Regex("\\s+"), " ")?.trim()?.take(140).orEmpty()
            return when (cue) {
                EarconCue.PROMPT_HITL -> CallBackText(
                    "Your approval is needed",
                    if (detail.isNotEmpty()) "The agent$where wants to: $detail" else "The agent$where is waiting for you to approve or decline.",
                )
                EarconCue.AGENT_FAILED -> CallBackText(
                    "The agent is blocked",
                    "The agent$where stopped because of a problem. Open CAPME to see what happened.",
                )
                EarconCue.ALERT_CONFLICT -> CallBackText(
                    "Something needs a decision",
                    "Sources disagree$where. Open CAPME to review the conflict.",
                )
                else -> null
            }
        }
    }
}

/** User choice stored on the phone: call me back when the agent needs me. On by default. */
object CallBackSettings {
    private const val FILE = "capme_alerts"
    private const val KEY = "call_back"

    fun enabled(context: Context): Boolean =
        context.applicationContext.getSharedPreferences(FILE, Context.MODE_PRIVATE).getBoolean(KEY, true)

    fun set(context: Context, value: Boolean) {
        context.applicationContext.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit().putBoolean(KEY, value).apply()
    }
}

/** True while the app is on screen: it plays its own earcons then, so the service stays quiet. */
object AppVisibility {
    @Volatile var foreground: Boolean = false
}

object CallBackChannels {
    const val WATCH = "capme_watch"
    const val NEEDS_YOU = "capme_needs_you"

    fun ensure(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(WATCH) == null) {
            nm.createNotificationChannel(
                NotificationChannel(WATCH, "Watching your agents", NotificationManager.IMPORTANCE_MIN).apply {
                    description = "Shown while CAPME waits in the background to call you back"
                    setShowBadge(false)
                },
            )
        }
        if (nm.getNotificationChannel(NEEDS_YOU) == null) {
            val ring = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            nm.createNotificationChannel(
                NotificationChannel(NEEDS_YOU, "Agent needs you", NotificationManager.IMPORTANCE_HIGH).apply {
                    description = "Rings when the agent needs an approval, is blocked, or needs a decision"
                    setSound(ring, AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).build())
                    enableVibration(true)
                    vibrationPattern = longArrayOf(0, 500, 300, 500, 300, 500)
                    lockscreenVisibility = Notification.VISIBILITY_PUBLIC
                },
            )
        }
    }
}

/**
 * Keeps one connection to the backend while the app is in the background, and calls the person back with a
 * full-screen call-style alert when the agent needs an approval, is blocked, or hits a conflict.
 * It never answers anything: it only tells the person. While the app is open, the app itself speaks.
 */
class AgentWatchService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var client: ProjectsClient? = null
    private val alerted = HashSet<String>()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        CallBackChannels.ensure(this)
        val ongoing = NotificationCompat.Builder(this, CallBackChannels.WATCH)
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setContentTitle("CAPME is watching your agents")
            .setContentText("It will call you if an approval or decision is needed")
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(WATCH_ID, ongoing, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(WATCH_ID, ongoing)
        }
        if (client == null) {
            val connection = ConnectionStore(SharedPrefsStore(this), AesGcmTokenCipher.keystore()).load()
            if (connection == null || !CallBackSettings.enabled(this)) {
                stopSelf()
                return START_NOT_STICKY
            }
            // Its own client id (derived from the app's), so it does not replace the app's connection.
            val watchId = UUID.nameUUIDFromBytes((ClientId.get(this) + "#watch").toByteArray()).toString()
            val c = ProjectsClient(scope, watchId) { cue -> onCue(cue) }
            client = c
            c.start(connection)
        }
        return START_STICKY
    }

    private fun onCue(cue: AgentCue) {
        if (AppVisibility.foreground || !CallBackSettings.enabled(this)) return
        if (!alerted.add(cue.key)) return
        val state = client?.sessions?.value
        val approval = state?.sessions?.values?.flatMap { e -> e.approvals.map { e to it } }?.firstOrNull { it.second["proposal_id"] == cue.key }
        val session = approval?.first
        // The gist of the approval CSP, not the raw template sentence (the commands and diffs stay in Details).
        val gist = state?.approvalGist(cue.key)?.headline ?: approval?.second?.get("summary") as? String
        val text = CallBackText.of(cue.cue, gist, session?.title) ?: return
        CallBackNotifier.call(this, text)
    }

    override fun onDestroy() {
        client?.stop()
        client = null
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val WATCH_ID = 7101

        fun start(context: Context) {
            if (CallBackSettings.enabled(context)) {
                ContextCompat.startForegroundService(context, Intent(context, AgentWatchService::class.java))
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, AgentWatchService::class.java))
        }
    }
}

object CallBackNotifier {
    private const val CALL_ID = 7102

    fun call(context: Context, text: CallBackText) {
        CallBackChannels.ensure(context)
        val open = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val full = PendingIntent.getActivity(
            context, 1,
            NeedsYouActivity.intent(context, text).addFlags(Intent.FLAG_ACTIVITY_NO_USER_ACTION),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val n = NotificationCompat.Builder(context, CallBackChannels.NEEDS_YOU)
            .setSmallIcon(android.R.drawable.sym_call_incoming)
            .setContentTitle(text.title)
            .setContentText(text.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text.body))
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(true)
            .setContentIntent(open)
            .setFullScreenIntent(full, true)
            .build()
        context.getSystemService(NotificationManager::class.java).notify(CALL_ID, n)
    }
}
