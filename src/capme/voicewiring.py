"""Voice turn wiring (task 21.1; Req 4.6, 4.7, 6.4, 13.8, 14.5, 15.9, 15.12 to 15.14).

``VoiceTurns`` joins the pieces built in tasks 18 to 20 to the live app:

* a release hook (chained after the desk hook) that tells the ``KineticRenderer`` and the
  ``VoiceIntentResolver`` about the new CSP and calls ``AudioAdapter.speak_csp``;
* the ``say`` the CSP_Pipeline uses for "Pinned for desk" (Req 13.8);
* the ``control`` handler: stop cancels the session's running turns, pause and resume reach the
  adapter (Req 4.6, 4.7);
* the collaborators the resolver expects: a turn starter, the Mutation_Risk_Gate (voice answers go
  through ``DeskHitl.on_answer``), the Mode_Detector, the ledger and the Feedback_Router.

The audio session client is the phone: ``on_client_connect`` binds the newest ``android``
connection. The Feedback_Router does not exist yet (task 27); ``PendingFeedbackRouter`` records
what it would have received. A MEDIUM proposal approved by voice is still rejected by the gate:
the Double_Confirmation_Dialogue is not connected to it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any
from uuid import UUID

from capme.audio.adapter import SPEAKING_CELLS, AudioAdapter, VoiceBridgeShim
from capme.bridge.events import CognitiveMode, Control, Notice, TextInput, VoiceTranscript
from capme.bridge.mode_detector import render_cell_for
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.bridge.kinetic_renderer import KineticRenderer
from capme.csp.models import CSP, RenderCell
from capme.hitl.voice_confirm import VOICE_CONFIRM_CODE, VoiceConfirmations
from capme.jev import callsites
from capme.voice.intent import VoiceIntentResolver

if TYPE_CHECKING:
    from capme.deskhitl import DeskHitl
    from capme.textslice import TextSlice

log = logging.getLogger(__name__)


@dataclass
class _Transcript:
    """What the resolver reads of a transcript (``TranscriptLike``)."""

    text: str
    turn_seq: int
    during_bot: bool = False

PINNED_SPEECH_KEY_PREFIX = "pinned_for_desk:"
ReleaseHook = Callable[[CSP, UUID], Awaitable[None]]


class PendingFeedbackRouter:
    """Stands in for the Feedback_Router (task 27): keeps what the resolver passed on."""

    def __init__(self) -> None:
        self.received: list[str] = []

    async def from_natural_language(self, text: str) -> None:
        self.received.append(text)
        log.warning("INLINE_FEEDBACK received but the Feedback_Router is not built yet (task 27)")


class _DeskLedger:
    """Reaches the desk's ledger at call time (the desk is bound after construction)."""

    def __init__(self, voice: VoiceTurns) -> None:
        self._voice = voice

    async def create(self, **kwargs: Any) -> Any:
        desk = self._voice.desk
        if desk is None:
            raise RuntimeError("no ledger: the desk wiring is not attached")
        return await desk.ledger.create(**kwargs)


class _ClientVoice:
    """The ``voice_gateway`` of the resolver (what it says: "Say again?", "Nothing is pending right now.")."""

    def __init__(self, turns: VoiceTurns) -> None:
        self._turns = turns

    async def say(self, text: str, key: str) -> None:
        await self._turns._say_to_client(text, key, "VOICE_SAY")


