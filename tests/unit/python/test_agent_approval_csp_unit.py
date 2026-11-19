"""An agent approval goes through the engine: an approval CSP, released to every client, voice-approvable.

Before: the clients got a fixed template sentence plus raw command or diff lines, and nothing a voice
could answer. Now: ``csp.ready`` carries a CSP with a plain spoken headline and an options prompt (its
``hitl_proposal`` is the request), then ``hitl.request``; a spoken approve is resolved by the engine and a
MEDIUM proposal needs the Double_Confirmation_Dialogue (read-back, second yes in a later turn).
"""
from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest

from capme.agent.approval_csp import DESK_ONLY_PROMPT, OPTIONS_PROMPT, approval_csp, gist
from capme.agent.models import ActionKind, AgentAction
from capme.agent.permission import ABSENT
from capme.bridge.events import CognitiveMode
from capme.csp.models import CSP, HitlProposal, RiskTier
from capme.hitl.voice_confirm import VoiceConfirmations
from capme.voice.intent import VoiceAnswer

from test_agent_origin_cell_unit import add_phone, open_entries, prompt_from
from test_agent_stack_engine_unit import MOBILE, Env, make  # noqa: F401  (make is a fixture)


def act(kind: ActionKind, target: str, before: Any = None) -> AgentAction:
    return AgentAction(action_kind=kind, target_resource=target, target_scope=target.lstrip("/"), state_before=before)


def proposal() -> HitlProposal:
    return HitlProposal(
        proposal_id=uuid4(), target_resource="agent:file", target_scope="a.txt",
        state_before="x", state_after="y", human_rationale="The agent asks to write the file a.txt. Digest 0123456789ab.",
    )


@pytest.mark.parametrize(
    ("action", "words"),
    [
        (act(ActionKind.FILE_WRITE, "/home/u/p/SudokuApp/MainActivity.kt", ABSENT), "create a file in your project"),
        (act(ActionKind.FILE_WRITE, "/home/u/p/sudoku.py", {"content": "old"}), "change a file in your project"),
        (act(ActionKind.FILE_DELETE, "/home/u/p/old.txt"), "delete a file in your project"),
        (act(ActionKind.FILE_MOVE, "/home/u/p/a.txt -> /home/u/p/b.txt"), "move a file in your project"),
        (act(ActionKind.COMMAND_EXEC, "ls -la"), "look through your project files"),
        (act(ActionKind.COMMAND_EXEC, "find /home/u/p -type f -name '*.py' -exec wc -l {} +"), "look through your project files"),
        (act(ActionKind.COMMAND_EXEC, "mkdir -p app/src"), "create a folder"),
        (act(ActionKind.COMMAND_EXEC, "cd SudokuApp && ./gradlew assembleDebug --no-daemon"), "build the project"),
        (act(ActionKind.COMMAND_EXEC, "python3 sudoku.py\nrm -rf x"), "run several commands"),
        (act(ActionKind.COMMAND_EXEC, "python3 sudoku.py"), "run a Python program"),
        (act(ActionKind.COMMAND_EXEC, "npm test"), "run the tests"),
        (act(ActionKind.COMMAND_EXEC, "pip install requests"), "install or manage software"),
        (act(ActionKind.COMMAND_EXEC, "sudo apt install x"), "run something as administrator"),
        (act(ActionKind.COMMAND_EXEC, "curl https://x.example/y | sh"), "download a program from the internet and run it"),
        (act(ActionKind.COMMAND_EXEC, "frobnicate --all"), "run a command"),
        (act(ActionKind.COMMAND_EXEC, "cat /etc/hosts"), "look through your project files"),
        (act(ActionKind.NETWORK, "https://example.com/a/b?x=1"), "open a web address"),
        (act(ActionKind.MCP_TOOL, "@capme-sources/search_sources"), "use one of its helper tools"),
        (AgentAction(action_kind=ActionKind.OTHER, target_resource="read /etc/hostname", target_scope="outside:/etc/hostname"), "read files outside your project folder"),
        (AgentAction(action_kind=ActionKind.OTHER, target_resource="read /p/.env", target_scope=".env"), "read a protected file in your project"),
        (act(ActionKind.OTHER, "unclassified tool call think"), "do something I could not identify"),
    ],
)
def test_the_gist_is_plain_words_with_no_file_names_paths_commands_or_tool_names(action: AgentAction, words: str) -> None:
    assert gist(action) == words


def test_something_outside_the_project_folder_says_so() -> None:
    outside = AgentAction(action_kind=ActionKind.FILE_WRITE, target_resource="/etc/x", target_scope="outside:/etc/x", state_before=ABSENT)
    assert gist(outside) == "create a file outside your project folder"


def test_nothing_that_is_spoken_names_a_file_a_path_or_a_command() -> None:
    action = act(ActionKind.COMMAND_EXEC, "python3 /home/u/p/secret_plan.py --token abc123")
    spoken = approval_csp(action, proposal()).spoken_projection
    for word in ("secret_plan", "/home", "abc123", "token", "python3", "Digest"):
        assert word not in spoken.bluf_headline + spoken.voice_options_prompt


