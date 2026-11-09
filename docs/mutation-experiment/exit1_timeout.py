"""Experiment wrapper: pytest_exit1 semantics + hard per-run wall limit (CAPME_MUT_RUN_TIMEOUT s).
A run that exceeds the limit is reported as exit 1 (killed); normalize counts TIMEOUT as killing anyway."""
import os, signal, subprocess, sys
sys.path.insert(0, "/home/saket/playerone/src")
from capme_verification.mutation.pytest_exit1 import map_exit_code, _preexec

limit = float(os.environ.get("CAPME_MUT_RUN_TIMEOUT", "30"))
p = subprocess.Popen([sys.executable, "-m", "pytest", *sys.argv[1:]], preexec_fn=_preexec(), start_new_session=True)
try:
    rc = p.wait(timeout=limit)
except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGKILL); p.wait(); rc = 1
sys.exit(map_exit_code(rc))
