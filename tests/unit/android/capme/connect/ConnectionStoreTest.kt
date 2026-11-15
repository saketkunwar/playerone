package com.example.capme.connect

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import io.kotest.matchers.shouldNotBe
import io.kotest.matchers.string.shouldNotContain
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

private class MemKv : KeyValueStore {
    val m = mutableMapOf<String, String>()
    override fun getString(key: String) = m[key]
    override fun putStrings(values: Map<String, String>) { m.putAll(values) }
    override fun clear() = m.clear()
}

private fun newKey(): SecretKey = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()

class ConnectionStoreTest : FunSpec({
    test("empty store loads null") {
        ConnectionStore(MemKv(), AesGcmTokenCipher({ newKey() })).load() shouldBe null
    }
    test("save then load round-trips; token is not stored in clear") {
        val kv = MemKv()
        val key = newKey()
        val store = ConnectionStore(kv, AesGcmTokenCipher({ key }))
        store.save(Connection("https://h", "secret-token"))
        store.load() shouldBe Connection("https://h", "secret-token")
        kv.m.values.forEach { it shouldNotContain "secret-token" }
        kv.m.size shouldBe 2
    }
    test("two encryptions of one token differ (random IV)") {
        val key = newKey()
        val c = AesGcmTokenCipher({ key })
        c.encrypt("a") shouldNotBe c.encrypt("a")
    }
    test("encrypt uses a cipher-generated 12-byte IV; IVs differ and the format is iv+ciphertext+tag") {
        val key = newKey()
        val c = AesGcmTokenCipher({ key })
        val a = java.util.Base64.getDecoder().decode(c.encrypt("token"))
        val b = java.util.Base64.getDecoder().decode(c.encrypt("token"))
        a.size shouldBe 12 + "token".length + 16
        a.copyOfRange(0, 12).toList() shouldNotBe b.copyOfRange(0, 12).toList()
        c.decrypt(java.util.Base64.getEncoder().encodeToString(a)) shouldBe "token"
    }
    test("tampered ciphertext or a different key decrypts to null") {
        val kv = MemKv()
        val key = newKey()
        ConnectionStore(kv, AesGcmTokenCipher({ key })).save(Connection("https://h", "tok"))
        ConnectionStore(kv, AesGcmTokenCipher({ newKey() })).load() shouldBe null
        val enc = kv.m.getValue("token_enc")
        val flipped = (if (enc[10] == 'A') 'B' else 'A').let { enc.substring(0, 10) + it + enc.substring(11) }
        AesGcmTokenCipher({ key }).decrypt(flipped) shouldBe null
        AesGcmTokenCipher({ key }).decrypt("not base64 !!") shouldBe null
        AesGcmTokenCipher({ key }).decrypt("AAAA") shouldBe null
    }
    test("delete removes address, token and key") {
        val kv = MemKv()
        var destroyed = false
        val key = newKey()
        val store = ConnectionStore(kv, AesGcmTokenCipher({ key }) { destroyed = true })
        store.save(Connection("https://h", "tok"))
        store.delete()
        kv.m.isEmpty() shouldBe true
        destroyed shouldBe true
        store.load() shouldBe null
    }
    test("Connection.toString hides the token") {
        Connection("https://h", "s3cr3t").toString() shouldNotContain "s3cr3t"
    }
})
