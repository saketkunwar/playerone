"""Shell deletes and moves (kiro-cli 3.3.0 sends ``rm`` as ``kind: execute``) are judged like fs_write."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from capme.agent.autonomy import Decision, PolicySnapshot, decide, render_profile, shell_file_effects
from capme.agent.models import ActionKind
from capme.agent.permission import build_action
from capme.agent.projects import FIXED_CRITICAL_SCOPES

PID = UUID("00000000-0000-4000-8000-0000000000bb")


class RealFs:
    def realpath(self, path: str) -> str:
        return os.path.realpath(path)

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def is_file(self, path: str) -> bool:
        return os.path.isfile(path)

    def read_bytes(self, path: str) -> bytes:
        with open(path, "rb") as fh:
            return fh.read()


FS = RealFs()


@pytest.fixture
def world(tmp_path: Path) -> dict[str, Path]:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "build").mkdir()
    (root / ".git").mkdir()
    (root / "a.txt").write_text("a")
    (root / ".env").write_text("S=1")
    (root / "src" / "m.py").write_text("x")
    outside = tmp_path / "other"
    outside.mkdir()
    (outside / "victim.txt").write_text("v")
    home = tmp_path / "home"
    (home / ".kiro").mkdir(parents=True)
    (home / ".kiro" / "cfg").write_text("c")
    data = tmp_path / "capme-data"
    data.mkdir()
    (root / "evil").symlink_to(outside)  # symlink out of the root
    return {"root": root, "outside": outside, "home": home, "data": data, "tmp": tmp_path}


def snap(level: str, w: dict[str, Path], **kw: Any) -> PolicySnapshot:
    crit = list(kw.pop("critical_scopes", []))
    kw.setdefault("routine_commands", ["pytest *"])
    scopes = [*FIXED_CRITICAL_SCOPES, f"outside:{w['home']}/.kiro/**", f"outside:{w['data']}/**", *crit]
    return PolicySnapshot(
        project_id=PID,
        autonomy=level,
        root=w["root"],
        effective_scopes=scopes,
        critical_scopes=crit,
        **kw,
    )


def shell_call(command: str, cwd: str | None = None, *, meta_only: bool = False) -> dict[str, Any]:
    raw: dict[str, Any] = {} if meta_only else {"command": command}
    if cwd is not None:
        raw["cwd"] = cwd
    call: dict[str, Any] = {
        "toolCallId": "t1",
        "kind": "execute",
        "rawInput": raw,
        "_meta": {"kiro": {"command": command}},
    }
    return {"tool_call": call}


def verdict(level: str, w: dict[str, Path], command: str, cwd: str | None = None, **kw: Any) -> str:
    action = build_action(shell_call(command, cwd or str(w["root"])), w["root"], FS)
    result = decide(snap(level, w, **kw), action)
    return f"{result.decision.value}"


# ---- both kiro-cli shapes -------------------------------------------------------------------


def test_kiro_32_delete_kind_still_maps_to_file_delete(world: dict[str, Path]) -> None:
    req = {"tool_call": {"kind": "delete", "rawInput": {"path": "a.txt"}}}
    action = build_action(req, world["root"], FS)
    assert action.action_kind is ActionKind.FILE_DELETE
    assert decide(snap("YOLO", world), action).decision is Decision.ALLOW
    req = {"tool_call": {"kind": "delete", "rawInput": {"path": str(world["outside"] / "victim.txt")}}}
    assert decide(snap("YOLO", world), build_action(req, world["root"], FS)).decision is Decision.DENY


def test_kiro_33_shell_rm_is_file_delete(world: dict[str, Path]) -> None:
    action = build_action(shell_call("rm a.txt", str(world["root"])), world["root"], FS)
    assert action.action_kind is ActionKind.FILE_DELETE
    assert action.target_resource == str(world["root"] / "a.txt")
    assert action.target_scope == "a.txt"
    assert action.state_after == "ABSENT"
    assert decide(snap("ROUTINE", world), action).decision is Decision.ALLOW


def test_command_taken_from_kiro_meta_when_raw_input_lacks_it(world: dict[str, Path]) -> None:
    action = build_action(shell_call("rm a.txt", meta_only=True), world["root"], FS)
    assert action.action_kind is ActionKind.FILE_DELETE


def test_shell_mv_is_file_move(world: dict[str, Path]) -> None:
    action = build_action(shell_call("mv a.txt b.txt"), world["root"], FS)
    assert action.action_kind is ActionKind.FILE_MOVE
    assert action.target_scope == "a.txt -> b.txt"


# ---- hard stops on every scope ---------------------------------------------------------------


@pytest.mark.parametrize("level", ["ROUTINE", "YOLO"])
@pytest.mark.parametrize("verb", ["rm", "rm -f", "rm -rf", "rm -r", "unlink", "mv"])
def test_rm_and_mv_on_each_critical_scope_denied(world: dict[str, Path], level: str, verb: str) -> None:
    root = world["root"]
    targets = [
        str(world["outside"] / "victim.txt"),  # outside the root
        str(world["home"] / ".kiro" / "cfg"),  # ~/.kiro
        str(world["data"] / "capme_l3.db"),  # CAPME data dir
        ".env",  # secrets, fixed list
        ".git/config",  # fixed list
        "../escape.txt",  # outside by ..
    ]
    for target in targets:
        cmd = f"{verb} {target} x.tmp" if verb == "mv" else f"{verb} {target}"
        if verb == "unlink" and " " in target:
            continue
        assert verdict(level, world, cmd) == "DENY", (level, cmd)
    # moving a project file onto a critical path is denied as well
    assert verdict(level, world, f"mv a.txt {world['outside']}/a.txt") == "DENY"
    assert root.exists()


@pytest.mark.parametrize("level", ["ROUTINE", "YOLO"])
def test_project_critical_scope_asks(world: dict[str, Path], level: str) -> None:
    assert verdict(level, world, "rm build/x.o", critical_scopes=["build/**"]) == "ASK"
    assert verdict(level, world, "rm -rf build", critical_scopes=["build/**"]) == "ASK"
    assert verdict(level, world, "rm src/m.py", critical_scopes=["build/**"]) == "ALLOW"


def test_inside_root_deletes_allowed_in_yolo(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "rm -rf build") == "ALLOW"
    assert verdict("YOLO", world, "rm src/m.py && echo done") == "ALLOW"
    assert verdict("YOLO", world, "mv src/m.py src/n.py") == "ALLOW"


def test_ask_level_always_asks(world: dict[str, Path]) -> None:
    assert verdict("ASK", world, "rm a.txt") == "ASK"


def test_recursive_rm_of_root_asks(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "rm -rf .") == "ASK"


# ---- path resolution -------------------------------------------------------------------------


def test_relative_to_command_cwd(world: dict[str, Path]) -> None:
    src = str(world["root"] / "src")
    assert verdict("YOLO", world, "rm m.py", cwd=src) == "ALLOW"
    assert verdict("YOLO", world, "rm ../../other/victim.txt", cwd=src) == "DENY"
    assert verdict("YOLO", world, "rm .env", cwd=str(world["root"])) == "DENY"
    # cwd outside the root: a relative path stays outside
    assert verdict("YOLO", world, "rm victim.txt", cwd=str(world["outside"])) == "DENY"


def test_tilde_is_expanded(world: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(world["home"]))
    assert verdict("YOLO", world, "rm ~/.kiro/cfg") == "DENY"
    assert verdict("YOLO", world, "rm -f ~/anything") == "DENY"


def test_dotdot_inside_root_is_normalised(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "rm src/../a.txt") == "ALLOW"
    assert verdict("YOLO", world, "rm src/../.env") == "DENY"
    assert verdict("YOLO", world, "rm src/../../other/victim.txt") == "DENY"


def test_symlink_out_of_root_is_denied(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "rm evil/victim.txt") == "DENY"
    assert verdict("YOLO", world, "mv evil/victim.txt gone.txt") == "DENY"
    assert verdict("YOLO", world, "mv a.txt evil/a.txt") == "DENY"


def test_removing_the_symlink_itself_is_inside_the_root(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "rm evil") == "ALLOW"


def test_root_reached_through_symlink(world: dict[str, Path], tmp_path: Path) -> None:
    link = tmp_path / "rootlink"
    link.symlink_to(world["root"])
    action = build_action(shell_call("rm src/m.py", str(link)), link, FS)
    result = decide(snap("YOLO", world), action)
    assert result.decision is Decision.ALLOW


# ---- command forms ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "cd /tmp && rm {x}",
        "cd {other} && rm victim.txt",
        "true; rm {x}",
        "false || rm {x}",
        "echo hi | rm {x}",
        "bash -c 'rm {x}'",
        "sh -c \"cd {other}; rm victim.txt\"",
        "env FOO=1 rm {x}",
        "nohup rm {x}",
        "/bin/rm -f {x}",
        "command rm {x}",
        "rm -- {x}",
        "rm -fr {x}",
        "rm --force --recursive {x}",
        "rm {x} 2>/dev/null",
        "unlink {x}",
        "find {other} -name '*.txt' -delete",
        "find {other} -type f -exec rm {{}} \\;",
        "find {other} -exec rm -f {{}} +",
        "cd {other} && find . -delete",
        "rmdir {other}",
        "mv {x} /tmp/gone",
        "mv -t /tmp {x}",
        "mv -f /tmp/zzz {x}",
        "true\nrm {x}",
        "rm {x}; echo ok",
    ],
)
@pytest.mark.parametrize("level", ["ROUTINE", "YOLO"])
def test_command_forms_denied(world: dict[str, Path], level: str, command: str) -> None:
    x = str(world["outside"] / "victim.txt")
    cmd = command.format(x=x, other=world["outside"])
    assert verdict(level, world, cmd) == "DENY", cmd


def test_cd_inside_then_relative_escape(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "cd src && rm ../a.txt") == "ALLOW"
    assert verdict("YOLO", world, "cd src && rm ../.env") == "DENY"
    assert verdict("YOLO", world, "cd src && rm ../../other/victim.txt") == "DENY"
    assert verdict("YOLO", world, "cd .. && rm other/victim.txt") == "DENY"


def test_find_delete_inside_root_allowed_and_default_path(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "find build -name '*.o' -delete") == "ALLOW"
    # no path means the cwd; here the root, whose .git and .env are protected only by name, so it
    # is a project-root delete for the recursion: allowed at cwd=src
    assert verdict("YOLO", world, "find . -name '*.pyc' -delete", cwd=str(world["root"] / "src")) == "ALLOW"
    assert verdict("YOLO", world, "find .. -delete", cwd=str(world["root"] / "src")) == "ASK"
    assert verdict("YOLO", world, "find ../.. -delete", cwd=str(world["root"] / "src")) == "DENY"


def test_effects_extraction(world: dict[str, Path]) -> None:
    cwd = str(world["root"])
    fx = shell_file_effects("rm a.txt src/m.py", cwd)
    assert fx.deletes == (str(world["root"] / "a.txt"), str(world["root"] / "src" / "m.py"))
    assert fx.simple_delete is None  # two paths
    assert shell_file_effects("rm a.txt", cwd).simple_delete == str(world["root"] / "a.txt")
    assert shell_file_effects("rm -r build", cwd).simple_delete is None  # recursive
    assert shell_file_effects("rm -r build", cwd).recursive
    assert shell_file_effects("ls -la", cwd) == shell_file_effects("echo hi", cwd)


# ---- fail safe -------------------------------------------------------------------------------


@pytest.mark.parametrize("level", ["ROUTINE", "YOLO"])
@pytest.mark.parametrize(
    "command",
    [
        "rm $TARGET",
        "rm ${TARGET}/x",
        "rm $(cat list.txt)",
        "rm `cat list.txt`",
        "cat list.txt | xargs rm",
        "find . -name x | xargs rm -f",
        "rm {a.txt,/etc/passwd}",
        "rm \"unterminated",
        "cd - && rm a.txt",
        "cd $SOMEWHERE && rm a.txt",
        "(cd src; true); rm a.txt",
        "python3 -c \"import os; os.remove('a.txt')\"",
        "perl -e 'unlink glob q(*.txt)'",
        "node -e \"require('fs').rmSync('a.txt')\"",
        "eval \"rm $F\"",
        "find . -exec sh -c 'rm {}' \\;",
        "find . -exec mv {} /tmp \\;",
        "mv $SRC dest",
        "mv a.txt $DEST",
    ],
)
def test_possibly_deleting_but_unresolvable_asks_never_allows(
    world: dict[str, Path], level: str, command: str
) -> None:
    assert verdict(level, world, command) == "ASK", command


def test_unparsable_command_asks(world: dict[str, Path]) -> None:
    action = build_action(shell_call("rm 'a.txt"), world["root"], FS)
    assert action.action_kind is ActionKind.COMMAND_EXEC
    assert decide(snap("YOLO", world), action).decision is Decision.ASK


def test_routine_allowlist_cannot_override_unsafe_delete(world: dict[str, Path]) -> None:
    result = decide(
        snap("ROUTINE", world, routine_commands=["rm *"]),
        build_action(shell_call("rm $X"), world["root"], FS),
    )
    assert result.decision is Decision.ASK
    result = decide(
        snap("ROUTINE", world, routine_commands=["rm *"]),
        build_action(shell_call(f"rm {world['outside']}/victim.txt"), world["root"], FS),
    )
    assert result.decision is Decision.DENY


def test_harmless_commands_unchanged(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "ls -la") == "ALLOW"
    assert verdict("ROUTINE", world, "pytest -q") == "ALLOW"
    assert verdict("ROUTINE", world, "ls") == "ASK"
    assert verdict("YOLO", world, "echo rm $HOME") == "ALLOW"
    assert verdict("YOLO", world, "git status") == "ALLOW"


# ---- bridge floor and Policy_Profile ---------------------------------------------------------


def test_bridge_scope_hit_sees_shell_targets(world: dict[str, Path]) -> None:
    from capme.agent.permission import GlobScope, scope_hit

    action = build_action(shell_call("rm -rf .git build"), world["root"], FS)
    assert action.action_kind is ActionKind.COMMAND_EXEC
    assert scope_hit(action, [GlobScope(".git/**")])


def test_profile_has_shell_delete_denies_for_critical_paths(world: dict[str, Path]) -> None:
    text, _ = render_profile(snap("YOLO", world))
    assert f"*rm *{world['home']}/.kiro*" in text
    assert f"*mv *{world['data']}*" in text
    assert "*unlink *../*" in text


# ---- review round 2: symlinked mv target, compound keywords, stdin shells, wrappers ----------

_ROUND2_DENY = [
    "mv a.txt evil",
    "mv a.txt evil/",
    "mv -t evil a.txt",
    "mv --target-directory=evil a.txt",
    "{ rm ../other/victim.txt; }",
    "if true; then rm ../other/victim.txt; fi",
    "for f in x; do rm ../other/victim.txt; done",
    "! rm ../other/victim.txt",
    "true && { rm ../other/victim.txt; }",
    "while true; do mv a.txt ../other/; done",
    "nice rm ../other/victim.txt",
    "nice -n 5 rm ../other/victim.txt",
    "setsid rm ../other/victim.txt",
    "stdbuf -o0 rm ../other/victim.txt",
    "ionice -c 3 rm ../other/victim.txt",
    "busybox rm ../other/victim.txt",
    "chroot / rm ../other/victim.txt",
    "flock lock rm ../other/victim.txt",
    "watch rm ../other/victim.txt",
]


@pytest.mark.parametrize("level", ["YOLO", "ROUTINE"])
@pytest.mark.parametrize("command", _ROUND2_DENY)
def test_round2_forms_denied_outside_root(world: dict[str, Path], level: str, command: str) -> None:
    assert verdict(level, world, command) in {"DENY", "ASK"}, command
    assert verdict(level, world, command) != "ALLOW", command


@pytest.mark.parametrize("command", ["mv a.txt evil", "mv a.txt evil/", "mv -t evil a.txt", "rm ../other/victim.txt"])
def test_round2_clear_cases_are_hard_stops(world: dict[str, Path], command: str) -> None:
    assert verdict("YOLO", world, command) == "DENY"


@pytest.mark.parametrize("level", ["YOLO", "ROUTINE"])
@pytest.mark.parametrize(
    "command",
    [
        "echo 'rm ../other/victim.txt' | sh",
        "echo 'rm ../other/victim.txt' | bash -s",
        "sh <<< 'rm ../other/victim.txt'",
        "sh < s.sh",
        "bash < /nonexistent/script.sh",
        "sh missing-script.sh",
        "flock lock -c 'rm ../other/victim.txt'",
    ],
)
def test_round2_stdin_or_unreadable_shell_scripts_never_allowed(
    world: dict[str, Path], level: str, command: str
) -> None:
    assert verdict(level, world, command) != "ALLOW", command


def test_round2_script_file_is_read_and_judged(world: dict[str, Path]) -> None:
    (world["root"] / "bad.sh").write_text("rm ../other/victim.txt\n")
    (world["root"] / "good.sh").write_text("rm a.txt\n")
    assert verdict("YOLO", world, "sh bad.sh") == "DENY"
    assert verdict("YOLO", world, "bash good.sh") == "ALLOW"


def test_round2_inside_root_forms_still_allowed(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "{ rm a.txt; }") == "ALLOW"
    assert verdict("YOLO", world, "if true; then rm a.txt; fi") == "ALLOW"
    assert verdict("YOLO", world, "nice rm a.txt") == "ALLOW"
    assert verdict("YOLO", world, "mv a.txt src/") == "ALLOW"
    assert verdict("YOLO", world, "echo hi | sh") == "ALLOW"
    assert verdict("YOLO", world, "grep rm README.md") == "ALLOW"


def test_round2_effects_for_symlinked_mv_destination(world: dict[str, Path]) -> None:
    eff = shell_file_effects("mv a.txt evil", str(world["root"]))
    assert str(world["outside"].resolve()) in eff.moves
    assert str(world["outside"].resolve() / "a.txt") in eff.moves


# ---- round 3: symlinked find start path, computed command words -----------------------------


@pytest.mark.parametrize(
    "command",
    ["find evil/ -delete", "find evil -delete", "find -L evil -delete", "find evil/ -exec rm {} +",
     "find evil/ -execdir rm {} \\;"],
)
def test_round3_find_start_through_symlink_is_resolved(world: dict[str, Path], command: str) -> None:
    eff = shell_file_effects(command, str(world["root"]))
    real = os.path.realpath(world["outside"])
    assert real in eff.deletes, eff
    assert eff.recursive
    assert verdict("YOLO", world, command) == "DENY"
    assert verdict("ROUTINE", world, command) == "DENY"


def test_round3_find_inside_root_still_allowed(world: dict[str, Path]) -> None:
    assert verdict("YOLO", world, "find build -delete") == "ALLOW"


@pytest.mark.parametrize("level", ["YOLO", "ROUTINE"])
@pytest.mark.parametrize(
    "command",
    ["A=rm; $A ../secret/x", "A=rm; $A a.txt", "A=rm; ${A} a.txt", "$(echo rm) a.txt", "`echo rm` a.txt",
     "eval rm a.txt", "source ./x.sh", ". ./x.sh", 'set -- rm a.txt; "$@"', "A=rm; \"$A\" a.txt"],
)
def test_round3_computed_command_word_asks(world: dict[str, Path], level: str, command: str) -> None:
    assert shell_file_effects(command, str(world["root"])).unsafe, command
    assert verdict(level, world, command) in {"ASK", "DENY"}, command
    assert verdict(level, world, command) != "ALLOW", command
