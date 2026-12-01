"""Domain profiles: where they live, how they load, and which one is the default."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .model import Profile, ProfileError, parse_profile

__all__ = [
    "DEFAULT_PROFILE_ID",
    "MAX_PROFILE_BYTES",
    "PROFILES_DIR_ENV",
    "Profile",
    "ProfileError",
    "ProfileInfo",
    "ProfileRegistry",
    "UnknownProfile",
    "load_profile_file",
    "parse_profile",
    "registry",
]

DEFAULT_PROFILE_ID = "electronics"
PROFILES_DIR_ENV = "NOTEBOOK_PROFILES_DIR"
BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
DEFAULT_USER_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "profiles"
MAX_PROFILE_BYTES = 100_000


class UnknownProfile(KeyError):
    """No profile has this id."""


@dataclass(frozen=True)
class ProfileInfo:
    id: str
    name: str
    version: int
    description: str
    built_in: bool
    content_hash: str


def load_profile_file(path: Path) -> Profile:
    """Read and validate one profile file. Raises ProfileError with every problem found."""
    if path.stat().st_size > MAX_PROFILE_BYTES:
        raise ProfileError(f"{path}: file is larger than {MAX_PROFILE_BYTES} bytes")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProfileError(f"{path}: not valid JSON ({exc})") from exc
    return parse_profile(data, source=str(path))


@lru_cache(maxsize=1)
def _builtins() -> dict[str, Profile]:
    found: dict[str, Profile] = {}
    for path in sorted(BUILTIN_DIR.glob("*.json")):
        profile = load_profile_file(path)
        if profile.id != path.stem:
            raise ProfileError(f"{path}: id {profile.id!r} must match the file name")
        found[profile.id] = profile
    return found


class ProfileRegistry:
    """Built-in profiles (read-only) plus the user's profiles from a directory."""

    def __init__(self, user_dir: Path | None = None) -> None:
        self.user_dir = user_dir

    def _user_dir(self) -> Path:
        if self.user_dir is not None:
            return self.user_dir
        return Path(os.environ.get(PROFILES_DIR_ENV, str(DEFAULT_USER_DIR)))

    def _users(self) -> tuple[dict[str, Profile], dict[str, str]]:
        """User profiles by id, and a problem message for each file that did not load."""
        found: dict[str, Profile] = {}
        problems: dict[str, str] = {}
        directory = self._user_dir()
        if not directory.is_dir():
            return found, problems
        for path in sorted(directory.glob("*.json")):
            try:
                profile = load_profile_file(path)
                if profile.id != path.stem:
                    raise ProfileError(f"{path}: id {profile.id!r} must match the file name")
                if profile.id in _builtins():
                    raise ProfileError(f"{path}: id {profile.id!r} is a built-in profile and cannot be replaced")
            except ProfileError as exc:
                problems[path.stem] = str(exc)
                continue
            found[profile.id] = profile
        return found, problems

    def get(self, profile_id: str) -> Profile:
        builtin = _builtins().get(profile_id)
        if builtin is not None:
            return builtin
        users, _ = self._users()
        if profile_id in users:
            return users[profile_id]
        raise UnknownProfile(profile_id)

    def is_built_in(self, profile_id: str) -> bool:
        return profile_id in _builtins()

    def list(self) -> list[ProfileInfo]:
        users, _ = self._users()
        rows = [(p, True) for p in _builtins().values()] + [(p, False) for p in users.values()]
        return [
            ProfileInfo(p.id, p.name, p.version, p.description, built_in, p.content_hash())
            for p, built_in in rows
        ]

    def save(self, profile: Profile) -> ProfileInfo:
        """Write a user profile to disk. Built-in ids cannot be replaced.

        A profile that already exists keeps its history: when the content changes, the version
        goes up (past both the stored and the supplied one) so each stored run can name the exact
        version it used. The write is atomic: a crash never leaves half a file.
        """
        if profile.id in _builtins():
            raise ProfileError(f"{profile.id!r} is a built-in profile and cannot be replaced")
        directory = self._user_dir()
        directory.mkdir(parents=True, exist_ok=True)
        existing = self._users()[0].get(profile.id)
        if existing is not None:
            unchanged = {**existing.model_dump(by_alias=True), "version": 0} == {
                **profile.model_dump(by_alias=True), "version": 0}
            if unchanged:
                return ProfileInfo(existing.id, existing.name, existing.version, existing.description,
                                   False, existing.content_hash())
            profile = profile.model_copy(update={"version": max(profile.version, existing.version + 1)})
        text = json.dumps(profile.model_dump(mode="json", by_alias=True), indent=2, ensure_ascii=False) + "\n"
        fd, temp_name = tempfile.mkstemp(dir=directory, prefix=f".{profile.id}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temp_name, directory / f"{profile.id}.json")
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
        return ProfileInfo(profile.id, profile.name, profile.version, profile.description, False,
                           profile.content_hash())

    def path_for(self, profile_id: str) -> Path:
        return self._user_dir() / f"{profile_id}.json"

    def problems(self) -> dict[str, str]:
        """User profile files that failed to load, with the reason."""
        return self._users()[1]


registry = ProfileRegistry()
