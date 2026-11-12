#!/usr/bin/env python3
"""Adapter between a Kiro workflow `command` watch node and the CAPME pipeline CLI.

Why this exists: a workflow has no plain "run a command" step. The documented way to run a
program is a `watch` node with handler "command". That handler writes one JSON object to this
program's stdin and expects one JSON object on stdout (docs: kiro.dev/docs/workflows/authoring,
"Watch anything else with command"). The pipeline hook CLI speaks a different protocol (Kiro hook
stdin JSON, exit code 2 blocks), so this file translates between them.

Rules this file follows:
  * It makes no LLM calls.
  * It never writes the Tier_Registry, the Gate_Status_File, or anything under src/, tests/ or verification/.
    It only READS verification/tier_registry.json and verification/gate_status.json.
  * It writes only .kiro/workflow-output/<task_id>/gate.json.
  * Fail closed: any problem exits 2, which the workflow runtime treats as a failed node
    ("Exit 2 fails the node as invalid input"). This is how Req 24.39 realises exit code 2.
  * stdout carries exactly one JSON object. Diagnostics go to stderr.

Modes (first command-line argument):
  describe   read-only lookup of the task's Tier_Registry entry
  pre        run `python -m capme_verification.hook pre`   (Req 24.12 to 24.19)
  post       run `python -m capme_verification.hook post` synchronously (CAPME_POST_SYNC=1; the hook otherwise detaches the
             gate into a background worker and returns 'FAILED, gate in progress'), then copy the task's status to gate.json
  vanilla    skips: `hook backfill` and run_vanilla_baseline are not built yet (tasks.md task 32.2). Mutation testing is
             not part of the gate (docs/mutation-testing.md).

TODO(verify): confirm the remaining TODO(verify) notes below against a real workflow run.
"""
import json
import os
import re
import subprocess
import sys

PYTHON = ".venv/bin/python"  # design.md "Bootstrap order"
ENGINE = "capme-engine"
SPEC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")  # a directory name under .kiro/specs/; used as data, never as shell text
REGISTRY = "verification/tier_registry.json"
GATE_STATUS = "verification/gate_status.json"
OUT_DIR = ".kiro/workflow-output"
TASK_ID_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")  # task ids look like 12.2; used as data, never as shell text
TAIL = 2000

# Adapter-side timeouts. They are shorter than the per-poll commandTimeoutSec in the recipe,
# so a hang exits 2 here instead of being killed by Kiro and treated as an idle poll.
TIMEOUTS = {"pre": 900, "post": 1800, "vanilla": 1800}  # seconds; pre/post match the hook files in design.md


class Fail(Exception):
    pass


def emit(payload):
    # "new-activity" completes the watch entry. Not "terminal-state": that result is latched
    # for stopWhen and would carry over when a repeat re-enters the node.
    sys.stdout.write(json.dumps({"outcome": "new-activity", "cursor": {"done": True},
                                 "payload": json.dumps(payload)}) + "\n")


def tail(text):
    return text[-TAIL:] if text else ""


def read_json(path, what):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise Fail(f"{what} is missing: {path}")
    except (OSError, ValueError) as exc:
        raise Fail(f"{what} cannot be parsed: {path} ({type(exc).__name__})")


def ref_of(spec, task_id):
    """Bare id for the engine spec, "<spec>/<id>" otherwise (same rule as capme_verification.specs.ref)."""
    return task_id if spec == ENGINE else f"{spec}/{task_id}"


def lookup(doc, task_id, spec=ENGINE):
    """Entry of (spec, task_id).

    Tier_Registry v2: {"specs": {spec: {"tasks": [{"task_id": ...}]}}}. Gate_Status_File v2:
    {"tasks": {"<spec>/<id>": rec}}. The v1 shapes (a "tasks" list, or a "tasks" mapping keyed by
    bare id) hold the engine spec only.
    """
    if not isinstance(doc, dict):
        return None
    registry_v2 = isinstance(doc.get("specs"), dict)
    if registry_v2:
        section = doc["specs"].get(spec)
        doc = section if isinstance(section, dict) else {}
    tasks = doc.get("tasks")
    if isinstance(tasks, dict) and f"{spec}/{task_id}" in tasks:
        return tasks[f"{spec}/{task_id}"]
    if not (registry_v2 or spec == ENGINE):
        return None
    for container in (doc, tasks):
        if isinstance(container, dict) and task_id in container:
            return container[task_id]
        if isinstance(container, list):  # a registry section: "tasks" is a list of {"task_id": ...} entries
            for item in container:
                if isinstance(item, dict) and item.get("task_id") == task_id:
                    return item
    return None


# `t` is a task ref: the bare id for the engine spec, "<spec>/<id>" for any other (capme_verification.specs).
LOCK_SNIPPET = (
    "import sys, pathlib\n"
    "from capme_verification.harness import hashes\n"
    "root = pathlib.Path('.').resolve(); t = sys.argv[1]\n"
    "if t in hashes.read_hashes(root):\n"
    "    print('already locked'); sys.exit(0)\n"
    "out = hashes.lock_harness(root, t)\n"
    "print('locked %d file(s)' % len(out.harness_files))\n"
)


