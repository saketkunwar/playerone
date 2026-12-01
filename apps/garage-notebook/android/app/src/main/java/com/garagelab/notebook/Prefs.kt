package com.garagelab.notebook

import android.content.Context

/**
 * The only things the phone stores: the address of the notebook server, the chosen project (its id
 * and name, for the title) and the kind of project to offer when making a new one.
 */
object Prefs {
    // 10.0.2.2 is the host machine as seen from the Android emulator.
    const val DEFAULT_SERVER = "http://10.0.2.2:8000"
    private const val FILE = "notebook"
    private const val KEY_SERVER = "server_url"
    private const val KEY_PROFILE = "profile_id"
    private const val KEY_PROJECT = "project_id"
    private const val KEY_PROJECT_NAME = "project_name"

    /** The server's default project type, used until one is chosen. */
    const val DEFAULT_PROFILE = "electronics"

    fun profileId(context: Context): String =
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE)
            .getString(KEY_PROFILE, DEFAULT_PROFILE) ?: DEFAULT_PROFILE

    fun saveProfileId(context: Context, id: String) {
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE)
            .edit().putString(KEY_PROFILE, id.trim()).apply()
    }

    /** The chosen project's id, or empty when none has been chosen yet. */
    fun projectId(context: Context): String =
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).getString(KEY_PROJECT, "") ?: ""

    fun projectName(context: Context): String =
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).getString(KEY_PROJECT_NAME, "") ?: ""

    fun saveProject(context: Context, id: String, name: String) {
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE)
            .edit().putString(KEY_PROJECT, id.trim()).putString(KEY_PROJECT_NAME, name.trim()).apply()
    }

    fun serverUrl(context: Context): String =
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE)
            .getString(KEY_SERVER, DEFAULT_SERVER) ?: DEFAULT_SERVER

    fun saveServerUrl(context: Context, url: String) {
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE)
            .edit().putString(KEY_SERVER, url.trim()).apply()
    }
}
