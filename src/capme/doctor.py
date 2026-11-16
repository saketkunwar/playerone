"""The Doctor (design A22; Req 22.4, 22.5).

``run_doctor`` runs the checks of Req 22.4 in order, each with a 10 s timeout, and reports PASS
or FAIL with a fix hint. It prints no secret value: a detail names a source, a path, a status
code or a size, never a key or a token. It makes no model generation call: the Model API check
lists models, and the ACP check stops after ``initialize``.

``python -m capme.doctor`` prints ``PASS name: detail`` or ``FAIL name: detail (fix: ...)`` and
exits 1 when a check failed. ``GET /api/doctor`` (``build_doctor_router``) returns the same data.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import sys
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter

from capme.agent.limits import check_memory_floor
from capme.config import (
    MIN_TOKEN_LENGTH,
    ConfigError,
    FrontendConfig,
    Settings,
    parse_size,
)
from capme.security.bind import resolve_bind_address
from capme.security.redact import redact
from capme.security.startup import load_tls_context

CHECK_TIMEOUT_S = 10.0
MIN_FREE_DISK_BYTES = 2 * 1024**3
_GIB = 1024**3

__all__ = [
    "CHECK_TIMEOUT_S",
    "CheckResult",
    "DoctorEnv",
    "build_doctor_router",
    "format_result",
    "report_json",
    "run_doctor",
]


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    fix: str = ""


@dataclass
class DoctorEnv:
    settings: Settings | None
    frontend: FrontendConfig
    data_dir: Path
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    projects: Callable[[], Awaitable[list[Any]]] | None = None
    settings_error: str | None = None


def _pass(name: str, detail: str) -> CheckResult:
    return CheckResult(name, True, detail)


def _fail(name: str, detail: str, fix: str) -> CheckResult:
    return CheckResult(name, False, detail, fix)


async def _run(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=dict(env),
    )
    try:
        out, _ = await proc.communicate()
    except BaseException:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode("utf-8", "replace").strip()


async def check_kiro_cli(env: DoctorEnv) -> CheckResult:
    name = "kiro-cli"
    found = shutil.which(env.frontend.agent.kiro_bin)
    if found is None:
        return _fail(name, f"{env.frontend.agent.kiro_bin} is not on PATH",
                     "install kiro-cli or set [agent].kiro_bin in config/capme.toml")
    code, out = await _run([found, "--version"], env.environ)
    if code != 0:
        return _fail(name, f"{found} --version exited {code}", "reinstall kiro-cli")
    return _pass(name, f"{found} {out.splitlines()[0] if out else ''}".strip())


async def check_kiro_login(env: DoctorEnv) -> CheckResult:
    name = "kiro-cli login"
    found = shutil.which(env.frontend.agent.kiro_bin)
    if found is None:
        return _fail(name, "kiro-cli is not on PATH", "install kiro-cli, then run kiro-cli login")
    code, _ = await _run([found, "whoami"], env.environ)
    if code != 0:
        return _fail(name, f"kiro-cli whoami exited {code}", "run: kiro-cli login")
    return _pass(name, "logged in")


async def check_acp(env: DoctorEnv) -> CheckResult:
    """Spawn ``kiro-cli acp``, send ``initialize``, close. No session is created."""
    name = "ACP initialize"
    found = shutil.which(env.frontend.agent.kiro_bin)
    if found is None:
        return _fail(name, "kiro-cli is not on PATH", "install kiro-cli")
    proc = await asyncio.create_subprocess_exec(
        found, "acp", "--agent-engine", "v3",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=dict(env.environ),
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        request = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": 1,
                       "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}},
        }
        proc.stdin.write((json.dumps(request) + "\n").encode())
        await proc.stdin.drain()
        while True:
            line = await proc.stdout.readline()
            if not line:
                return _fail(name, "kiro-cli exited before it answered initialize",
                             "run kiro-cli acp by hand and read its error; run kiro-cli login")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == 1:
                break
        if "error" in message:
            return _fail(name, "initialize returned an error", "run: kiro-cli login")
        version = (message.get("result") or {}).get("protocolVersion")
        if version != 1:
            return _fail(name, f"protocol version {version!r}, need 1", "update kiro-cli")
        return _pass(name, "protocol version 1")
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()


def _muse_source(env: DoctorEnv) -> tuple[str, Path | None]:
    if env.environ.get("MODEL_API_KEY"):
        return "MODEL_API_KEY environment variable", None
    path = Path(env.environ.get("CAPME_MUSE_AUTH_FILE") or env.frontend.muse.auth_file).expanduser()
    return f"auth file {path}", path


async def check_muse_key(env: DoctorEnv) -> CheckResult:
    from capme.llm.muse_provider import load_muse_key

    name = "Muse key"
    source, path = _muse_source(env)
    try:
        load_muse_key(env.environ, env.frontend.muse.auth_file)
    except ConfigError as exc:
        return _fail(name, str(exc), "set MODEL_API_KEY, or create the auth file and chmod 600 it")
    if path is None:
        return _pass(name, f"source: {source}")
    mode = stat.S_IMODE(path.stat().st_mode)
    return _pass(name, f"source: {source}, mode {mode:04o}")


async def check_model_api(env: DoctorEnv) -> CheckResult:
    from capme.llm.muse_provider import load_muse_key

    name = "Model API"
    try:
        key = load_muse_key(env.environ, env.frontend.muse.auth_file)
    except ConfigError:
        return _fail(name, "no Muse key", "fix the Muse key check first")
    base = env.frontend.muse.base_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=CHECK_TIMEOUT_S - 1) as client:
            response = await client.get(f"{base}/v1/models", headers={"Authorization": f"Bearer {key.get_secret_value()}"})
    except httpx.HTTPError as exc:
        return _fail(name, f"{base}/v1/models: {type(exc).__name__}", "check the network and [muse].base_url")
    if response.status_code != 200:
        return _fail(name, f"{base}/v1/models answered HTTP {response.status_code}",
                     "check the Muse key and [muse].base_url")
    return _pass(name, f"{base}/v1/models answered HTTP 200")


async def check_ollama(env: DoctorEnv) -> CheckResult:
    name = "Ollama and tev1"
    host = (env.settings.ollama_host if env.settings is not None else
            env.environ.get("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=CHECK_TIMEOUT_S - 1) as client:
            response = await client.get(f"{host}/api/tags")
    except httpx.HTTPError as exc:
        return _fail(name, f"{host}: {type(exc).__name__}", "start Ollama: systemctl start ollama")
    if response.status_code != 200:
        return _fail(name, f"{host}/api/tags answered HTTP {response.status_code}", "restart Ollama")
    try:
        models = [str(m.get("name", "")) for m in response.json().get("models", [])]
    except (ValueError, AttributeError):
        return _fail(name, "unreadable model list", "restart Ollama")
    if not any(m == "tev1" or m.startswith("tev1:") for m in models):
        return _fail(name, f"{host} is up but lists no tev1 model", "create the tev1 model in Ollama")
    return _pass(name, f"{host} lists tev1")


async def check_memory(env: DoctorEnv) -> CheckResult:
    from capme.agent.gateway import available_memory_bytes

    name = "Memory"
    floor = parse_size(env.frontend.limits.memory_floor)
    available = available_memory_bytes()
    decision = check_memory_floor(available, floor)
    shown = f"{available / _GIB:.1f} GiB available, floor {floor / _GIB:.1f} GiB"
    if not decision.allowed:
        return _fail(name, shown, "stop other jobs or unload tev1, or lower [limits].memory_floor")
    return _pass(name, shown)


async def check_disk(env: DoctorEnv) -> CheckResult:
    name = "Disk"
    target = env.data_dir
    while not target.exists() and target != target.parent:
        target = target.parent
    free = shutil.disk_usage(target).free
    shown = f"{free / _GIB:.1f} GiB free in {env.data_dir}"
    if free < MIN_FREE_DISK_BYTES:
        return _fail(name, shown, "free at least 2 GiB in the data directory")
    return _pass(name, shown)


async def check_systemd(env: DoctorEnv) -> CheckResult:
    name = "systemd user scope"
    if shutil.which("systemd-run") is None:
        return _fail(name, "systemd-run is not on PATH", "install systemd, or run on a host that has it")
    code, _ = await _run(["systemd-run", "--user", "--scope", "-q", "true"], env.environ)
    if code != 0:
        return _fail(name, f"systemd-run --user --scope exited {code}",
                     "log in through a systemd user session; check loginctl enable-linger")
    return _pass(name, "systemd-run --user --scope works")


async def check_bind_and_token(env: DoctorEnv) -> CheckResult:
    name = "Bind address and token"
    settings = env.settings
    if settings is None:
        return _fail(name, env.settings_error or "settings did not load",
                     "set CAPME_BEARER_TOKEN (32 characters or more) in config/secrets.env")
    problems: list[str] = []
    if len(settings.bearer_token.get_secret_value()) < MIN_TOKEN_LENGTH:
        problems.append(f"token shorter than {MIN_TOKEN_LENGTH} characters")
    try:
        host = resolve_bind_address(settings.bind_address)
    except ConfigError as exc:
        host = ""
        problems.append(str(exc))
    try:
        load_tls_context(settings.tls_cert, settings.tls_key)
    except ConfigError as exc:
        problems.append(str(exc))
    if problems:
        return _fail(name, "; ".join(problems), "set CAPME_BIND_ADDRESS, CAPME_TLS_CERT, CAPME_TLS_KEY and a long token")
    return _pass(name, f"binds {host}; token length ok; TLS material loads")


async def check_projects(env: DoctorEnv) -> CheckResult:
    from capme.agent.projects import ProjectError, validate_paths

    name = "Project paths"
    if env.projects is None:
        return _pass(name, "no project store")
    projects = [p for p in await env.projects() if not p.archived]
    bad: list[str] = []
    for project in projects:
        try:
            validate_paths(project.root, project.source_folders)
        except ProjectError as exc:
            bad.append(f"{project.name}: {exc}")
    if bad:
        return _fail(name, "; ".join(bad), "edit the Project or restore the folder")
    return _pass(name, f"{len(projects)} project(s), every path is readable")


CHECKS: tuple[tuple[str, Callable[[DoctorEnv], Awaitable[CheckResult]]], ...] = (
    ("kiro-cli", check_kiro_cli),
    ("kiro-cli login", check_kiro_login),
    ("ACP initialize", check_acp),
    ("Muse key", check_muse_key),
    ("Model API", check_model_api),
    ("Ollama and tev1", check_ollama),
    ("Memory", check_memory),
    ("Disk", check_disk),
    ("systemd user scope", check_systemd),
    ("Bind address and token", check_bind_and_token),
    ("Project paths", check_projects),
)


async def run_doctor(env: DoctorEnv) -> list[CheckResult]:
    """Run every check in order; a check that raises or exceeds 10 s is a FAIL."""
    results: list[CheckResult] = []
    for name, check in CHECKS:
        try:
            result = await asyncio.wait_for(check(env), CHECK_TIMEOUT_S)
        except TimeoutError:
            result = _fail(name, f"no answer within {CHECK_TIMEOUT_S:.0f} s", "try again; check the service")
        except Exception as exc:
            result = _fail(name, f"check failed: {type(exc).__name__}", "see the CAPME log")
        results.append(CheckResult(result.name, result.ok, redact(result.detail), redact(result.fix)))
    return results


def format_result(result: CheckResult) -> str:
    if result.ok:
        return f"PASS {result.name}: {result.detail}"
    return f"FAIL {result.name}: {result.detail} (fix: {result.fix})"


def report_json(results: list[CheckResult]) -> dict[str, Any]:
    return {
        "ok": all(r.ok for r in results),
        "checks": [
            {"name": r.name, "status": "PASS" if r.ok else "FAIL", "detail": r.detail, "fix": r.fix}
            for r in results
        ],
    }


def build_doctor_router(get_env: Callable[[], Awaitable[DoctorEnv]]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/doctor")
    async def doctor() -> dict[str, Any]:
        return report_json(await run_doctor(await get_env()))

    return router


def main() -> int:
    from capme.config import load_frontend_config, load_settings

    settings: Settings | None
    error: str | None = None
    try:
        settings = load_settings()
    except ConfigError as exc:
        settings, error = None, redact(str(exc))
    root = Path(os.environ.get("CAPME_ROOT", "."))
    frontend = load_frontend_config(root / "config" / "capme.toml")
    data_dir = root / "data"

    async def projects() -> list[Any]:
        from capme.agent.projects import ProjectStore

        store = ProjectStore(data_dir / "capme_l3.db")
        try:
            return await store.list()
        finally:
            await store.close()

    env = DoctorEnv(settings, frontend, data_dir, os.environ, projects, error)
    results = asyncio.run(run_doctor(env))
    for result in results:
        print(format_result(result))
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