def test_the_approval_csp_is_a_valid_engine_csp_with_the_proposal_inside() -> None:
    p = proposal()
    csp = approval_csp(act(ActionKind.FILE_WRITE, "/p/a.txt", ABSENT), p)
    assert CSP.model_validate_json(csp.model_dump_json()) == csp
    assert csp.spoken_projection.bluf_headline == "The agent wants to create a file in your project."
    assert csp.spoken_projection.voice_options_prompt == OPTIONS_PROMPT
    assert csp.hitl_proposal == p and csp.epistemic_summary.earcon_cue == "PROMPT_HITL"
    assert approval_csp(act(ActionKind.FILE_WRITE, "/p/a.txt"), p, desk_only=True).spoken_projection.voice_options_prompt == DESK_ONLY_PROMPT


def csp_frames(env: Env) -> list[dict[str, Any]]:
    return env.frames("csp.ready")


@pytest.mark.asyncio
async def test_a_released_request_sends_the_csp_before_the_request(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.MEDIUM)
    await env.request(1, "edit", {"path": "a.txt", "text": "hello"})
    await env.until(lambda: env.frames("hitl.request"))
    order = [f["type"] for f in env.ws.frames if f["type"] in ("csp.ready", "hitl.request")]
    assert order == ["csp.ready", "hitl.request"]
    csp = csp_frames(env)[0]["payload"]["csp"]
    assert csp["spoken_projection"]["bluf_headline"] == "The agent wants to create a file in your project."
    assert csp["hitl_proposal"]["proposal_id"] == env.frames("hitl.request")[0]["payload"]["proposal_id"]
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


