"""usage: time_harness.py <wt> <profile> [n_runs] [seed]"""
import os, subprocess, sys, time
from pathlib import Path

wt = Path(sys.argv[1]); profile = sys.argv[2]
n = int(sys.argv[3]) if len(sys.argv) > 3 else 1
seed = sys.argv[4] if len(sys.argv) > 4 else "12345"
tests = "tests/" + "properties" + "/python/8.2"
env = dict(os.environ)
env["PYTHONPATH"] = f"{wt}/src:/tmp/mutexp"
env["PYTHONDONTWRITEBYTECODE"] = "1"
env["CAPME_SEED"] = seed
for i in range(n):
    t = time.time()
    p = subprocess.run(
        [sys.executable, "-P", "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "--rootdir", str(wt),
         "-p", "capme_verification.pytest_capme", "-p", "capme_mut_plugin",
         f"--hypothesis-seed={seed}", f"--hypothesis-profile={profile}", tests],
        cwd=wt, env=env, capture_output=True, text=True)
    last = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else p.stderr[-300:]
    print(profile, "run", i, "rc", p.returncode, f"{time.time()-t:.1f}s", last, flush=True)
