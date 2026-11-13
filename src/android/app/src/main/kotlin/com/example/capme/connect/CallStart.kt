package com.example.capme.connect

import com.example.capme.call.CapmeCallSession
import kotlinx.coroutines.CoroutineScope

/** Feeds the stored address and token into [CapmeCallSession.start] (design A13). */
suspend fun CapmeCallSession.start(scope: CoroutineScope, connection: Connection): Boolean =
    start(scope, connection.address, connection.token)
