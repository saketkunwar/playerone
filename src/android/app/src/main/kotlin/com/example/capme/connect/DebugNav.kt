package com.example.capme.connect

/** Screens a debug build can open straight from a launch intent, so that they can be photographed on the phone. */
enum class DebugScreen(val wire: String) {
    PROJECTS("projects"),
    SESSION("session"),
    SETTINGS("settings");

    companion object {
        fun fromWire(value: String?): DebugScreen? = entries.firstOrNull { it.wire == value?.trim()?.lowercase() }
    }
}

/**
 * `adb shell am start -n ai.capme.android/com.example.MainActivity --es capme_screen session --es capme_project "Evidence Desk"`
 * opens that screen. For `session`, the named Project's running session is opened; if it has none, one is started
 * (spends agent credit) only if [start] (`--es capme_start 1`); without it nothing is started. [prompt] is sent once as the first prompt of the opened session.
 */
data class DebugNav(val screen: DebugScreen, val project: String?, val prompt: String?, val start: Boolean = false)

object DebugNavParser {
    const val KEY_SCREEN = "capme_screen"
    const val KEY_PROJECT = "capme_project"
    const val KEY_PROMPT = "capme_prompt"
    const val KEY_START = "capme_start"

    /**
     * Release builds ([debuggable] false) always return null, so a crafted intent cannot navigate or start sessions.
     * An unknown screen, or `session` without a project name, also returns null.
     */
    fun parse(screen: String?, project: String?, prompt: String?, debuggable: Boolean, start: String? = null): DebugNav? {
        if (!debuggable) return null
        val target = DebugScreen.fromWire(screen) ?: return null
        val name = project?.trim()?.ifEmpty { null }
        if (target == DebugScreen.SESSION && name == null) return null
        return DebugNav(target, name, prompt?.trim()?.ifEmpty { null }, start?.trim() == "1")
    }

    /** The Project whose name equals [name], ignoring case, or null. */
    fun <T> pick(projects: List<T>, name: String, nameOf: (T) -> String): T? =
        projects.firstOrNull { nameOf(it).equals(name.trim(), ignoreCase = true) }
}
