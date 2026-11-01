package com.example.data.remote

/**
 * Holds the current bridge credentials for image hosts (Coil) so that authenticated
 * graph image requests never leak the token to unrelated hosts.
 */
object GraphAuth {
    @Volatile var token: String = ""
    @Volatile var baseUrl: String = ""
}
