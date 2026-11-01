package com.example.telecom

import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log

class VoiceBridgeConnectionService : ConnectionService() {
    private val tag = "VBConnectionService"

    companion object {
        var activeConnection: VoiceBridgeConnection? = null
        var onCallAnsweredListener: (() -> Unit)? = null
        var onCallRejectedListener: (() -> Unit)? = null
        var onCallDisconnectedListener: (() -> Unit)? = null
    }

    override fun onCreateIncomingConnection(
        connectionManagerPhoneAccount: PhoneAccountHandle?,
        request: ConnectionRequest?
    ): Connection {
        Log.i(tag, "onCreateIncomingConnection: request=$request")
        val connection = VoiceBridgeConnection()
        connection.connectionCapabilities = Connection.CAPABILITY_HOLD or Connection.CAPABILITY_SUPPORT_HOLD
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            connection.connectionProperties = Connection.PROPERTY_SELF_MANAGED
        }
        val extras = request?.extras
        val headline = extras?.getString("headline") ?: "BhasmasurCall Alert"
        connection.setCallerDisplayName("BhasmasurCall", TelecomManager.PRESENTATION_ALLOWED)
        connection.setAddress(Uri.fromParts("tel", "bhasmasurcall", null), TelecomManager.PRESENTATION_ALLOWED)
        connection.setRinging()
        activeConnection = connection
        return connection
    }

    override fun onCreateIncomingConnectionFailed(
        connectionManagerPhoneAccount: PhoneAccountHandle?,
        request: ConnectionRequest?
    ) {
        super.onCreateIncomingConnectionFailed(connectionManagerPhoneAccount, request)
        Log.w(tag, "onCreateIncomingConnectionFailed")
        activeConnection = null
    }

    override fun onCreateOutgoingConnection(
        connectionManagerPhoneAccount: PhoneAccountHandle?,
        request: ConnectionRequest?
    ): Connection {
        val connection = VoiceBridgeConnection()
        connection.setDialing()
        activeConnection = connection
        return connection
    }

    class VoiceBridgeConnection : Connection() {
        private val tag = "VoiceBridgeConnection"

        override fun onAnswer() {
            Log.i(tag, "onAnswer invoked")
            setActive()
            onCallAnsweredListener?.invoke()
        }

        override fun onReject() {
            Log.i(tag, "onReject invoked")
            setDisconnected(DisconnectCause(DisconnectCause.REJECTED))
            destroy()
            activeConnection = null
            onCallRejectedListener?.invoke()
        }

        override fun onDisconnect() {
            Log.i(tag, "onDisconnect invoked")
            setDisconnected(DisconnectCause(DisconnectCause.LOCAL))
            destroy()
            activeConnection = null
            onCallDisconnectedListener?.invoke()
        }

        override fun onSilence() {
            Log.i(tag, "onSilence invoked")
        }
    }
}
