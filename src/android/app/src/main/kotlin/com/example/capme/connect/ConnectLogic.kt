package com.example.capme.connect

/** Which field a failed connection test points the user to. */
enum class ConnectField { ADDRESS, TOKEN }

/** Plain-language texts of the connect screen. None of them contains the token. */
object ConnectMessages {
    const val CONNECTED = "Connected"
    const val TESTING = "Connecting…"
    const val ADDRESS_INVALID = "The address must start with https://. Check it under Advanced settings."
    const val CLIPBOARD_EMPTY = "The clipboard is empty. Copy the token first, then tap Paste token."

    /** Text for a connection test outcome (Req 16.7). Each error says what to do next. */
    fun describe(result: ConnectionResult): String = when (result) {
        ConnectionResult.CONNECTED -> CONNECTED
        ConnectionResult.UNREACHABLE -> "Cannot reach the backend. Is the phone on the same network or Tailscale?"
        ConnectionResult.TLS_FAILED -> "The certificate was not accepted. Use the hostname, not the IP address."
        ConnectionResult.TOKEN_REJECTED -> "The token was not accepted. Paste it again."
        ConnectionResult.NOT_CAPME -> "That address answered, but it is not a CAPME backend. Check the address."
    }

    /** The field the user most likely has to correct after [result], or null if none. */
    fun fieldToFix(result: ConnectionResult): ConnectField? = when (result) {
        ConnectionResult.CONNECTED -> null
        ConnectionResult.TOKEN_REJECTED -> ConnectField.TOKEN
        ConnectionResult.UNREACHABLE, ConnectionResult.TLS_FAILED, ConnectionResult.NOT_CAPME -> ConnectField.ADDRESS
    }
}

/** When the Connect button can be pressed. The address is validated on press so that the error can be explained. */
object ConnectRules {
    fun canConnect(token: String, busy: Boolean): Boolean = !busy && token.isNotBlank()
}

/** Cleaning of pasted or launch-extra token text. */
object TokenInput {
    /** Removes surrounding whitespace, such as the newline that a copied token often carries. */
    fun clean(raw: String?): String = raw.orEmpty().trim()
}

/** Initial value of the address field. */
object DefaultAddress {
    const val PREFIX = "https://"

    /** The stored address if there is one, else the build's default address, else just the scheme. */
    fun initial(stored: String?, buildDefault: String): String {
        val keep = stored?.trim().orEmpty()
        if (keep.isNotEmpty()) return keep
        return buildDefault.trim().ifEmpty { PREFIX }
    }

    /** True if [address] is already a usable backend address, so the field need not be prominent. */
    fun isKnown(address: String): Boolean = BackendAddress.normalize(address) != null
}

/** Which fields stay in view and which move under "Advanced settings". Decided once, from the state at start. */
data class ConnectLayout(
    val addressInline: Boolean,
    val tokenInline: Boolean,
    val hasAdvanced: Boolean,
) {
    companion object {
        fun of(addressKnown: Boolean, tokenKnown: Boolean) = ConnectLayout(
            addressInline = !addressKnown,
            tokenInline = !tokenKnown,
            hasAdvanced = addressKnown || tokenKnown,
        )
    }
}

/** Address and token handed to a debug build by `adb shell am start --es capme_address ... --es capme_token ...`. */
data class LaunchExtras(val address: String, val token: String) {
    // Keep the token out of logs if this object is ever printed.
    override fun toString(): String = "LaunchExtras(address=$address, token=<hidden>)"
}

object LaunchExtrasParser {
    const val KEY_ADDRESS = "capme_address"
    const val KEY_TOKEN = "capme_token"

    /**
     * Release builds ([debuggable] false) always return null, so a crafted intent cannot fill or auto-run the
     * connection. A missing or blank token also returns null. A missing address falls back to [defaultAddress].
     */
    fun parse(address: String?, token: String?, debuggable: Boolean, defaultAddress: String): LaunchExtras? {
        if (!debuggable) return null
        val cleanToken = TokenInput.clean(token)
        if (cleanToken.isEmpty()) return null
        return LaunchExtras(DefaultAddress.initial(address, defaultAddress), cleanToken)
    }
}
