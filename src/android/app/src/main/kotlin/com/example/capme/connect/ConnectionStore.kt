package com.example.capme.connect

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** A stored backend address and bearer token. [toString] never prints the token. */
class Connection(val address: String, val token: String) {
    override fun toString(): String = "Connection(address=$address, token=***)"
    override fun equals(other: Any?): Boolean = other is Connection && other.address == address && other.token == token
    override fun hashCode(): Int = address.hashCode() * 31 + token.hashCode()
}

/** Encrypts and decrypts the token. The Android implementation holds its key in the Keystore. */
interface TokenCipher {
    fun encrypt(plain: String): String
    /** Returns null if the ciphertext cannot be decrypted (for example the key was lost). */
    fun decrypt(encoded: String): String?
    /** Removes the key. */
    fun destroyKey()
}

/** Plain key-value storage, behind an interface so tests need no Android. */
interface KeyValueStore {
    fun getString(key: String): String?
    fun putStrings(values: Map<String, String>)
    fun clear()
}

/** AES-GCM with a cipher-generated random 12-byte IV prepended to the ciphertext, Base64 encoded. */
class AesGcmTokenCipher(
    private val keyProvider: () -> SecretKey,
    private val onDestroy: () -> Unit = {},
) : TokenCipher {
    override fun encrypt(plain: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // Keystore keys refuse a caller-supplied IV; let the cipher pick a random one and read it back.
        cipher.init(Cipher.ENCRYPT_MODE, keyProvider())
        val iv = cipher.iv
        check(iv.size == IV_BYTES) { "unexpected GCM IV length" }
        return Base64.getEncoder().encodeToString(iv + cipher.doFinal(plain.toByteArray(Charsets.UTF_8)))
    }

    override fun decrypt(encoded: String): String? = try {
        val raw = Base64.getDecoder().decode(encoded)
        if (raw.size <= IV_BYTES) null else {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, keyProvider(), GCMParameterSpec(TAG_BITS, raw.copyOfRange(0, IV_BYTES)))
            String(cipher.doFinal(raw, IV_BYTES, raw.size - IV_BYTES), Charsets.UTF_8)
        }
    } catch (_: Exception) {
        null
    }

    override fun destroyKey() = onDestroy()

    companion object {
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
        const val TAG_BITS = 128

        /** Cipher whose AES-256 key is generated in, and never leaves, the Android Keystore. */
        fun keystore(alias: String = "capme_connection_key"): AesGcmTokenCipher {
            val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            val provider = {
                (ks.getKey(alias, null) as? SecretKey) ?: KeyGenerator
                    .getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
                    .apply {
                        init(
                            KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                                .setKeySize(256)
                                .build(),
                        )
                    }
                    .generateKey()
            }
            return AesGcmTokenCipher(provider) { if (ks.containsAlias(alias)) ks.deleteEntry(alias) }
        }
    }
}

/** App-private SharedPreferences; the file is excluded from backup and device transfer in the manifest rules. */
class SharedPrefsStore(context: Context, name: String = FILE) : KeyValueStore {
    private val prefs = context.applicationContext.getSharedPreferences(name, Context.MODE_PRIVATE)
    override fun getString(key: String): String? = prefs.getString(key, null)
    override fun putStrings(values: Map<String, String>) {
        prefs.edit().apply { values.forEach { (k, v) -> putString(k, v) } }.commit()
    }
    override fun clear() { prefs.edit().clear().commit() }

    companion object { const val FILE = "capme_connection" }
}

/** Stores the backend address and the encrypted token (Req 16.6, 16.8). */
class ConnectionStore(private val prefs: KeyValueStore, private val cipher: TokenCipher) {
    /** The stored connection, or null if there is none or the token cannot be decrypted. */
    fun load(): Connection? {
        val address = prefs.getString(KEY_ADDRESS) ?: return null
        val encrypted = prefs.getString(KEY_TOKEN) ?: return null
        val token = cipher.decrypt(encrypted) ?: return null
        return Connection(address, token)
    }

    fun save(connection: Connection) {
        prefs.putStrings(mapOf(KEY_ADDRESS to connection.address, KEY_TOKEN to cipher.encrypt(connection.token)))
    }

    /** Removes the address, the encrypted token and the Keystore key. */
    fun delete() {
        prefs.clear()
        cipher.destroyKey()
    }

    private companion object {
        const val KEY_ADDRESS = "address"
        const val KEY_TOKEN = "token_enc"
    }
}
