"""The CSP of an agent approval request (no LLM; every word comes from the action's own fields).

An approval used to reach the clients as a fixed template sentence and raw command or diff lines. It now
goes through the engine like any other answer: a Canonical Semantic Payload whose spoken projection is a
short plain headline and an options prompt, with the ``hitl_proposal`` inside. The Presentation_Compiler
of each client decides what a Glanceable or a Kinetic screen shows; the raw lines stay in Details.

Like a pipeline-built SYSTEM_ERROR CSP it is built by code, so it does not pass the LLM-output validator
(the 12-word headline floor is there to make an LLM headline informative; this one is a short fact).
"""

from __future__ import annotations

import posixpath
import shlex
from collections.abc import Mapping
from uuid import UUID, uuid4

from capme.agent.models import ActionKind, AgentAction
from capme.csp.models import (
    CSP,
    Earcon,
    EpistemicDerivation,
    EpistemicSummary,
    HitlProposal,
    SpokenProjection,
)
from capme.csp.validator import SUPPORTED_CSP_VERSION

__all__ = ["DESK_ONLY_PROMPT", "OPTIONS_PROMPT", "approval_csp", "gist"]

OPTIONS_PROMPT = "Say approve or decline."
DESK_ONLY_PROMPT = "This one needs your approval on the desk."
# What a person hears. No file names, paths, commands or tool names: those are on the screen, as text.
_COMMANDS: dict[str, str] = {}
for _phrase, _names in (
    ("look through your project files", "ls ll find tree cat head tail less more grep rg wc du stat file"),
    ("check something simple", "pwd echo which whoami date uname env printenv hostname"),
    ("create a folder", "mkdir"),
    ("create an empty file", "touch"),
    ("copy files", "cp rsync"),
    ("move files", "mv"),
    ("delete files", "rm rmdir unlink shred"),
    ("change file permissions", "chmod chown chgrp"),
    ("pack or unpack files", "tar zip unzip gzip gunzip"),
    ("edit text in files", "sed awk tee"),
    ("run a Python program", "python python3 py"),
    ("run a JavaScript program", "node deno bun"),
    ("run a program", "java kotlin go ruby php perl dotnet"),
    ("run a script", "bash sh zsh"),
    ("install or manage software", "pip pip3 npm yarn pnpm apt apt-get brew gem conda"),
    ("build the project", "gradle gradlew make mvn cmake ninja tsc vite webpack cargo"),
    ("run the tests", "pytest jest vitest unittest"),
    ("use git", "git"),
    ("download from the internet", "curl wget"),
    ("connect to another computer", "ssh scp sftp nc telnet ping"),
    ("use Docker", "docker docker-compose podman"),
    ("stop a running program", "kill pkill killall"),
    ("change a system service", "systemctl service"),
    ("run something as administrator", "sudo su doas"),
):
    for _name_ in _names.split():
        _COMMANDS[_name_] = _phrase

_SEPARATORS = ("&&", "||", ";", "|", "\n")
_TEST_WORDS = {"test", "tests", "check"}


def _program(segment: str) -> tuple[str, list[str]]:
    try:
        words = shlex.split(segment)
    except ValueError:
        words = segment.split()
    while words and "=" in words[0] and not words[0].startswith(("-", "/", ".")):
        words = words[1:]  # FOO=bar command
    if not words:
        return "", []
    return posixpath.basename(words[0]), words[1:]


def _segments(command: str) -> list[str]:
    text = command.strip()
    for sep in _SEPARATORS:
        text = text.replace(sep, "\x00")
    return [part.strip() for part in text.split("\x00") if part.strip()]


def _command_phrase(command: str) -> str:
    phrases: list[str] = []
    programs = [_program(segment)[0] for segment in _segments(command)]
    if {"curl", "wget"} & set(programs) and {"sh", "bash", "zsh"} & set(programs):
        return "download a program from the internet and run it"
    for segment in _segments(command):
        program, args = _program(segment)
        if program in {"cd", "export", "set", "source", "."}:
            continue  # setup, not the point of the command
        if program == "sudo" or program in {"su", "doas"}:
            return "run something as administrator"
        phrase = _COMMANDS.get(program, "run a command")
        if _TEST_WORDS & set(args) and program in {"npm", "yarn", "pnpm", "cargo", "go", "gradle", "gradlew", "make", "mvn"}:
            phrase = "run the tests"
        phrases.append(phrase)
    if not phrases:
        return "run a command"
    return phrases[0] if len(set(phrases)) == 1 else "run several commands"


def _outside(action: AgentAction) -> str:
    return " outside your project folder" if "outside:" in action.target_scope else ""


def _existed(before: object) -> bool:
    """A FILE_WRITE changes a file that exists when ``state_before`` holds its content, else it creates it."""
    return isinstance(before, Mapping) and "content" in before


def gist(action: AgentAction) -> str:
    """What the agent wants to do, in plain words a person can follow when it is read aloud."""
    kind = ActionKind(action.action_kind)
    where = _outside(action)
    if kind is ActionKind.FILE_WRITE:
        return f"{'change' if _existed(action.state_before) else 'create'} a file{where or ' in your project'}"
    if kind is ActionKind.FILE_DELETE:
        return f"delete a file{where or ' in your project'}"
    if kind is ActionKind.FILE_MOVE:
        return f"move a file{where or ' in your project'}"
    if kind is ActionKind.COMMAND_EXEC:
        return _command_phrase(action.target_resource) + where
    if kind is ActionKind.NETWORK:
        return "open a web address"
    if kind is ActionKind.MCP_TOOL:
        return "use one of its helper tools"
    if action.target_resource.startswith(("read ", "search ")):
        return "read files outside your project folder" if "outside:" in action.target_scope else "read a protected file in your project"
    return "do something I could not identify"


def approval_csp(
    action: AgentAction, proposal: HitlProposal, message_id: UUID | None = None, *, desk_only: bool = False
) -> CSP:
    return CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=Earcon.PROMPT_HITL,
            dominant_derivation=EpistemicDerivation.DIRECT_EXTRACTION,
            has_unresolved_conflict=False,
        ),
        spoken_projection=SpokenProjection(
            bluf_headline=f"The agent wants to {gist(action)}.",
            voice_options_prompt=DESK_ONLY_PROMPT if desk_only else OPTIONS_PROMPT,
            grammar_triggers=[],
        ),
        csp_version=SUPPORTED_CSP_VERSION,
        message_id=message_id or uuid4(),
        provenance_ledger=[],
        audit_claims=[],
        hitl_proposal=proposal,
    )
