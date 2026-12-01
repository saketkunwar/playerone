"""Projects (capme-agent-frontend component A4; Req 1, Req 20.3, 20.4).

A Project is stored in Memory_Tier L3 (table ``projects``). ``root`` and ``name`` are columns
(they carry the uniqueness indexes), everything else is in ``config_json``.

* ``effective_scopes`` adds the default Critical_Scopes to the configured ones (Req 1.5).
* ``turn_snapshot`` returns a deep, immutable copy for one Agent_Turn, so an edit never changes
  a running turn (Req 1.8).
* The REST routes for create, edit, archive and unarchive accept only a request that names a
  connected Desktop_Client in ``X-Capme-Client-Id`` (Req 1.6, 20.3). Nothing else can set
  that header to a connected desktop's id without already holding the bearer token and a
  desktop's client id; an agent-originated path has no connection and is refused.
* ``project.list`` goes to every connected client when a Project changes and to each client on
  connect. The Android_App only receives non-archived Projects (Req 1.6, 1.7).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException

from capme.agent.kiro_models import DEFAULT_KIRO_EFFORT, DEFAULT_KIRO_MODEL
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from capme.bridge.server import CapmeBridge, ClientConnection
from capme.agent.tool_table import validate_trusted_tools
from capme.memory.l3 import L3Store

PROJECT_LIST_EVENT = "project.list"
CLIENT_ID_HEADER = "X-Capme-Client-Id"

#: Always applied, never removable (Req 1.5). The path-dependent ones are added by
#: ``effective_scopes``.
FIXED_CRITICAL_SCOPES: tuple[str, ...] = (
    "outside:/**",
    ".git/**",
    "**/.env*",
    "**/*secret*",
    "**/*.pem",
    "**/*.key",
)


Autonomy = Literal["ASK", "ROUTINE", "YOLO"]
UnlistedAction = Literal["HOLD", "ALLOW"]
#: What an Ungated_Action does to the session (Req 10.4, 10.5). None follows ``[agent] on_ungated``.
OnUngated = Literal["suspend", "alert"]
DEFAULT_MAX_TURN_MIN = 120
DEFAULT_MAX_HOLD_MIN_AUTONOMOUS = 720
MAX_HOLD_MIN_ASK = 240  # Req 9.8; ROUTINE and YOLO allow up to 1440 (Req 25.14)


def _check_hold(autonomy: str, max_hold_min: int | None) -> None:
    if max_hold_min is not None and autonomy == "ASK" and max_hold_min > MAX_HOLD_MIN_ASK:
        raise ValueError(f"max_hold_min above {MAX_HOLD_MIN_ASK} needs autonomy ROUTINE or YOLO")


class Backend(StrEnum):
    KIRO_ACP = "KIRO_ACP"
    DIRECT = "DIRECT"


class ProjectError(Exception):
    """A Project was rejected; ``reason`` is shown to the operator."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ProjectNotFound(ProjectError):
    pass


