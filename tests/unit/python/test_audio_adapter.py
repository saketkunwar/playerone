"""Task 18: vendor loader, voice configuration and VoiceGateway adapter (Req 4.1 to 4.10, D-11, D-12).

The vendored SpeechQueue and VoiceGateway are the real ones (loaded by the shim); only the TTS
sink is a recorder. No audio, no network.
"""
from __future__ import annotations

import ast
import asyncio
import sys
from collections.abc import Awaitable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar
from uuid import UUID, uuid4

import pytest

from capme.audio.adapter import (
    AUDIO_UNAVAILABLE,
    SPEECH_ENDED,
    SPEECH_STARTED,
    USER_TURN_STARTED,
    VOICE_BRIDGE_ATTRS,
    AudioAdapter,
    VoiceBridgeShim,
)
from capme.audio.vendor_loader import (
    DEFAULT_TRANSPORT_DIR,
    VendorLoadError,
    import_vendored,
    is_loaded,
    load_voice_bridge,
    unload_voice_bridge,
)
from capme.audio.voice_config import CapmeVoiceConfig
from capme.csp.models import CSP, RenderCell

T = TypeVar("T")
PIPELINE = DEFAULT_TRANSPORT_DIR / "voice" / "pipeline.py"


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _clean_modules() -> Any:
    unload_voice_bridge()
    yield
    unload_voice_bridge()


# --- 18.1 vendor loader (D-11) -------------------------------------------------------------


def test_loader_registers_the_package_layout_and_is_idempotent() -> None:
    assert not is_loaded()
    pkg = load_voice_bridge()
    assert load_voice_bridge() is pkg and is_loaded()
    for name in ("voice_bridge", "voice_bridge.bridge", "voice_bridge.bridge.speech",
                 "voice_bridge.voice", "voice_bridge.config"):
        assert name in sys.modules
    speech = import_vendored("bridge.speech")
    assert Path(speech.__file__) == DEFAULT_TRANSPORT_DIR / "speech.py"
    assert speech.SpeechQueue is sys.modules["voice_bridge.bridge.speech"].SpeechQueue
    gateway = import_vendored("voice.gateway")  # uses the relative import ..bridge.speech
    assert gateway.SpeechQueue is speech.SpeechQueue
    assert sys.modules["voice_bridge.config"].Config is CapmeVoiceConfig  # type: ignore[attr-defined]


def test_loader_refuses_to_replace_a_foreign_package_and_a_missing_dir(tmp_path: Path) -> None:
    with pytest.raises(VendorLoadError, match="speech"):
        load_voice_bridge(tmp_path)
    (tmp_path / "speech.py").write_text("")
    with pytest.raises(VendorLoadError, match="voice package"):
        load_voice_bridge(tmp_path)
    assert not any(n.startswith("voice_bridge") for n in sys.modules)
    sys.modules["voice_bridge"] = SimpleNamespace()  # type: ignore[assignment]
    with pytest.raises(VendorLoadError, match="already imported"):
        load_voice_bridge()
    assert isinstance(sys.modules["voice_bridge"], SimpleNamespace)


def test_failed_speech_import_leaves_nothing_registered(tmp_path: Path) -> None:
    (tmp_path / "voice").mkdir()
    (tmp_path / "speech.py").write_text("raise RuntimeError('boom')")
    with pytest.raises(RuntimeError):
        load_voice_bridge(tmp_path)
    assert not any(n.startswith("voice_bridge") for n in sys.modules)


# --- 18.1 voice configuration --------------------------------------------------------------


