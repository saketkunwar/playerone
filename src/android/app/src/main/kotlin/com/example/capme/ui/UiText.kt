package com.example.capme.ui

import com.example.capme.projects.BackendChoice
import com.example.capme.projects.LinkState
import java.util.Locale

/**
 * Plain words for everything a person sees on the phone, so that no internal enum name (KIRO_ACP, END_TURN,
 * GLANCEABLE_MOBILE, FAILED) reaches the screen. Pure functions, no Compose types.
 */

/** How a status is coloured. */
enum class StatusKind {
    OK, ACTIVE, WARN, BAD, NEUTRAL,

    /** The agent is working: green, with a pulsing dot. */
    WORKING,

    /** The agent finished its turn: blue. */
    DONE,
}

/** State of the connection chip. */
enum class LinkKind { ONLINE, CONNECTING, OFFLINE }

data class ConnectionBadge(val label: String, val kind: LinkKind)

object ConnectionBadges {
    /**
     * [everConnected] is true once the socket has been connected in this run, which turns "Connecting" into
     * "Reconnecting". A failure is "Offline".
     */
    fun of(link: LinkState, everConnected: Boolean): ConnectionBadge = when (link) {
        LinkState.Connected -> ConnectionBadge("Connected", LinkKind.ONLINE)
        LinkState.Connecting -> ConnectionBadge(if (everConnected) "Reconnecting" else "Connecting", LinkKind.CONNECTING)
        is LinkState.Failed -> ConnectionBadge("Offline", LinkKind.OFFLINE)
    }
}

object UiText {
    const val PROJECTS_EMPTY = "No projects yet. Create one on your desk."
    const val OFFLINE_HELP = "Cannot reach the backend. Check the network or Tailscale, then tap Retry."

    /** "KIRO_ACP" -> "Kiro acp"; unknown names still read as words. */
    fun humanize(raw: String): String {
        val words = raw.trim().replace('_', ' ').replace('-', ' ').lowercase(Locale.ROOT)
        return words.replaceFirstChar { it.titlecase(Locale.ROOT) }
    }

    /** Agent text without the markdown marks a phone does not render (`**bold**`, backticks, leading `#`). */
    fun plainText(raw: String): String =
        raw.replace("**", "").replace("__", "").replace("`", "").lines().joinToString("\n") { it.trimStart('#', ' ').ifEmpty { it } }

    fun backend(choice: BackendChoice): String = when (choice) {
        BackendChoice.KIRO_ACP -> "Kiro agent"
        BackendChoice.DIRECT -> "Direct model"
    }

    /**
     * The status of a session in plain words, the same words as the desk. A session with an open [hold]
     * (an action it ran without approval) shows "Review needed" unless it is working or has ended.
     */
    fun sessionStatus(raw: String?, hold: Int = 0): String {
        val status = raw?.trim().orEmpty()
        if (hold > 0 && status !in HOLD_EXEMPT) return "Review needed"
        return when (status) {
            "" -> "Starting"
            "STARTING" -> "Starting"
            "RUNNING" -> "Working"
            "WAITING_ON_USER", "AWAITING_APPROVAL" -> "Needs you"
            "IDLE" -> "Finished"
            "STALLED" -> "Stalled"
            "INTERRUPTED" -> "Interrupted"
            "SUSPENDED" -> "Sleeping"
            "ERROR" -> "Something went wrong"
            "FAILED" -> "Failed"
            "CLOSED" -> "Closed"
            else -> humanize(status)
        }
    }

    fun statusKind(raw: String?, hold: Int = 0): StatusKind {
        val status = raw?.trim().orEmpty()
        if (hold > 0 && status !in HOLD_EXEMPT) return StatusKind.WARN
        return when (status) {
            "RUNNING", "STARTING", "" -> StatusKind.WORKING
            "IDLE" -> StatusKind.DONE
            "WAITING_ON_USER", "AWAITING_APPROVAL", "STALLED", "INTERRUPTED" -> StatusKind.WARN
            "ERROR", "FAILED" -> StatusKind.BAD
            else -> StatusKind.NEUTRAL
        }
    }