def lock_if_needed(task_id):  # task_id here is the ref
    """Lock the Verifier's harness once, before the first Builder attempt (Req 24.3).

    The locked-tests post hook does this on the manual route; the workflow has no such step.
    A task already recorded is never re-locked, so a Builder edit cannot be re-hashed as valid.
    """
    if not os.path.exists(PYTHON):
        raise Fail(f"{PYTHON} not found; bootstrap (tasks.md task 1.1) has not run")
    proc = subprocess.run([PYTHON, "-c", LOCK_SNIPPET, task_id], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": "src"})
    if proc.returncode != 0:
        raise Fail(f"lock_harness failed: {tail(proc.stderr) or tail(proc.stdout)}")


def run_hook(mode, task_id, spec=ENGINE):
    if not os.path.exists(PYTHON):
        raise Fail(f"{PYTHON} not found; bootstrap (tasks.md task 1.1) has not run")
    payload = json.dumps({"task_id": task_id, "spec": spec,
                          "tasks_file": f".kiro/specs/{spec}/tasks.md"})  # field names from design.md "CLI contract"
    hook_mode = "backfill" if mode == "vanilla" else mode
    try:
        run_kwargs = {}
        if hook_mode == "post":
            # `hook post` otherwise hands the gate to a detached worker and returns at once with the
            # pessimistic FAILED 'gate in progress'; the workflow needs the final status.
            run_kwargs["env"] = {**os.environ, "CAPME_POST_SYNC": "1"}
        proc = subprocess.run([PYTHON, "-m", "capme_verification.hook", hook_mode], input=payload,
                              capture_output=True, text=True, timeout=TIMEOUTS[mode], **run_kwargs)
    except subprocess.TimeoutExpired:
        raise Fail(f"hook {hook_mode} exceeded {TIMEOUTS[mode]} s")
    sys.stderr.write(tail(proc.stderr) + "\n")
    # pre blocks with exit 2 (Req 24.14 to 24.19). post must always exit 0 (Req 24.21).
    # Any other code is treated as a failure too, so the run never continues past a crashed gate.
    if proc.returncode != 0:
        raise Fail(f"hook {hook_mode} exited {proc.returncode}: {tail(proc.stderr) or tail(proc.stdout)}")
    return tail(proc.stdout)


def write_gate(task_id, record):
    os.makedirs(os.path.join(OUT_DIR, task_id), exist_ok=True)
    with open(os.path.join(OUT_DIR, task_id, "gate.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh)


def read_gate(task_id):
    try:
        with open(os.path.join(OUT_DIR, task_id, "gate.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode not in ("describe", "pre", "post", "vanilla"):
        raise Fail(f"unknown mode {mode!r}")
    poll = json.load(sys.stdin)
    task_id = str(poll.get("config", {}).get("task_id", ""))
    if not TASK_ID_RE.match(task_id):
        raise Fail(f"task_id {task_id!r} is not a task number like 12.2")
    spec = str(poll.get("config", {}).get("spec") or ENGINE)  # the recipe's `spec` input; blank means the engine
    if not SPEC_RE.match(spec):
        raise Fail(f"spec {spec!r} is not a directory name under .kiro/specs/")
    ref = ref_of(spec, task_id)

    if mode == "describe":
        entry = lookup(read_json(REGISTRY, "Tier_Registry"), task_id, spec)
        # Req 24.13: absent from the registry means Tier 2 with a warning.
        emit({"ok": True, "task_id": task_id, "spec": spec, "in_registry": entry is not None, "entry": entry,
              "warning": None if entry is not None else f"task {task_id} not in Tier_Registry; treated as Tier 2"})
    elif mode == "pre":
        lock_if_needed(ref)
        out = run_hook("pre", task_id, spec)
        emit({"ok": True, "task_id": task_id, "spec": spec, "hook": "pre", "stdout_tail": out})
    elif mode == "post":
        out = run_hook("post", task_id, spec)
        entry = lookup(read_json(GATE_STATUS, "Gate_Status_File"), task_id, spec)
        status = entry if isinstance(entry, str) else (entry or {}).get("status", "UNKNOWN")
        reason = None if isinstance(entry, str) or not entry else entry.get("reason")
        # "stop" tells the recipe's repeat to end: PASSED, or ARBITRATING (the hook's third consecutive FAILED, Req 24.27).
        # The failure count lives in the pipeline, not here, so a relaunched run stops as soon as the hook says so.
        write_gate(ref, {"task_id": task_id, "spec": spec, "status": status, "reason": reason,
                             "stop": status in ("PASSED", "ARBITRATING")})
        # A FAILED status is a normal result, not an adapter error: PostTaskExec never blocks (Req 24.21).
        emit({"ok": True, "task_id": task_id, "spec": spec, "hook": "post", "status": status, "reason": reason, "stdout_tail": out})
    else:  # vanilla
        gate = read_gate(ref)
        if gate.get("status") != "PASSED":
            emit({"ok": True, "task_id": task_id, "skipped": True,
                  "reason": f"gate status is {gate.get('status', 'missing')}, not PASSED"})
            return
        # `hook backfill` and run_vanilla_baseline are not built yet (tasks.md task 32.2) and `hook backfill`
        # exits 2 today, which would fail the whole run. Mutation testing is not part of the gate
        # (docs/mutation-testing.md). run_hook's vanilla plumbing is kept for when 32.2 lands.
        emit({"ok": True, "task_id": task_id, "skipped": True,
              "reason": "run_vanilla_baseline and `hook backfill` are not built yet (tasks.md task 32.2); "
                        f"the vanilla suite is written under verification/vanilla/{ref}/ but not executed by the pipeline"})


if __name__ == "__main__":
    try:
        main()
    except Fail as exc:
        sys.stderr.write(f"capme_step: {exc}\n")
        sys.exit(2)
    except BaseException as exc:  # fail closed; an exit code other than 2 would be an idle poll and retry
        sys.stderr.write(f"capme_step: unexpected {type(exc).__name__}\n")
        sys.exit(2)
