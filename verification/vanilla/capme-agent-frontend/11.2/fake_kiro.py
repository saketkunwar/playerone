"""Scriptable fake `kiro-cli acp` for the vanilla 11.2 suite. Behaviour comes from the JSON in KIRO_FAKE."""
import json
import os
import sys
import time

S = json.loads(os.environ.get("KIRO_FAKE", "{}"))
LOG = os.environ.get("KIRO_FAKE_LOG")


def log(entry):
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(entry) + "\n")


def out(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def reply(rid, result):
    out({"jsonrpc": "2.0", "id": rid, "result": result})


log({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": sorted(os.environ), "pgid_is_pid": os.getpgrp() == os.getpid()})
for line in S.get("stderr", []):
    sys.stderr.write(line + "\n")
    sys.stderr.flush()
if S.get("exit_before_init"):
    sys.exit(S["exit_before_init"])

MODES = S.get("modes", ["vibe", "plan"])
CONFIG = [
    {"id": "model", "options": [{"value": m} for m in S.get("models", ["m1", "m2"])], "currentValue": "m1"},
    {"id": "autopilot", "options": [{"value": "on"}, {"value": "off"}], "currentValue": "off"},
]


def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    msg = json.loads(line)
    log({"in": msg})
    return msg


while True:
    m = read()
    method, rid = m.get("method"), m.get("id")
    if method == "initialize":
        if S.get("init_silent"):
            time.sleep(60)
        if S.get("init_error"):
            out({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": S["init_error"]}})
            continue
        reply(rid, {"protocolVersion": S.get("protocol_version", 1), "agentCapabilities": {"loadSession": True}})
    elif method in ("session/new", "session/load"):
        if method == "session/load":
            for u in S.get("load_replay", []):
                out({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": u}})
        reply(rid, {"sessionId": "s1", "modes": {"currentModeId": "vibe", "availableModes": [{"id": x} for x in MODES]}, "configOptions": CONFIG})
    elif method == "session/set_config_option":
        p = m["params"]
        opts = [dict(o, currentValue=p["value"]) if o["id"] == p["configId"] else o for o in CONFIG]
        reply(rid, {"configOptions": opts})
    elif method == "session/set_mode":
        reply(rid, {})
    elif method == "session/cancel":
        pass
    elif method == "session/prompt":
        for u in S.get("prompt_updates", []):
            out({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": u}})
        for g in range(S.get("garbage_lines", 0)):
            sys.stdout.write("this is not json %d\n" % g)
            sys.stdout.flush()
        for req in S.get("prompt_requests", []):
            out(req)
            while True:  # wait for the client's answer
                r = read()
                if r.get("id") == req["id"] and "method" not in r:
                    break
        if S.get("crash_on_prompt"):
            for i in range(S.get("crash_stderr", 0)):
                sys.stderr.write("crash line %d\n" % i)
            sys.stderr.flush()
            os._exit(3)
        time.sleep(S.get("prompt_delay", 0))
        reply(rid, {"stopReason": S.get("stop_reason", "end_turn")})
    else:
        if rid is not None:
            out({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "nope"}})