    /** Statuses that keep their own label while a hold is open: working, failed or ended. */
    private val HOLD_EXEMPT = setOf("RUNNING", "STARTING", "FAILED", "ERROR", "CLOSED")

    /** Status line of a Project card: [session] is the raw status of its open session, or null when it has none. */
    fun projectStatus(session: String?, hold: Int = 0): String =
        if (session.isNullOrBlank()) "Ready" else sessionStatus(session, hold)

    fun projectStatusKind(session: String?, hold: Int = 0): StatusKind =
        if (session.isNullOrBlank()) StatusKind.NEUTRAL else statusKind(session, hold)

    fun renderCell(raw: String): String = when (raw) {
        "GLANCEABLE_MOBILE", "GLANCEABLE_DESKTOP" -> "Glance"
        "DEEP_AUDIT_MOBILE", "DEEP_AUDIT_DESKTOP" -> "Details"
        "KINETIC_MOBILE", "KINETIC_DESKTOP" -> "Hands-free"
        else -> humanize(raw)
    }

    fun stopReason(raw: String): String = when (raw) {
        "END_TURN" -> "Finished"
        "MAX_TOKENS", "MAX_TURN_REQUESTS" -> "Stopped: limit reached"
        "REFUSAL" -> "Declined by the agent"
        "CANCELLED" -> "Stopped"
        else -> humanize(raw)
    }

    /** An agent mode id such as `kiro_default` or `https://x/#plan` as a short label. */
    fun mode(raw: String): String = humanize(raw.substringAfterLast('#').substringAfterLast('/'))

    /** Kind of a pending action as the approval card names it. */
    fun actionKind(raw: String): String = when (raw) {
        "FILE_WRITE" -> "Write a file"
        "SHELL", "COMMAND", "EXECUTE", "BASH" -> "Run a command"
        "" -> "Action"
        else -> humanize(raw)
    }

    /** Wording for backend notice codes that people can act on; null means "no special wording". */
    fun knownNotice(code: String): String? = when (code) {
        "AGENT_LIMIT_REACHED" -> "Too many agent sessions are running. End one, then try again."
        else -> null
    }

    fun credits(v: Double): String = when {
        !v.isFinite() || v <= 0.0 -> "0"
        v < 0.01 -> "<0.01"
        v < 1.0 -> String.format(Locale.ROOT, "%.3f", v)
        else -> String.format(Locale.ROOT, "%.2f", v)
    }

    fun tokens(v: Double): String = when {
        !v.isFinite() || v <= 0.0 -> "0"
        v < 1_000 -> v.toLong().toString()
        v < 1_000_000 -> String.format(Locale.ROOT, "%.1fk", v / 1_000)
        else -> String.format(Locale.ROOT, "%.1fM", v / 1_000_000)
    }

    fun usageLine(credits: Double, tokens: Double, contextPercent: Double): String {
        val ctx = if (contextPercent.isFinite()) Math.round(contextPercent).toInt() else 0
        return "Credits ${credits(credits)} · Tokens ${tokens(tokens)} · Context $ctx%"
    }

    /**
     * Short form of a folder: the home folder becomes "~", and a path with more than two parts keeps its last two
     * ("/home/me/a/b/c" -> "…/b/c").
     */
    fun shortenPath(root: String): String {
        val trimmed = root.trim().trimEnd('/')
        if (trimmed.isEmpty()) return ""
        val home = Regex("^/(?:home|Users)/[^/]+").find(trimmed)
        val homeRelative = home != null
        val rest = if (home != null) trimmed.removePrefix(home.value) else trimmed
        val parts = rest.split('/').filter { it.isNotEmpty() }
        if (parts.size > 2) return "…/" + parts.takeLast(2).joinToString("/")
        val joined = parts.joinToString("/")
        return when {
            homeRelative -> if (joined.isEmpty()) "~" else "~/$joined"
            else -> "/$joined"
        }
    }
}