class VoiceTurns:
    def __init__(
        self,
        bridge: CapmeBridge,
        settings: object | None = None,
        *,
        classifier: Callable[..., Any] | None = None,
        feedback_router: Any = None,
    ) -> None:
        self._bridge = bridge
        self.classifier = classifier if classifier is not None else callsites.call
        self.feedback = feedback_router if feedback_router is not None else PendingFeedbackRouter()
        self.adapter = AudioAdapter(
            bridge, settings, forward=self._forward, cancel_turn=self._cancel_turns
        )
        self.shim = VoiceBridgeShim(self.adapter)
        self.renderer = KineticRenderer()
        self.resolver: VoiceIntentResolver | None = None
        self.desk: DeskHitl | None = None
        self._slice: TextSlice | None = None
        self._conn: ClientConnection | None = None
        self._reply_conn: ClientConnection | None = None
        self._turn_seq = 0
        #: Voice approval of MEDIUM proposals (Req 13.11); the read-back goes to the client as a notice.
        self.confirmations = VoiceConfirmations(self._say_readback, lambda: self._turn_seq)
        bridge.register(Control, self.on_control)
        bridge.register(VoiceTranscript, self.on_voice_transcript, "voice.transcript")
        bridge.connect_hooks.append(self.on_client_connect)

    # --- wiring ---------------------------------------------------------------------------

    def bind(self, text_slice: TextSlice, desk: DeskHitl | None) -> None:
        self._slice = text_slice
        self.desk = desk

    def bind_audio_client(self, conn: ClientConnection) -> None:
        """Make ``conn`` the audio session client and give it a fresh resolver."""
        previous = self.resolver
        self._conn = conn
        self.adapter.bind(conn)
        self.resolver = VoiceIntentResolver(
            self.classifier,
            _ClientVoice(self),
            self,
            self,
            self,
            self.feedback,
            _DeskLedger(self),
            self.renderer,
            session_id=conn.session_id,
            conn=conn,
        )
        if previous is not None and previous.active_csp is not None:
            # The phone has more than one connection (the app and its call-back service): what was
            # last shown stays the context of what is said next.
            self.resolver.on_release(previous.active_csp)

    async def on_client_connect(self, conn: ClientConnection) -> None:
        if conn.client_type == "android":
            self.bind_audio_client(conn)

    def chain_release(self, previous: ReleaseHook | None) -> ReleaseHook:
        async def release(csp: CSP, session_id: UUID) -> None:
            if previous is not None:
                await previous(csp, session_id)
            await self.on_release(csp, session_id)

        return release

    # --- release (design "Release": audio.speak_csp, kinetic_renderer.on_release) -----------

    async def on_release(self, csp: CSP, session_id: UUID) -> None:
        resolver = self.resolver
        if resolver is not None and resolver.session_id == session_id:
            resolver.on_release(csp)
            await self.renderer.on_release(csp)
        await self.adapter.speak_csp(csp, self._audio_cell(session_id), session_id=session_id)

    async def on_agent_release(self, csp: CSP) -> None:
        """An agent approval CSP went to every client: it becomes the context of the next thing said.

        It is not spoken here: the audio call does not exist for agent sessions, and each client reads the
        spoken projection with its own voice when the person has voice output on.
        """
        if self.resolver is not None:
            self.resolver.on_release(csp)
            await self.renderer.on_release(csp)

    def _audio_cell(self, session_id: UUID) -> RenderCell | None:
        conn = self._conn
        if conn is not None and conn.session_id == session_id:
            return render_cell_for(conn.cognitive_mode, conn.device_class)
        for other in self._bridge.connections():
            if other.session_id != session_id:
                continue
            cell = render_cell_for(other.cognitive_mode, other.device_class)
            if cell in SPEAKING_CELLS:
                return cell
        return None

    async def say_pinned(self, text: str) -> None:
        """"Pinned for desk" (Req 13.8): unique key, so the SpeechQueue never de-duplicates it."""
        from uuid import uuid4

        await self.adapter.say(text, PINNED_SPEECH_KEY_PREFIX + str(uuid4()))

    # --- control (Req 4.6, 4.7) ---------------------------------------------------------------

    async def on_control(self, conn: ClientConnection, payload: Control) -> None:
        if payload.action in ("stop", "pause", "resume"):
            await self.adapter.on_control(conn.session_id, payload.action)

    async def _cancel_turns(self, session_id: UUID) -> None:
        if self._slice is not None:
            await self._slice.cancel_turns(session_id)

    # --- transcripts ----------------------------------------------------------------------

    async def on_voice_transcript(self, conn: ClientConnection, payload: VoiceTranscript) -> None:
        """The phone's own speech recognition: resolved like a transcript from the audio call."""
        if conn.client_type != "android":
            return
        self._turn_seq += 1
        self._reply_conn = conn
        log.warning("voice.transcript #%d: %r", self._turn_seq, payload.text[:80])  # visible in the backend log
        if self.resolver is None or self._conn is not conn:
            self.bind_audio_client(conn)
        # Through the AudioAdapter, as a transcript from the audio call: a stop phrase is handled there (Req 4.6)
        # and never reaches the classifier, and a digest request is told apart (Req 4.8).
        await self.adapter.on_transcript(_Transcript(payload.text, self._turn_seq))

    async def _say_readback(self, text: str, key: str) -> None:
        await self._say_to_client(text, key, VOICE_CONFIRM_CODE)

    async def _say_to_client(self, text: str, key: str, code: str) -> None:
        """Speak through the audio call when there is one; otherwise send the words to the phone, which shows
        them and reads them with its own voice when voice output is on."""
        if await self.adapter.say(text, key):
            return
        conn = self._reply_conn
        if conn is not None:
            await self._bridge.send(conn, "notice", Notice(code=code, text=text))

    async def _forward(self, transcript: Any, digest: bool) -> None:
        resolver = self.resolver
        if resolver is None:
            return
        self._refresh_pending(resolver)
        await resolver.resolve(transcript)

    def _refresh_pending(self, resolver: VoiceIntentResolver) -> None:
        """Req 15.12: is a HITL_Proposal of the active CSP awaiting a decision?"""
        csp = resolver.active_csp
        proposal = csp.hitl_proposal if isinstance(csp, CSP) else None
        pid = proposal.proposal_id if proposal is not None else None
        record = self.desk.proposals.get(pid) if self.desk is not None and pid is not None else None
        status = getattr(getattr(record, "status", None), "value", getattr(record, "status", None))
        resolver.awaiting_proposal = record is not None and status == "AWAITING"
        resolver.pending_proposal_id = pid if resolver.awaiting_proposal else None
        resolver.confirmation = self.confirmations.pending_readback(resolver.pending_proposal_id)

    # --- collaborators the resolver expects -------------------------------------------------

    async def run_turn(self, text: str, *, action_id: str | None = None) -> None:
        """Start a new user turn from a transcript (Req 15.4, 15.7, 15.16)."""
        if self._slice is None or self._conn is None:
            raise RuntimeError("voice turns are not attached to a text slice and an audio client")
        await self._slice.on_text(self._conn, TextInput(text=text))

    async def control(self, session_id: UUID, action: str) -> None:
        await self.adapter.on_control(session_id, action)

    async def on_answer(self, answer: Any, conn: ClientConnection) -> None:
        """A voice approve or decline reaches the Mutation_Risk_Gate (Req 13.11 to 13.13)."""
        if self.desk is None:
            raise RuntimeError("no Mutation_Risk_Gate: the desk wiring is not attached")
        await self.desk.on_answer(conn, answer)

    async def select_mode(self, conn: ClientConnection, mode: str, *, voice: bool = False) -> None:
        """A spoken mode command is a manual selection (Req 15.13)."""
        modes = self._bridge.modes
        if modes is not None:
            await modes.select_mode(conn, CognitiveMode(mode), voice=voice)
