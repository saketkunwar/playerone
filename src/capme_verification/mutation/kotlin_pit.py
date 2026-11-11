"""Kotlin Mutation_Gate runner on PIT (design V-3, V-4, "Mutation_Gate"; Req 24.5, 24.23; task 25.1).

Checks ``head`` out in a temporary worktree (never the user's tree), runs the Gradle PIT task
``:app:pitestDebug`` from ``src/android`` with the target classes narrowed to the packages of the
changed Kotlin files and the target tests narrowed to the task's locked harness package
(``capme.properties.<task_pkg>.*``), reads PIT's ``mutations.xml`` and hands the mutants to the
shared normaliser, which keeps only changed lines. A tool crash raises ``MutationToolError``.
No LLM calls.

The PIT plugin (``pl.droidsonroids.pitest`` 0.3.0, PIT 1.16.1, pitest-junit5-plugin 1.2.1) has no
command-line options for target classes and tests. The runner therefore passes a Gradle init
script (``-I``) that overrides the ``pitest`` extension after the build script is evaluated, so a
run on an older snapshot does not depend on that snapshot's ``app/build.gradle.kts``; it only
needs the plugin applied (true since the Android project was created).
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Literal

from capme_verification import snapshots
from capme_verification.harness import hashes
from capme_verification.harness.runner import (
    CommandResult,
    Executor,
    clean_env,
    default_executor,
)
from capme_verification.mutation import normalize
from capme_verification.mutation.python_mutmut import MutationToolError
from capme_verification.schemas import MutationOut

DEFAULT_TIMEOUT_S = 1800
ANDROID = "src/android"
KOTLIN_ROOT = "src/android/app/src/main/kotlin"
CAPME_ROOT = f"{KOTLIN_ROOT}/com/example/capme"
REPORT = "app/build/reports/pitest/debug/mutations.xml"  # relative to src/android
_TAIL = 2000
# One PIT worker: with the Gradle daemon (2 GiB heap) two workers exceeded a 6 GiB memory cap
# on a real run (task 24.4). See .kiro/steering/memory-budget.md.
PIT_THREADS = 1
_PACKAGE = re.compile(r"^\s*package\s+([A-Za-z_][\w.`]*)", re.MULTILINE)


def kotlin_gate_lines(lines: Mapping[str, set[int]]) -> dict[str, set[int]]:
    """Changed lines of CAPME Kotlin sources under ``com/example/capme`` in the app's main source set.

    Tests, instrumentation tests, build scripts and the vendored transport are excluded.
    """
    out: dict[str, set[int]] = {}
    for path, nums in lines.items():
        if not nums or not path.endswith(".kt") or not path.startswith(CAPME_ROOT + "/"):
            continue
        out[path] = set(nums)
    return out


def task_package(task_id: str) -> str:
    """Kotlin harness package segment: the task id with every ``.`` replaced by ``_`` (24.4 -> 24_4)."""
    return task_id.replace(".", "_")


def suite_filter(task_id: str, suite: Literal["hardened", "vanilla"]) -> str:
    """PIT target-test glob of the task's Kotlin tests."""
    if suite != "hardened":
        raise MutationToolError(
            "the Kotlin Mutation_Gate supports only the hardened suite: no Gradle test source set "
            "covers verification/vanilla")
    return f"capme.properties.{task_package(task_id)}.*"


def package_of(text: str) -> str | None:
    """The ``package`` declaration of a Kotlin source, without backticks."""
    m = _PACKAGE.search(text)
    return m.group(1).replace("`", "") if m else None


def target_classes(packages: set[str]) -> list[str]:
    """PIT class globs, one per changed package. Unchanged files of a package are mutated too;
    the normaliser's line filter drops their mutants."""
    return [f"{p}.*" for p in sorted(packages)]


