"""Shared helpers for the mutation experiment (throwaway; imports the real gate code)."""
import os, shutil, sys, signal, subprocess, time, json
from pathlib import Path

sys.path.insert(0, "/home/saket/playerone/src")
from capme_verification import snapshots
from capme_verification.mutation import python_mutmut as pm, normalize
from capme_verification.harness.runner import seed_for, clean_env

REPO = Path("/home/saket/playerone")
BASE, HEAD = Path("/tmp/mutexp/revs").read_text().split()
WT0 = Path("/tmp/mutexp/wt0")
TASK = "8.2"
TESTS = pm.suite_dir(TASK, "hardened")
PY = "/home/saket/playerone/.venv/bin/python"

def gate_lines():
    return pm.python_gate_lines(snapshots.changed_lines(REPO, BASE, HEAD))

def patch_all(lines):
    return snapshots._git(REPO, "diff", "-U0", "--no-renames", "--no-color", BASE, HEAD, "--", *sorted(lines)).stdout

def patch_range(wt, file, a, b):
    """Synthetic -U0 patch adding lines a..b of `file` (valid because the files are new)."""
    src = (Path(wt) / file).read_text().splitlines()
    b = min(b, len(src)); n = b - a + 1
    body = "\n".join("+" + l for l in src[a-1:b])
    return f"diff --git a/{file} b/{file}\nindex 0000000..1111111 100644\n--- a/{file}\n+++ b/{file}\n@@ -{a-1},0 +{a},{n} @@\n{body}\n"

def make_copy(dst):
    dst = Path(dst)
    if dst.exists(): shutil.rmtree(dst)
    shutil.copytree(WT0, dst, symlinks=True, ignore=shutil.ignore_patterns(".git", ".hypothesis", "__pycache__", "pre-plans", "docs", "powers", "transport"))
    return dst

def runner_for(wt, profile, seed, plugin_extra=True):
    args = [PY, "-P", os.environ.get("CAPME_WRAPPER", str(pm.PYTEST_EXIT1)), "-x", "-q", "-p", "no:cacheprovider", "--rootdir", str(wt),
            "-p", "capme_verification.pytest_capme"]
    if plugin_extra: args += ["-p", "capme_mut_plugin"]
    args += [f"--hypothesis-seed={seed}", f"--hypothesis-profile={profile}", TESTS]
    import shlex
    return " ".join(shlex.quote(a) for a in args)

def env_for(wt, scratch, seed, examples=None):
    e = clean_env({"CAPME_SEED": str(seed), "CAPME_TELEMETRY_PATH": str(Path(scratch)/"telemetry.jsonl"),
                   "PYTHONPATH": f"{wt}/src:/tmp/mutexp"})
    if examples: e["CAPME_MUT_EXAMPLES"] = str(examples)
    e["CAPME_MUT_RUN_TIMEOUT"] = os.environ.get("CAPME_MUT_RUN_TIMEOUT", "30")
    return e

def mutmut_cmd(files, patch, runner, extra=()):
    return [PY, "-m", "mutmut", "run", "--CI", "--no-progress", "--use-patch-file", str(patch),
            "--paths-to-mutate", ",".join(sorted(files)), "--runner", runner, "--tests-dir", TESTS, *extra]

def run_budget(cmd, cwd, env, budget, log):
    """Run with wall budget; on expiry SIGINT the group (so mutmut restores sources), then SIGKILL."""
    t = time.time()
    with open(log, "w") as lf:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            p.wait(timeout=budget); timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(p.pid, signal.SIGINT)
            try: p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL); p.wait()
    return p.returncode, timed_out, time.time() - t

def junit(cwd, env):
    r = subprocess.run(pm.mutmut_junit_command(), cwd=cwd, env=env, capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr

def restore_sources(wt, files):
    for f in files:
        shutil.copyfile(WT0 / f, Path(wt) / f)
