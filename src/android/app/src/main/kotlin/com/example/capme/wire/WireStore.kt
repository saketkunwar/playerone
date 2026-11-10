package com.example.capme.wire

import com.example.data.model.Envelope

/** Store for unacknowledged outbound envelopes and processed inbound ids (Req 3.5, 3.8). */
interface WireStore {
    /** Append an outbound envelope; append order is send order. A repeated id is ignored. */
    suspend fun append(env: Envelope)

    /** Remove an acknowledged envelope. Unknown ids are ignored. */
    suspend fun remove(id: String)

    /** All journaled envelopes in original send order. */
    suspend fun list(): List<Envelope>

    suspend fun markProcessed(id: String)

    suspend fun hasProcessed(id: String): Boolean
}

class MemoryWireStore : WireStore {
    private val journal = LinkedHashMap<String, Envelope>()
    private val processed = HashSet<String>()

    override suspend fun append(env: Envelope) = synchronized(this) {
        if (!journal.containsKey(env.id)) journal[env.id] = env
    }

    override suspend fun remove(id: String) = synchronized(this) {
        journal.remove(id)
        Unit
    }

    override suspend fun list(): List<Envelope> = synchronized(this) { journal.values.toList() }

    override suspend fun markProcessed(id: String) = synchronized(this) {
        processed.add(id)
        Unit
    }

    override suspend fun hasProcessed(id: String): Boolean = synchronized(this) { processed.contains(id) }
}