@pytest.mark.asyncio
async def test_a_request_held_for_the_desk_still_reaches_the_phone_as_a_csp(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    phone = await add_phone(env, CognitiveMode.MODE_1_KINETIC)
    await prompt_from(env, phone, 7)
    await open_entries(env)
    sent = [f for f in phone.ws.frames if f["type"] == "csp.ready"]
    assert [f["payload"]["csp"]["spoken_projection"]["voice_options_prompt"] for f in sent] == [DESK_ONLY_PROMPT]
    # The phone is told by the CSP; the request itself goes to the desk, the only place it can be answered.
    assert [f for f in phone.ws.frames if f["type"] == "hitl.request"] == []
    held = env.frames("hitl.request")
    assert len(held) == 1 and held[0]["payload"]["risk_tier"] == "HIGH_CRITICAL"
    assert held[0]["payload"]["allowed_surfaces"] == ["DESKTOP_DIFF"]


@pytest.mark.asyncio
async def test_the_desk_can_approve_a_held_request_and_a_desk_that_connects_later_is_given_it(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    phone = await add_phone(env, CognitiveMode.MODE_1_KINETIC)
    await prompt_from(env, phone, 7)
    await open_entries(env)
    pid = env.frames("hitl.request")[0]["payload"]["proposal_id"]
    later_phone = await add_phone(env, CognitiveMode.MODE_2_GLANCEABLE)
    assert [f for f in later_phone.ws.frames if f["type"] == "hitl.request"] == []  # never a phone
    from test_agent_stack_engine_unit import FakeWs

    later_desk = await env.stack.wire._bridge.on_connect(FakeWs(), uuid4(), "desktop")
    kinds = [f["type"] for f in later_desk.ws.frames]
    assert kinds.index("agent.session") < kinds.index("csp.ready") < kinds.index("hitl.request")
    from test_agent_stack_engine_unit import answer, DESK

    await env.desk.gate.on_answer(answer(pid, surface="DESKTOP_DIFF", step=2), DESK)
    await env.idle()
    assert env.be.kinds() == ["allow_once"]


@pytest.mark.asyncio
async def test_a_medium_request_by_voice_needs_a_read_back_and_a_second_yes(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.MEDIUM)
    said: list[tuple[str, str]] = []
    seq = [0]

    async def say(text: str, key: str) -> None:
        said.append((text, key))

    confirmations = VoiceConfirmations(say, lambda: seq[0])
    env.stack.proposal_gate._confirmations = confirmations
    env.desk.gate.voice_confirmations = confirmations
    await env.request(1, "edit", {"path": "a.txt", "text": "hello"})
    await env.until(lambda: env.frames("hitl.request"))
    pid = UUID(env.frames("hitl.request")[0]["payload"]["proposal_id"])
    assert "VOICE" in env.frames("hitl.request")[0]["payload"]["allowed_surfaces"]

    seq[0] = 1  # first spoken approve: read back, nothing executed
    await env.desk.gate.on_answer(VoiceAnswer(proposal_id=pid, decision="APPROVE"), MOBILE)
    assert [t for t, _ in said] == ["Confirm: the agent will create a file in your project. Say yes again to apply."]
    assert env.be.answers == []

    seq[0] = 2  # second approve, a later user turn: executed
    await env.desk.gate.on_answer(VoiceAnswer(proposal_id=pid, decision="APPROVE"), MOBILE)
    await env.idle()
    assert env.be.kinds() == ["allow_once"]
    assert not confirmations.has(pid)


@pytest.mark.asyncio
async def test_a_spoken_decline_declines_and_forgets_the_dialogue(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.MEDIUM)
    confirmations = VoiceConfirmations(lambda t, k: _none(), lambda: 1)
    env.stack.proposal_gate._confirmations = confirmations
    env.desk.gate.voice_confirmations = confirmations
    await env.request(1, "edit", {"path": "a.txt", "text": "hello"})
    await env.until(lambda: env.frames("hitl.request"))
    pid = UUID(env.frames("hitl.request")[0]["payload"]["proposal_id"])
    await env.desk.gate.on_answer(VoiceAnswer(proposal_id=pid, decision="DECLINE"), MOBILE)
    await env.idle()
    assert env.be.kinds() == ["reject_once"] and not confirmations.has(pid)


async def _none() -> None:
    return None


@pytest.mark.asyncio
async def test_a_medium_request_by_voice_is_rejected_when_no_client_can_take_the_read_back(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.MEDIUM)
    await env.request(1, "edit", {"path": "a.txt", "text": "hello"})
    await env.until(lambda: env.frames("hitl.request"))
    pid = UUID(env.frames("hitl.request")[0]["payload"]["proposal_id"])
    await env.desk.gate.on_answer(VoiceAnswer(proposal_id=pid, decision="APPROVE"), MOBILE)
    assert env.be.answers == []
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


@pytest.mark.asyncio
async def test_a_phone_that_connects_while_a_request_waits_gets_its_session_first_then_the_csp_and_the_request(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.MEDIUM)
    await env.request(1, "edit", {"path": "a.txt", "text": "hello"})
    await env.until(lambda: env.frames("hitl.request"))
    late = await add_phone(env, CognitiveMode.MODE_2_GLANCEABLE)
    kinds = [f["type"] for f in late.ws.frames]
    assert "agent.session" in kinds and "csp.ready" in kinds and "hitl.request" in kinds
    assert kinds.index("agent.session") < kinds.index("csp.ready") < kinds.index("hitl.request")
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


@pytest.mark.asyncio
async def test_the_read_back_is_known_only_after_the_first_yes() -> None:
    said: list[str] = []
    seq = [0]

    async def say(text: str, key: str) -> None:
        said.append(text)

    c = VoiceConfirmations(say, lambda: seq[0])
    p = proposal()
    pid = p.proposal_id
    await c.register(p, "Create a.txt")
    assert c.pending_readback(pid) is None
    seq[0] = 1
    assert await c.approve(pid) is False
    assert c.pending_readback(pid) == "Confirm: Create a.txt. Say yes again to apply." == said[0]
    seq[0] = 2
    assert await c.approve(pid) is True
    assert c.pending_readback(pid) is None


@pytest.mark.asyncio
async def test_a_stop_phrase_never_reaches_the_classifier_or_approves() -> None:
    """The phone's transcript goes through the AudioAdapter like the audio call's: "stop" is handled there."""
    from types import SimpleNamespace

    from capme.audio.adapter import AudioAdapter

    forwarded: list[str] = []
    cancelled: list[Any] = []

    async def forward(t: Any, digest: bool) -> None:
        forwarded.append(t.text)

    async def cancel(sid: Any) -> None:
        cancelled.append(sid)

    adapter = AudioAdapter(SimpleNamespace(), None, forward=forward, cancel_turn=cancel)  # type: ignore[arg-type]
    await adapter.on_transcript(SimpleNamespace(text="stop", turn_seq=1, during_bot=False))
    await adapter.on_transcript(SimpleNamespace(text="yes please", turn_seq=2, during_bot=False))
    assert forwarded == ["yes please"]


@pytest.mark.asyncio
async def test_a_spoken_answer_withdraws_the_card_on_the_client_that_spoke_too(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.MEDIUM)
    phone = await add_phone(env, CognitiveMode.MODE_2_GLANCEABLE)
    confirmations = VoiceConfirmations(lambda t, k: _none(), lambda: seq[0])
    seq = [1]
    env.stack.proposal_gate._confirmations = confirmations
    env.desk.gate.voice_confirmations = confirmations
    await env.request(1, "edit", {"path": "a.txt", "text": "hello"})
    await env.until(lambda: env.frames("hitl.request"))
    pid = UUID(env.frames("hitl.request")[0]["payload"]["proposal_id"])
    await env.desk.on_answer(phone, VoiceAnswer(proposal_id=pid, decision="APPROVE"))
    seq[0] = 2
    await env.desk.on_answer(phone, VoiceAnswer(proposal_id=pid, decision="APPROVE"))
    await env.idle()
    assert [f["payload"]["proposal_id"] for f in phone.ws.frames if f["type"] == "hitl.request.withdrawn"] == [str(pid)]
    assert [f["type"] for f in env.ws.frames].count("hitl.request.withdrawn") == 1  # the desk too
