package com.example.telecom

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

class VoiceCallReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action
        Log.i("VoiceCallReceiver", "Received action: $action")
        val callManager = VoiceBridgeCallManager.get(context)
        when (action) {
            VoiceBridgeCallManager.ACTION_ANSWER -> {
                callManager.answerCall()
            }
            VoiceBridgeCallManager.ACTION_DECLINE -> {
                callManager.declineCall()
            }
            VoiceBridgeCallManager.ACTION_END_CALL -> {
                callManager.endCall()
            }
        }
    }
}