def init_script(classes: list[str], tests: list[str], threads: int = PIT_THREADS) -> str:
    """Groovy init script that sets the run's PIT options after the app's build script ran.

    ``afterEvaluate`` makes these values win over the ``pitest { }`` block in the build script.
    """
    return (
        "allprojects { p ->\n"
        "  p.plugins.withId('pl.droidsonroids.pitest') {\n"
        "    p.afterEvaluate {\n"
        "      p.pitest {\n"
        f"        targetClasses = {json.dumps(classes)}\n"
        f"        targetTests = {json.dumps(tests)}\n"
        f"        threads = {int(threads)}\n"
        "        outputFormats = ['XML']\n"
        "        timestampedReports = false\n"
        "        failWhenNoMutations = false\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


def pit_command(script: Path) -> list[str]:
    """Command run from ``src/android``."""
    return ["./gradlew", "-I", str(script), ":app:pitestDebug"]


def parse_report(text: str, files: Mapping[tuple[str, str], str]) -> list[normalize.RawMutant]:
    """Read a PIT ``mutations.xml`` into raw mutants.

    ``files`` maps (package, source file name) to the repo-relative path of a changed source, so a
    file whose directory does not follow its package still resolves. Other mutants get the path the
    package implies and are later dropped by the line filter if that file did not change.
    """
    try:
        root = ET.fromstring(text)
    except ET.ParseError as err:
        raise MutationToolError(f"PIT report is not valid XML: {err}") from None
    if root.tag != "mutations":
        raise MutationToolError(f"PIT report root is <{root.tag}>, expected <mutations>")
    out: list[normalize.RawMutant] = []
    for m in root.iter("mutation"):
        status = m.get("status")
        source = (m.findtext("sourceFile") or "").strip()
        cls = (m.findtext("mutatedClass") or "").strip()
        line_text = (m.findtext("lineNumber") or "").strip()
        if not status or not source or not cls or not line_text.isdigit():
            raise MutationToolError(f"malformed PIT mutation: {ET.tostring(m, encoding='unicode')[:300]}")
        pkg = cls.split("$", 1)[0].rpartition(".")[0]
        path = files.get((pkg, source)) or str(PurePosixPath(KOTLIN_ROOT, *pkg.split("."), source))
        mutator = (m.findtext("mutator") or "unknown").strip().rpartition(".")[2]
        out.append(normalize.RawMutant(
            "pit", path, int(line_text), mutator, status, (m.findtext("description") or "").strip()))
    return out


def _tail(res: CommandResult) -> str:
    return (res.stdout + res.stderr)[-_TAIL:]


def run_kotlin_mutation(
    repo: Path,
    task_id: str,
    base: str,
    head: str,
    suite: Literal["hardened", "vanilla"] = "hardened",
    *,
    threshold: float = normalize.MUTATION_KILL_THRESHOLD,
    seed: int | None = None,
    executor: Executor = default_executor,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> MutationOut:
    """Mutation-test the Kotlin changes of ``base..head`` against the task's ``suite``.

    Returns an empty, not-passed result when no CAPME Kotlin source line changed. Raises
    ``MutationToolError`` when Gradle or PIT fails, or the suite directory is absent in ``head``.
    """
    repo = Path(repo)
    lines = kotlin_gate_lines(snapshots.changed_lines(repo, base, head))
    if not lines:
        return normalize.empty_result()
    tests = suite_filter(task_id, suite)
    suite_dir = hashes.task_dirs(task_id)["kotlin"]
    with snapshots.temp_worktree(repo, head) as wt:
        if not (wt / suite_dir).is_dir():
            raise MutationToolError(f"suite directory {suite_dir} does not exist in {head[:12]}")
        files: dict[tuple[str, str], str] = {}
        for path in sorted(lines):
            src = wt / path
            if not src.is_file():
                continue
            pkg = package_of(src.read_text(encoding="utf-8"))
            if pkg is None:
                raise MutationToolError(f"{path} has no package declaration")
            files[(pkg, src.name)] = path
        if not files:
            return normalize.empty_result()
        android = wt / ANDROID
        local = repo / ANDROID / "local.properties"  # git-ignored; holds sdk.dir
        if local.is_file() and not (android / "local.properties").exists():
            shutil.copyfile(local, android / "local.properties")
        with tempfile.TemporaryDirectory(prefix="capme-mut-kt-") as scratch:
            script = Path(scratch) / "capme-pit.init.gradle"
            script.write_text(init_script(target_classes({p for p, _ in files}), [tests]), encoding="utf-8")
            env = clean_env({"CAPME_SEED": str(seed if seed is not None else 0)})
            run = executor(pit_command(script), android, env, timeout)
        if run.returncode != 0:
            raise MutationToolError(f"gradle pitestDebug exited with code {run.returncode}: {_tail(run)}")
        report = android / REPORT
        if not report.is_file():
            raise MutationToolError(f"PIT wrote no report at {ANDROID}/{REPORT}: {_tail(run)}")
        raw = parse_report(report.read_text(encoding="utf-8"), files)
    mutants = normalize.filter_to_lines(normalize.normalize(raw), lines)
    return normalize.summarize(mutants, threshold)
