package com.example.voice

import android.content.Context
import android.util.Log
import com.example.data.model.IceCandidatePayload
import com.example.data.model.IcePatchPayload
import com.example.data.model.SdpOfferPayload
import com.example.data.remote.BridgeApiClient
import com.example.data.remote.VoiceBridgeApiService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeout
import org.webrtc.AudioSource
import org.webrtc.AudioTrack
import org.webrtc.IceCandidate
import org.webrtc.MediaConstraints
import org.webrtc.MediaStreamTrack
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.RtpReceiver
import org.webrtc.RtpTransceiver
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription
import java.util.UUID
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

enum class RtcState { IDLE, CONNECTING, CONNECTED, FAILED }

/**
 * Full-duplex voice to the bridge over SmallWebRTC signaling:
 * POST /api/offer {sdp,type} -> {sdp,type,pc_id}, then PATCH /api/offer
 * trickle candidates. aiortc embeds its candidates in the answer, so the
 * PATCH path is ours only. Mic follows VoiceCallService mute/PTT state.
 */
class BridgeRtcClient(
    private val context: Context,
    private val scope: CoroutineScope
) {
    private val tag = "BridgeRtc"

    private val _state = MutableStateFlow(RtcState.IDLE)
    val state: StateFlow<RtcState> = _state.asStateFlow()

    private var factory: PeerConnectionFactory? = null
    private var peer: PeerConnection? = null
    private var audioSource: AudioSource? = null
    private var audioTrack: AudioTrack? = null
    private var micJob: Job? = null
    private var connectedSignal = kotlinx.coroutines.CompletableDeferred<Unit>()
    private val pendingCandidates = mutableListOf<IceCandidate>()
    private var pcId: String? = null
    private var api: VoiceBridgeApiService? = null

    private fun ensureFactory() {
        if (factory != null) return
        val initOptions = PeerConnectionFactory.InitializationOptions.builder(context)
            .setEnableInternalTracer(false)
            .createInitializationOptions()
        PeerConnectionFactory.initialize(initOptions)
        val adm = org.webrtc.audio.JavaAudioDeviceModule.builder(context)
            .setUseHardwareAcousticEchoCanceler(true)
            .setUseHardwareNoiseSuppressor(true)
            .createAudioDeviceModule()
        factory = PeerConnectionFactory.builder()
            .setAudioDeviceModule(adm)
            .createPeerConnectionFactory()
    }

    suspend fun join(baseUrl: String, token: String): Boolean {
        leave()
        _state.value = RtcState.CONNECTING
        connectedSignal = kotlinx.coroutines.CompletableDeferred()
        return try {
            ensureFactory()
            val service = BridgeApiClient.api(baseUrl, token) ?: run {
                _state.value = RtcState.FAILED
                return false
            }
            api = service
            val f = factory ?: run { _state.value = RtcState.FAILED; return false }
            val rtcConfig = PeerConnection.RTCConfiguration(
                listOf(
                    PeerConnection.IceServer.builder("stun:stun.l.google.com:19302")
                        .createIceServer()
                )
            )
            val constraints = MediaConstraints().apply {
                mandatory.add(MediaConstraints.KeyValuePair("OfferToReceiveAudio", "true"))
            }
            val observer = object : PeerConnection.Observer {
                override fun onIceCandidate(c: IceCandidate) {
                    scope.launch(Dispatchers.IO) { sendCandidate(c) }
                }
                override fun onConnectionChange(newState: PeerConnection.PeerConnectionState) {
                    Log.i(tag, "connection: $newState")
                    when (newState) {
                        PeerConnection.PeerConnectionState.CONNECTED -> {
                            _state.value = RtcState.CONNECTED
                            if (!connectedSignal.isCompleted) connectedSignal.complete(Unit)
                        }
                        PeerConnection.PeerConnectionState.FAILED,
                        PeerConnection.PeerConnectionState.CLOSED -> {
                            if (_state.value == RtcState.CONNECTING) {
                                _state.value = RtcState.FAILED
                                if (!connectedSignal.isCompleted) {
                                    connectedSignal.completeExceptionally(RuntimeException("pc $newState"))
                                }
                            }
                        }
                        else -> {}
                    }
                }
                override fun onAddTrack(receiver: RtpReceiver, streams: Array<out org.webrtc.MediaStream>) {
                    (receiver.track() as? AudioTrack)?.setEnabled(true)
                }
                override fun onIceGatheringChange(s: PeerConnection.IceGatheringState) {
                    if (s == PeerConnection.IceGatheringState.COMPLETE) {
                        scope.launch(Dispatchers.IO) { sendEndOfCandidates() }
                    }
                }
                override fun onSignalingChange(s: PeerConnection.SignalingState) {}
                override fun onIceConnectionChange(s: PeerConnection.IceConnectionState) {}
                override fun onIceConnectionReceivingChange(b: Boolean) {}
                override fun onIceCandidatesRemoved(c: Array<out IceCandidate>) {}
                override fun onAddStream(s: org.webrtc.MediaStream) {}
                override fun onRemoveStream(s: org.webrtc.MediaStream) {}
                override fun onDataChannel(d: org.webrtc.DataChannel) {}
                override fun onRenegotiationNeeded() {}
                override fun onTrack(t: RtpTransceiver) {}
            }
            val pc = f.createPeerConnection(rtcConfig, observer) ?: run {
                _state.value = RtcState.FAILED
                return false
            }
            peer = pc

            val audioConstraints = MediaConstraints().apply {
                mandatory.add(MediaConstraints.KeyValuePair("googEchoCancellation", "true"))
                mandatory.add(MediaConstraints.KeyValuePair("googNoiseSuppression", "true"))
                mandatory.add(MediaConstraints.KeyValuePair("googAutoGainControl", "true"))
            }
            audioSource = f.createAudioSource(audioConstraints)
            audioTrack = f.createAudioTrack("ARDAMSa0_${UUID.randomUUID()}", audioSource).also {
                it.setEnabled(true)
            }
            pc.addTrack(audioTrack, listOf("ARDAMS"))
            watchMicState()

            val offer = awaitCreateOffer(pc, constraints)
            awaitSetLocal(pc, offer)
            val resp = service.webrtcOffer(SdpOfferPayload(sdp = offer.description, type = "offer"))
            val answer = resp.body()
            if (!resp.isSuccessful || answer == null) {
                Log.w(tag, "offer rejected: ${resp.code()}")
                _state.value = RtcState.FAILED
                leave()
                return false
            }
            pcId = answer.pcId
            awaitSetRemote(pc, SessionDescription(SessionDescription.Type.ANSWER, answer.sdp))
            flushCandidates()
            withTimeout(20_000) { connectedSignal.await() }
            _state.value == RtcState.CONNECTED
        } catch (e: TimeoutCancellationException) {
            Log.w(tag, "rtc connect timeout")
            _state.value = RtcState.FAILED
            leave()
            false
        } catch (e: Exception) {
            Log.w(tag, "rtc join failed: ${e.message}")
            _state.value = RtcState.FAILED
            leave()
            false
        }
    }

    fun leave() {
        micJob?.cancel()
        micJob = null
        pendingCandidates.clear()
        pcId = null
        try {
            peer?.close()
            peer?.dispose()
        } catch (e: Exception) {
            Log.w(tag, "pc close: ${e.message}")
        }
        peer = null
        try {
            audioTrack?.setEnabled(false)
            audioTrack?.dispose()
            audioSource?.dispose()
        } catch (e: Exception) {
            Log.w(tag, "audio dispose: ${e.message}")
        }
        audioTrack = null
        audioSource = null
        if (_state.value != RtcState.IDLE) _state.value = RtcState.IDLE
    }

    private fun watchMicState() {
        micJob?.cancel()
        micJob = scope.launch(Dispatchers.Main) {
            VoiceCallService.voiceState.collect { vs ->
                val enabled = !vs.isMuted && (!vs.isPushToTalk || vs.isPushingToTalk)
                try {
                    audioTrack?.setEnabled(enabled)
                } catch (e: Exception) {
                    Log.w(tag, "mic toggle: ${e.message}")
                }
            }
        }
    }

    private suspend fun sendCandidate(c: IceCandidate) {
        val id = pcId
        val service = api
        if (id == null || service == null) {
            pendingCandidates.add(c)
            return
        }
        try {
            service.webrtcPatch(
                IcePatchPayload(
                    pcId = id,
                    candidates = listOf(
                        IceCandidatePayload(
                            candidate = c.sdp,
                            sdpMid = c.sdpMid,
                            sdpMLineIndex = c.sdpMLineIndex
                        )
                    )
                )
            )
        } catch (e: Exception) {
            Log.w(tag, "patch candidate failed: ${e.message}")
        }
    }

    private suspend fun flushCandidates() {
        val id = pcId ?: return
        val service = api ?: return
        if (pendingCandidates.isEmpty()) return
        val batch = pendingCandidates.map {
            IceCandidatePayload(candidate = it.sdp, sdpMid = it.sdpMid, sdpMLineIndex = it.sdpMLineIndex)
        }
        pendingCandidates.clear()
        try {
            service.webrtcPatch(IcePatchPayload(pcId = id, candidates = batch))
        } catch (e: Exception) {
            Log.w(tag, "patch flush failed: ${e.message}")
        }
    }

    private suspend fun sendEndOfCandidates() {
        val id = pcId ?: return
        val service = api ?: return
        try {
            service.webrtcPatch(
                IcePatchPayload(
                    pcId = id,
                    candidates = listOf(IceCandidatePayload(candidate = "", sdpMid = "", sdpMLineIndex = 0))
                )
            )
        } catch (e: Exception) {
            Log.w(tag, "patch end-of-candidates failed: ${e.message}")
        }
    }

    private suspend fun awaitCreateOffer(pc: PeerConnection, c: MediaConstraints): SessionDescription =
        suspendCancellableCoroutine { cont ->
            pc.createOffer(object : SdpObserver {
                override fun onCreateSuccess(d: SessionDescription) {
                    if (cont.isActive) cont.resume(d)
                }
                override fun onCreateFailure(s: String) {
                    if (cont.isActive) cont.resumeWithException(RuntimeException("offer: $s"))
                }
                override fun onSetSuccess() {}
                override fun onSetFailure(s: String) {}
            }, c)
        }

    private suspend fun awaitSetLocal(pc: PeerConnection, d: SessionDescription): Unit =
        suspendCancellableCoroutine { cont ->
            pc.setLocalDescription(object : SdpObserver {
                override fun onSetSuccess() {
                    if (cont.isActive) cont.resume(Unit)
                }
                override fun onSetFailure(s: String) {
                    if (cont.isActive) cont.resumeWithException(RuntimeException("setLocal: $s"))
                }
                override fun onCreateSuccess(d: SessionDescription) {}
                override fun onCreateFailure(s: String) {}
            }, d)
        }

    private suspend fun awaitSetRemote(pc: PeerConnection, d: SessionDescription): Unit =
        suspendCancellableCoroutine { cont ->
            pc.setRemoteDescription(object : SdpObserver {
                override fun onSetSuccess() {
                    if (cont.isActive) cont.resume(Unit)
                }
                override fun onSetFailure(s: String) {
                    if (cont.isActive) cont.resumeWithException(RuntimeException("setRemote: $s"))
                }
                override fun onCreateSuccess(d: SessionDescription) {}
                override fun onCreateFailure(s: String) {}
            }, d)
        }
}