def _chains(tree: ast.AST) -> list[tuple[str, ...]]:
    """Attribute chains such as ('cfg', 'voice', 'stt'), with simple aliases (sp = cfg.speech)
    expanded to the chain they stand for."""
    aliases: dict[str, tuple[str, ...]] = {}

    def chain_of(node: ast.AST) -> tuple[str, ...] | None:
        parts: list[str] = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            return (node.id, *reversed(parts))
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            c = chain_of(node.value)
            if c is not None and c[0] in {"cfg", *aliases} and len(c) > 1:
                aliases[node.targets[0].id] = aliases.get(c[0], (c[0],)) + c[1:]
    found: list[tuple[str, ...]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            c = chain_of(node)
            if c is not None and (c[0] == "cfg" or c[0] in aliases):
                found.append(aliases.get(c[0], (c[0],)) + c[1:] if c[0] in aliases else c)
    return found


def test_voice_config_provides_every_attribute_pipeline_py_reads() -> None:
    cfg = CapmeVoiceConfig()
    chains = _chains(ast.parse(PIPELINE.read_text()))
    assert ("cfg", "voice", "stt", "kind") in chains and ("cfg", "speech", "gap_s") in chains
    for chain in chains:
        obj: Any = {"cfg": cfg}[chain[0]]
        for attr in chain[1:]:
            assert hasattr(obj, attr), f"pipeline.py reads {'.'.join(chain)}, config lacks {attr}"
            obj = getattr(obj, attr)


def test_pipeline_py_reads_only_the_bridge_attributes_the_shim_provides() -> None:
    tree = ast.parse(PIPELINE.read_text())
    read = {
        n.attr for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "bridge"
    }
    assert read <= VOICE_BRIDGE_ATTRS, read - VOICE_BRIDGE_ATTRS
    shim = VoiceBridgeShim(AudioAdapter(FakeBridge()))
    assert all(hasattr(shim, a) for a in VOICE_BRIDGE_ATTRS)


def test_voice_config_fixed_values_and_env() -> None:
    cfg = CapmeVoiceConfig()
    assert cfg.voice.greeting == "" and cfg.speech.gap_s == 0.6  # Req 4.4
    with pytest.raises(TypeError):
        type(cfg.voice)(greeting="hello")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        type(cfg.speech)(gap_s=1.0)  # type: ignore[call-arg]
    env = CapmeVoiceConfig.from_env(
        {"CAPME_STT_KIND": "openai_compat", "CAPME_STT_API_KEY": "s3cret-value", "CAPME_VOICE_ENABLED": "off"}
    )
    assert env.voice.stt.kind == "openai_compat" and env.voice.enabled is False
    assert "s3cret-value" not in repr(env)
    with pytest.raises(ValueError, match="CAPME_STT_KIND") as e:
        CapmeVoiceConfig.from_env({"CAPME_STT_KIND": "bogus-value"})
    assert "bogus-value" not in str(e.value)
    with pytest.raises(ValueError, match="CAPME_VOICE_ENABLED"):
        CapmeVoiceConfig.from_env({"CAPME_VOICE_ENABLED": "maybe"})


# --- 18.2 adapter --------------------------------------------------------------------------


class FakeBridge:
    def __init__(self) -> None:
        self.sent: list[tuple[Any, str, Any]] = []
        self.broadcasts: list[tuple[UUID, str, Any]] = []

    async def send(self, conn: Any, type: str, payload: Any) -> UUID:
        self.sent.append((conn, type, payload))
        return uuid4()

    async def broadcast(self, session_id: UUID, type: str, payload: Any) -> None:
        self.broadcasts.append((session_id, type, payload))


def make_csp(headline: str = "Revenue is up", options: str = "") -> CSP:
    return CSP.model_validate(
        {
            "epistemic_summary": {
                "earcon_cue": "CHIME_VERIFIED",
                "dominant_derivation": "DIRECT_EXTRACTION",
                "has_unresolved_conflict": False,
            },
            "spoken_projection": {
                "bluf_headline": headline,
                "voice_options_prompt": options,
                "grammar_triggers": [],
            },
            "csp_version": "1",
            "message_id": str(uuid4()),
            "provenance_ledger": [],
            "audit_claims": [],
        }
    )


class Rig:
    """Real VoiceGateway and SpeechQueue; the sink only records what would reach the TTS."""

    def __init__(self, *, connected: bool = True, forward: bool = True) -> None:
        speech = import_vendored("bridge.speech")
        gateway = import_vendored("voice.gateway")
        self.spoken: list[str] = []

        async def sink(text: str) -> None:
            self.spoken.append(text)

        self.gw = gateway.VoiceGateway(speech.SpeechQueue(sink, gap_s=0.0, max_wait_s=2.0))
        self.bridge = FakeBridge()
        self.session = uuid4()
        self.client = SimpleNamespace(session_id=self.session)
        self.forwarded: list[tuple[str, bool]] = []
        self.cancelled: list[UUID] = []

        async def fwd(t: Any, digest: bool) -> None:
            self.forwarded.append((t.text, digest))

        async def cancel(sid: UUID) -> None:
            self.cancelled.append(sid)

        self.adapter = AudioAdapter(
            self.bridge, forward=fwd if forward else None, cancel_turn=cancel
        )
        self.adapter.bind(self.client)  # type: ignore[arg-type]
        if connected:
            self.gw.client_connected()

    async def attach(self) -> None:
        await self.adapter.attach(self.gw)

    async def settle(self) -> None:
        await asyncio.sleep(0.15)

    def notices(self) -> list[tuple[str, str]]:
        return [(p.code, p.text) for _c, t, p in self.bridge.sent if t == "notice"]


async def _with_rig(body: Any, **kw: Any) -> Rig:
    rig = Rig(**kw)
    await rig.attach()
    try:
        await body(rig)
    finally:
        await rig.gw.client_disconnected()
    return rig


def test_headline_is_spoken_verbatim_with_message_id_key_in_glanceable_cells() -> None:  # Req 4.1, 4.2
    csp = make_csp("  Revenue   is up  ")

    async def body(rig: Rig) -> None:
        await rig.adapter.speak_csp(csp, RenderCell.GLANCEABLE_DESKTOP)
        await rig.settle()
        assert rig.spoken == ["Revenue   is up"]  # the vendored queue strips; nothing summarises
        assert rig.gw.queue._last_key == str(csp.message_id)

    run(_with_rig(body))


def test_blank_headline_skips_say_and_sends_no_notice() -> None:  # Req 4.3
    async def body(rig: Rig) -> None:
        for headline in ("", "   ", "\n\t"):
            await rig.adapter.speak_csp(make_csp(headline), RenderCell.KINETIC_MOBILE)
        await rig.settle()
        assert rig.spoken == [] and rig.bridge.broadcasts == []

    run(_with_rig(body))


def test_deep_audit_and_unknown_cells_are_not_spoken() -> None:
    async def body(rig: Rig) -> None:
        for cell in (RenderCell.DEEP_AUDIT_DESKTOP, RenderCell.DEEP_AUDIT_MOBILE, None):
            await rig.adapter.speak_csp(make_csp(), cell)
        await rig.settle()
        assert rig.spoken == []

    run(_with_rig(body))


def test_kinetic_cells_also_speak_the_options_prompt_in_order() -> None:  # Req 6.4
    csp = make_csp("Pin it", "Say pin or skip")

    async def body(rig: Rig) -> None:
        await rig.adapter.speak_csp(csp, RenderCell.KINETIC_DESKTOP)
        await rig.settle()
        assert rig.spoken[0] == "Pin it"
        # the SpeechQueue speaks one utterance at a time and waits for bot_stopped
        rig.gw.bot_started()
        rig.gw.bot_stopped()
        await rig.settle()
        rig.gw.bot_started()
        rig.gw.bot_stopped()
        await rig.settle()
        assert rig.spoken == ["Pin it", "Say pin or skip"]

    run(_with_rig(body))


def test_glanceable_cells_do_not_speak_the_options_prompt() -> None:
    async def body(rig: Rig) -> None:
        await rig.adapter.speak_csp(make_csp("Pin it", "Say pin or skip"), RenderCell.GLANCEABLE_MOBILE)
        await rig.settle()
        assert rig.spoken == ["Pin it"]

    run(_with_rig(body))


def test_same_key_is_deduplicated_by_the_unmodified_speech_queue() -> None:  # Req 4.4
    csp = make_csp()

    async def body(rig: Rig) -> None:
        await rig.adapter.speak_csp(csp, RenderCell.GLANCEABLE_DESKTOP)
        await rig.settle()
        rig.gw.bot_started()
        rig.gw.bot_stopped()
        await rig.adapter.speak_csp(csp, RenderCell.GLANCEABLE_DESKTOP)
        await rig.settle()
        assert rig.spoken == ["Revenue is up"]

    run(_with_rig(body))


def test_stop_phrase_interrupts_cancels_the_turn_and_is_not_forwarded() -> None:  # Req 4.6
    async def body(rig: Rig) -> None:
        interrupts: list[int] = []
        original = rig.gw.interrupt

        async def counting() -> None:
            interrupts.append(1)
            await original()

        rig.gw.interrupt = counting
        rig.gw.user_started()
        await rig.gw.transcript("stop")
        assert rig.forwarded == [] and rig.cancelled == [rig.session]
        assert len(interrupts) == 1 and rig.adapter.is_turn_closed(1)
        assert not rig.adapter.is_turn_closed(2)

    run(_with_rig(body))


def test_other_text_is_forwarded_and_digest_requests_are_tagged() -> None:  # Req 4.5, 4.8
    async def body(rig: Rig) -> None:
        await rig.gw.transcript("open the pricing sheet")
        await rig.gw.transcript("catch me up")
        await rig.gw.transcript("stopwatch please")
        assert rig.forwarded == [
            ("open the pricing sheet", False), ("catch me up", True), ("stopwatch please", False)
        ]
        assert rig.cancelled == []

    run(_with_rig(body))


def test_control_stop_has_the_effect_of_a_stop_phrase() -> None:  # Req 4.6
    async def body(rig: Rig) -> None:
        rig.gw.user_started()
        await rig.adapter.on_control(rig.session, "stop")
        assert rig.cancelled == [rig.session] and rig.adapter.is_turn_closed(1)

    run(_with_rig(body))


def test_pause_interrupts_once_blocks_say_until_resume() -> None:  # Req 4.7
    async def body(rig: Rig) -> None:
        interrupts: list[int] = []
        original = rig.gw.interrupt

        async def counting() -> None:
            interrupts.append(1)
            await original()

        rig.gw.interrupt = counting
        await rig.adapter.on_control(rig.session, "pause")
        await rig.adapter.on_control(rig.session, "pause")
        assert len(interrupts) == 1 and rig.adapter.is_paused(rig.session)
        await rig.adapter.speak_csp(make_csp("While paused"), RenderCell.KINETIC_MOBILE)
        await rig.settle()
        assert rig.spoken == [] and rig.bridge.broadcasts == []  # nothing said, no notice
        await rig.adapter.on_control(rig.session, "resume")
        await rig.adapter.speak_csp(make_csp("After resume"), RenderCell.KINETIC_MOBILE)
        await rig.settle()
        assert rig.spoken == ["After resume"]

    run(_with_rig(body))


def test_pause_of_one_session_does_not_pause_another() -> None:
    async def body(rig: Rig) -> None:
        await rig.adapter.on_control(uuid4(), "pause")
        await rig.adapter.speak_csp(make_csp("Mine"), RenderCell.KINETIC_MOBILE)
        await rig.settle()
        assert rig.spoken == ["Mine"]

    run(_with_rig(body))


def _unavailable(rig: Rig) -> list[tuple[UUID, str, Any]]:
    return [b for b in rig.bridge.broadcasts if b[2].code == AUDIO_UNAVAILABLE]


def test_no_connected_audio_session_sends_audio_unavailable_once() -> None:  # Req 4.9
    async def body(rig: Rig) -> None:
        await rig.adapter.speak_csp(make_csp("x", "options"), RenderCell.KINETIC_MOBILE)
        sent = _unavailable(rig)
        assert [(s, t) for s, t, _p in sent] == [(rig.session, "notice")]

    run(_with_rig(body, connected=False))


def test_say_error_sends_audio_unavailable_and_does_not_raise() -> None:  # Req 4.9
    async def body(rig: Rig) -> None:
        def boom(text: str, key: str | None = None) -> None:
            raise RuntimeError("tts down")

        rig.gw.say = boom
        await rig.adapter.speak_csp(make_csp(), RenderCell.GLANCEABLE_DESKTOP)
        assert len(_unavailable(rig)) == 1

    run(_with_rig(body))


def test_unattached_adapter_is_unavailable_and_safe() -> None:  # Req 4.9
    async def go() -> None:
        bridge = FakeBridge()
        adapter = AudioAdapter(bridge)
        sid = uuid4()
        await adapter.speak_csp(make_csp(), RenderCell.GLANCEABLE_DESKTOP, session_id=sid)
        assert [(s, p.code) for s, _t, p in bridge.broadcasts] == [(sid, AUDIO_UNAVAILABLE)]
        assert adapter.is_bot_speaking() is False and adapter.current_turn_seq() == 0
        await adapter.interrupt()

    run(go())


def test_speech_and_user_turn_timing_notices_go_to_the_audio_client() -> None:  # D-12
    csp = make_csp("Pin it", "Say pin or skip")

    async def body(rig: Rig) -> None:
        await rig.adapter.speak_csp(csp, RenderCell.KINETIC_MOBILE)
        await rig.settle()
        rig.gw.bot_started()
        rig.gw.bot_stopped()
        await rig.settle()
        rig.gw.bot_started()
        rig.gw.bot_stopped()
        rig.gw.user_started()
        rig.gw.user_started()
        await rig.adapter.flush()
        mid = str(csp.message_id)
        assert rig.notices() == [
            (SPEECH_STARTED, mid), (SPEECH_ENDED, mid),
            (SPEECH_STARTED, mid), (SPEECH_ENDED, mid),  # the options prompt reports the same message_id
            (USER_TURN_STARTED, "1"), (USER_TURN_STARTED, "2"),
        ]
        assert all(c is rig.client for c, _t, _p in rig.bridge.sent)

    run(_with_rig(body))


def test_bot_started_without_a_say_from_this_adapter_sends_nothing() -> None:  # D-12
    async def body(rig: Rig) -> None:
        rig.gw.bot_started()
        rig.gw.bot_stopped()
        await rig.adapter.flush()
        assert rig.notices() == []
        assert rig.adapter.is_bot_speaking() is False

    run(_with_rig(body))


def test_wrapped_gateway_methods_keep_their_original_behaviour() -> None:  # D-12
    async def body(rig: Rig) -> None:
        rig.gw.user_started()
        assert rig.gw.turn_seq == 1 and rig.adapter.current_turn_seq() == 1
        rig.gw.bot_started()
        assert rig.adapter.is_bot_speaking() is True
        rig.gw.bot_stopped()
        assert rig.adapter.is_bot_speaking() is False

    run(_with_rig(body))


def test_timing_notice_send_failure_is_logged_not_raised() -> None:
    async def body(rig: Rig) -> None:
        async def bad(*_a: Any, **_k: Any) -> UUID:
            raise RuntimeError("socket closed")

        rig.bridge.send = bad  # type: ignore[method-assign]
        rig.gw.user_started()
        await rig.adapter.flush()

    run(_with_rig(body))


def test_shim_attaches_the_adapter() -> None:
    async def go() -> None:
        rig = Rig()
        shim = VoiceBridgeShim(rig.adapter)
        await shim.attach_voice(rig.gw)
        assert shim.voice is rig.gw and rig.gw.on_transcript == rig.adapter.on_transcript
        await rig.gw.client_disconnected()

    run(go())


def test_vendored_transport_directory_is_unmodified() -> None:  # Req 4.10
    import subprocess

    transport = DEFAULT_TRANSPORT_DIR.parents[1]
    out = subprocess.run(
        ["git", "status", "--porcelain", "--", str(transport)],
        cwd=transport, capture_output=True, text=True, check=False,
    )
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    assert out.stdout.strip() == ""