class SourceFolder(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    label: str


class Project(BaseModel):
    """A stored Project (Req 1.1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    project_id: UUID
    name: str
    root: str
    source_folders: tuple[SourceFolder, ...] = ()
    default_backend: Backend = Backend.KIRO_ACP
    kiro_mode: str = "vibe"
    kiro_agent: str | None = None
    kiro_model: str | None = None
    kiro_effort: str | None = None
    trusted_tools: tuple[str, ...] = ()
    critical_scopes: tuple[str, ...] = ()
    check_commands: tuple[str, ...] = ()
    #: Work_Diff paths matched by these fnmatch patterns are not reported as ungated. The
    #: matcher is ``_matches_any`` in ``agent/ungated.py`` (``fnmatchcase`` on the path).
    diff_ignore: tuple[str, ...] = ()
    budgets: Mapping[str, float] = Field(default_factory=dict)
    archived: bool = False
    created_at: int
    updated_at: int
    # Autonomy (Req 25). Changes come from a Desktop_Client connection only (Req 25.1).
    autonomy: Autonomy = "ASK"
    routine_commands: tuple[str, ...] = ()
    hard_stop_commands: tuple[str, ...] = ()
    unlisted_action: UnlistedAction = "HOLD"
    on_ungated: OnUngated | None = None
    max_turn_min: int | None = Field(default=None, ge=5, le=1440)  # default 120 at ROUTINE/YOLO
    max_hold_min: int | None = Field(default=None, ge=1, le=1440)  # default 720 at ROUTINE/YOLO

    @model_validator(mode="after")
    def _check_autonomy_fields(self) -> Project:
        _check_hold(self.autonomy, self.max_hold_min)
        return self

    @property
    def effective_max_turn_min(self) -> int:
        return self.max_turn_min if self.max_turn_min is not None else DEFAULT_MAX_TURN_MIN

    @property
    def source_folder_paths(self) -> list[Path]:
        return [Path(f.path) for f in self.source_folders]


Name = Annotated[str, StringConstraints(min_length=1, max_length=80)]
IgnoreEntry = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    root: str
    source_folders: list[SourceFolder] = []
    default_backend: Backend = Backend.KIRO_ACP
    kiro_mode: str = "vibe"
    kiro_agent: str | None = None
    kiro_model: str | None = DEFAULT_KIRO_MODEL
    kiro_effort: str | None = DEFAULT_KIRO_EFFORT
    trusted_tools: list[str] = []
    critical_scopes: list[str] = []
    check_commands: list[str] = []
    diff_ignore: list[IgnoreEntry] = []
    budgets: dict[str, float] = {}
    autonomy: Autonomy = "ASK"
    routine_commands: list[str] = []
    hard_stop_commands: list[str] = []
    unlisted_action: UnlistedAction = "HOLD"
    on_ungated: OnUngated | None = None
    max_turn_min: int | None = Field(default=None, ge=5, le=1440)
    max_hold_min: int | None = Field(default=None, ge=1, le=1440)

    @model_validator(mode="after")
    def _check_autonomy_fields(self) -> ProjectCreate:
        _check_hold(self.autonomy, self.max_hold_min)
        return self


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    root: str | None = None
    source_folders: list[SourceFolder] | None = None
    default_backend: Backend | None = None
    kiro_mode: str | None = None
    kiro_agent: str | None = None
    kiro_model: str | None = None
    kiro_effort: str | None = None
    trusted_tools: list[str] | None = None
    critical_scopes: list[str] | None = None
    check_commands: list[str] | None = None
    diff_ignore: list[IgnoreEntry] | None = None
    budgets: dict[str, float] | None = None
    autonomy: Autonomy | None = None
    routine_commands: list[str] | None = None
    hard_stop_commands: list[str] | None = None
    unlisted_action: UnlistedAction | None = None
    on_ungated: OnUngated | None = None
    max_turn_min: int | None = Field(default=None, ge=5, le=1440)
    max_hold_min: int | None = Field(default=None, ge=1, le=1440)


class ProjectList(BaseModel):
    """Payload of the ``project.list`` event."""

    model_config = ConfigDict(extra="forbid")

    projects: list[dict[str, Any]]


class HostPaths(Protocol):
    """Host locations that are Critical_Scopes of every Project (Req 1.5, 20.4)."""

    @property
    def home(self) -> Path: ...
    @property
    def data_dir(self) -> Path: ...
    @property
    def config_file(self) -> Path: ...
    @property
    def secrets_file(self) -> Path: ...


@dataclass(frozen=True)
class Host:
    home: Path
    data_dir: Path
    config_file: Path
    secrets_file: Path


class _ProjectLike(Protocol):
    @property
    def root(self) -> Path | str: ...
    @property
    def source_folder_paths(self) -> Iterable[Path]: ...
    @property
    def critical_scopes(self) -> Iterable[str]: ...


def _scope_for(path: Path, root: Path) -> str:
    """A scope glob for ``path``: relative to the root, or ``outside:`` plus the absolute path."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        return f"outside:{path}/**"
    return f"{relative}/**"


def effective_scopes(project: _ProjectLike, env: HostPaths) -> tuple[str, ...]:
    """Default Critical_Scopes plus the Project's own (Req 1.5).

    Configured entries starting with ``!`` are negations and are ignored: the defaults cannot
    be removed.
    """
    root = Path(project.root)
    derived = [
        _scope_for(p, root)
        for p in (
            env.home / ".ssh",
            env.home / ".config",
            env.home / ".kiro",
            env.data_dir,
            env.config_file,
            env.secrets_file,
            *project.source_folder_paths,
        )
    ]
    configured = [s for s in project.critical_scopes if not s.startswith("!")]
    seen: dict[str, None] = {}
    for scope in (*FIXED_CRITICAL_SCOPES, *derived, *configured):
        seen.setdefault(scope)
    return tuple(seen)


@dataclass(frozen=True)
class TurnSnapshot:
    """What an Agent_Turn uses; later edits do not change it (Req 1.8)."""

    project_id: UUID
    critical_scopes: tuple[str, ...]
    check_commands: tuple[str, ...]
    budgets: Mapping[str, float]


def turn_snapshot(project: Project, env: HostPaths) -> TurnSnapshot:
    return TurnSnapshot(
        project_id=project.project_id,
        critical_scopes=effective_scopes(project, env),
        check_commands=tuple(project.check_commands),
        budgets=MappingProxyType(dict(project.budgets)),
    )


def _check_dir(path: str, what: str) -> None:
    p = Path(path)
    if not p.is_absolute():
        raise ProjectError(f"{what} is not an absolute path: {path}")
    if not p.exists():
        raise ProjectError(f"{what} does not exist: {path}")
    if not p.is_dir():
        raise ProjectError(f"{what} is not a directory: {path}")
    if not os.access(p, os.R_OK | os.X_OK):
        raise ProjectError(f"{what} is not readable: {path}")


def validate_paths(root: str, source_folders: Iterable[SourceFolder]) -> None:
    """Req 1.3: every path exists, is a directory and is readable; the reason names the path."""
    _check_dir(root, "root")
    for folder in source_folders:
        _check_dir(folder.path, "source folder")


ArchiveHook = Callable[[UUID], Awaitable[None]]


def _check_trusted_tools(tools: Iterable[str]) -> None:
    """Reject a trusted-tools list holding a tool outside the read-only table (Req 3.4)."""
    try:
        validate_trusted_tools(list(tools))
    except ValueError as exc:
        raise ProjectError(str(exc)) from exc


def _now_ms() -> int:
    return int(time.time() * 1000)


_CONFIG_KEYS = (
    "source_folders",
    "default_backend",
    "kiro_mode",
    "kiro_agent",
    "kiro_model",
    "kiro_effort",
    "trusted_tools",
    "critical_scopes",
    "check_commands",
    "diff_ignore",
    "budgets",
    "autonomy",
    "routine_commands",
    "hard_stop_commands",
    "unlisted_action",
    "on_ungated",
    "max_turn_min",
    "max_hold_min",
)


class ProjectStore:
    """Projects in L3. The database is opened on first use."""

    def __init__(self, l3: L3Store | str | Path) -> None:
        self._l3: L3Store | None = l3 if isinstance(l3, L3Store) else None
        self._path: Path | None = None if isinstance(l3, L3Store) else Path(l3)
        self._open_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()  # check-then-write must not interleave
        #: Awaited after a Project is archived, to close its running Agent_Sessions (Req 1.7).
        self.archive_hooks: list[ArchiveHook] = []

    async def _db(self) -> L3Store:
        async with self._open_lock:
            if self._l3 is None:
                assert self._path is not None
                self._l3 = await L3Store.open(self._path)
            return self._l3

    async def close(self) -> None:
        if self._l3 is not None and self._path is not None:
            await self._l3.close()
            self._l3 = None

    @staticmethod
    def _from_row(row: tuple[Any, ...]) -> Project:
        project_id, name, root, config_json, archived, created_at, updated_at = row
        cfg = json.loads(config_json)
        return Project(
            project_id=UUID(project_id),
            name=name,
            root=root,
            archived=bool(archived),
            created_at=created_at,
            updated_at=updated_at,
            **cfg,
        )

    _COLS = "project_id, name, root, config_json, archived, created_at, updated_at"

    async def get(self, project_id: UUID) -> Project:
        db = await self._db()
        row = await db.fetchone(
            f"SELECT {self._COLS} FROM projects WHERE project_id = ?", (str(project_id),)
        )
        if row is None:
            raise ProjectNotFound(f"no such project: {project_id}")
        return self._from_row(row)

    async def list(self, *, include_archived: bool = True) -> list[Project]:
        db = await self._db()
        where = "" if include_archived else "WHERE archived = 0"
        rows = await db.fetchall(f"SELECT {self._COLS} FROM projects {where} ORDER BY created_at, project_id")
        return [self._from_row(r) for r in rows]

    async def _check_unique(self, name: str, root: str, exclude: UUID | None) -> None:
        for other in await self.list(include_archived=False):
            if other.project_id == exclude:
                continue
            if other.name == name:
                raise ProjectError(f"name is already used by another project: {name}")
            if other.root == root:
                raise ProjectError(f"root is already used by another project: {root}")

    async def _insert_or_update(self, project: Project, *, insert: bool) -> None:
        db = await self._db()
        cfg = json.dumps(
            project.model_dump(mode="json", include=set(_CONFIG_KEYS)), separators=(",", ":")
        )
        if insert:
            await db.execute(
                f"INSERT INTO projects ({self._COLS}) VALUES (?,?,?,?,?,?,?)",
                (str(project.project_id), project.name, project.root, cfg, int(project.archived),
                 project.created_at, project.updated_at),
            )
        else:
            await db.execute(
                "UPDATE projects SET name=?, root=?, config_json=?, archived=?, updated_at=? "
                "WHERE project_id=?",
                (project.name, project.root, cfg, int(project.archived), project.updated_at,
                 str(project.project_id)),
            )

    async def create(self, spec: ProjectCreate) -> Project:
        validate_paths(spec.root, spec.source_folders)
        _check_trusted_tools(spec.trusted_tools)
        async with self._write_lock:
            await self._check_unique(spec.name, spec.root, None)
            now = _now_ms()
            project = Project(
                project_id=uuid4(),
                created_at=now,
                updated_at=now,
                **spec.model_dump(),
            )
            await self._insert_or_update(project, insert=True)
        return project

    async def edit(self, project_id: UUID, patch: ProjectPatch) -> Project:
        changes = patch.model_dump(exclude_unset=True)
        async with self._write_lock:
            current = await self.get(project_id)
            merged = {**current.model_dump(), **changes}
            merged["updated_at"] = max(_now_ms(), current.updated_at)
            updated = Project(**merged)
            if "trusted_tools" in changes:
                _check_trusted_tools(updated.trusted_tools)
            if "root" in changes or "source_folders" in changes:
                validate_paths(updated.root, updated.source_folders)
            if not updated.archived:
                await self._check_unique(updated.name, updated.root, project_id)
            await self._insert_or_update(updated, insert=False)
        return updated

    async def _set_archived(self, project_id: UUID, archived: bool) -> Project:
        async with self._write_lock:
            current = await self.get(project_id)
            if current.archived == archived:
                return current
            if not archived:
                await self._check_unique(current.name, current.root, project_id)
            updated = current.model_copy(
                update={"archived": archived, "updated_at": max(_now_ms(), current.updated_at)}
            )
            await self._insert_or_update(updated, insert=False)
        return updated

    async def archive(self, project_id: UUID) -> Project:
        """Archive; running Agent_Sessions are closed through ``archive_hooks``. Records stay."""
        project = await self._set_archived(project_id, True)
        for hook in self.archive_hooks:
            await hook(project_id)
        return project

    async def unarchive(self, project_id: UUID) -> Project:
        return await self._set_archived(project_id, False)


def project_list_for(client_type: str, projects: Iterable[Project]) -> ProjectList:
    """Desktop sees all Projects; Android only non-archived ones (Req 1.6, 1.7)."""
    visible = [p for p in projects if client_type == "desktop" or not p.archived]
    return ProjectList(projects=[p.model_dump(mode="json") for p in visible])


class ProjectService:
    """Store plus the ``project.list`` event."""

    def __init__(self, store: ProjectStore, bridge: CapmeBridge) -> None:
        self.store = store
        self.bridge = bridge
        bridge.connect_hooks.append(self.send_list)

    async def send_list(self, conn: ClientConnection) -> None:
        projects = await self.store.list()
        await self.bridge.send(conn, PROJECT_LIST_EVENT, project_list_for(conn.client_type, projects))

    async def broadcast_list(self) -> None:
        for conn in self.bridge.connections():
            await self.send_list(conn)


def build_projects_router(service: ProjectService) -> APIRouter:
    """Create, edit, archive, unarchive: Desktop_Client connections only (Req 1.6, 20.3)."""
    router = APIRouter(prefix="/api/projects")
    bridge = service.bridge

    def require_desktop(client_id: str | None) -> None:
        conn = None
        if client_id is not None:
            try:
                conn = bridge.connection(UUID(client_id))
            except ValueError:
                conn = None
        if conn is None or conn.client_type != "desktop":
            raise HTTPException(status_code=403, detail="project changes need a Desktop_Client connection")

    async def run(op: Awaitable[Project]) -> dict[str, Any]:
        try:
            project = await op
        except ProjectNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.reason) from exc
        except (ProjectError, ValidationError) as exc:
            reason = exc.reason if isinstance(exc, ProjectError) else "invalid project fields"
            raise HTTPException(status_code=422, detail=reason) from exc
        await service.broadcast_list()
        return project.model_dump(mode="json")

    @router.post("", status_code=201)
    async def create(
        body: ProjectCreate, x_capme_client_id: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        require_desktop(x_capme_client_id)
        return await run(service.store.create(body))

    @router.patch("/{project_id}")
    async def edit(
        project_id: UUID, body: ProjectPatch, x_capme_client_id: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        require_desktop(x_capme_client_id)
        return await run(service.store.edit(project_id, body))

    @router.post("/{project_id}/archive")
    async def archive(
        project_id: UUID, x_capme_client_id: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        require_desktop(x_capme_client_id)
        return await run(service.store.archive(project_id))

    @router.post("/{project_id}/unarchive")
    async def unarchive(
        project_id: UUID, x_capme_client_id: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        require_desktop(x_capme_client_id)
        return await run(service.store.unarchive(project_id))

    @router.get("/{project_id}/inspect")
    async def inspect(project_id: UUID) -> dict[str, Any]:
        from capme.inspect.report import inspect_project

        try:
            project = await service.store.get(project_id)
        except ProjectNotFound as exc:
            raise HTTPException(status_code=404, detail=exc.reason) from exc
        return await asyncio.to_thread(inspect_project, project.root)

    return router
