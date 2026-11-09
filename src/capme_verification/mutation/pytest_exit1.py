"""Run pytest and report a failure as exit code 1, for mutmut 2.5.x (Req 24.5, 24.23).

mutmut 2.5.1 decides a mutant's fate from the runner's exit code: ``returncode != 1`` means
"tests passed", so the mutant is recorded as a survivor. Only pytest's exit code 1 ("tests
failed") is mapped to a kill. A mutant that breaks an import makes pytest stop at collection
with exit code 2, an internal error is exit code 3 and a usage error is exit code 4. Left
alone, mutmut would count all three as survivors although the harness failed on the mutant.

Mapping applied to the exit code of ``python -m pytest <args>``:

* ``0``: tests passed. Reported as ``0`` (mutant survived; baseline accepted).
* ``5``: no tests collected. Reported as ``5``. mutmut treats it as "not 1", so a mutant run
  that collects nothing is a survivor, never a kill. The baseline run needs exactly ``0``, so a
  suite that collects nothing makes mutmut stop with an error, which the gate raises as
  ``MutationToolError``.
* any other value, including a negative value (pytest killed by a signal such as SIGSEGV or
  the out-of-memory killer): reported as ``1`` (killed). The baseline run needs ``0`` too, so
  an environment problem that is independent of the mutant stops the run at the baseline.

pytest runs in a child process. On Linux the child gets ``PR_SET_PDEATHSIG`` so that it dies
when mutmut kills this wrapper on a timeout, instead of running on as an orphan.
No LLM calls.
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Sequence

PASSED = 0
FAILED = 1
NO_TESTS_COLLECTED = 5


def map_exit_code(code: int) -> int:
    """Map a pytest exit code to the code mutmut should see."""
    if code in (PASSED, NO_TESTS_COLLECTED):
        return code
    return FAILED


def _die_with_parent() -> None:  # pragma: no cover - runs in the forked child
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(1, 9)  # PR_SET_PDEATHSIG, SIGKILL
    except (OSError, AttributeError):
        pass


def _preexec() -> Callable[[], None] | None:
    return _die_with_parent if sys.platform.startswith("linux") else None


def main(argv: Sequence[str]) -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *argv],
        preexec_fn=_preexec(),
        check=False,
    )
    return map_exit_code(proc.returncode)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
