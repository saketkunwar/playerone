"""Offline Audit_Bundle verification (Req 17.6, Property A30).

Checks the record hash chain, the manifest hashes and that every cited span's bytes match
its bundled snapshot. Makes no network request and no model call.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

ZERO_HASH = "0" * 64
_SID = re.compile(r"^[A-Za-z0-9._-]+$")


class _Bundle:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._zip: zipfile.ZipFile | None = None
        self._prefix = ""
        if path.is_file():
            self._zip = zipfile.ZipFile(path)
            names = [n for n in self._zip.namelist() if not n.endswith("/")]
            manifests = [n for n in names if n == "manifest.json" or n.endswith("/manifest.json")]
            if len(manifests) == 1:
                self._prefix = manifests[0][: -len("manifest.json")]
            self._names = [n[len(self._prefix):] for n in names if n.startswith(self._prefix)]
        elif path.is_dir():
            self._names = sorted(str(p.relative_to(path)) for p in path.rglob("*") if p.is_file())
        else:
            raise FileNotFoundError(str(path))

    @property
    def names(self) -> list[str]:
        return self._names

    def read(self, name: str) -> bytes:
        if self._zip is not None:
            return self._zip.read(self._prefix + name)
        return (self.path / name).read_bytes()

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()


def _safe(name: str) -> bool:
    parts = Path(name).parts
    return bool(parts) and not Path(name).is_absolute() and ".." not in parts


def verify_bundle(path: Path | str) -> list[str]:
    """Return the list of failures; empty means the bundle verifies."""
    try:
        bundle = _Bundle(Path(path))
    except (OSError, zipfile.BadZipFile) as exc:
        return [f"cannot open bundle: {exc}"]
    try:
        return _check(bundle)
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        return [f"unreadable bundle: {exc!r}"]
    finally:
        bundle.close()


def _check(bundle: _Bundle) -> list[str]:
    failures: list[str] = []
    if "manifest.json" not in bundle.names:
        return ["manifest.json is missing"]
    try:
        manifest = json.loads(bundle.read("manifest.json"))
        listed: dict[str, str] = dict(manifest["files"])
        chain: list[str] = list(manifest.get("record_chain", []))
    except (ValueError, KeyError, TypeError) as exc:
        return [f"manifest.json is invalid: {exc!r}"]

    present = {n for n in bundle.names if n != "manifest.json"}
    for name in sorted(present - set(listed)):
        failures.append(f"{name}: not listed in the manifest")
    for name, expected in sorted(listed.items()):
        if not _safe(name) or name not in present:
            failures.append(f"{name}: listed but missing")
        elif hashlib.sha256(bundle.read(name)).hexdigest() != expected:
            failures.append(f"{name}: hash differs from the manifest")

    failures.extend(_check_chain(bundle, present, chain))
    failures.extend(_check_spans(bundle, present))
    return failures


def _check_chain(bundle: _Bundle, present: set[str], chain: list[str]) -> list[str]:
    failures: list[str] = []
    records = sorted(
        (n for n in present if n.startswith("records/")),
        key=lambda n: (len(n), n),
    )

    def order(name: str) -> tuple[int, str]:
        stem = Path(name).stem
        return (int(stem), name) if stem.isdigit() else (10**9, name)

    records.sort(key=order)
    previous = ZERO_HASH
    computed: list[str] = []
    for name in records:
        data = bundle.read(name)
        try:
            header = json.loads(data.split(b"\n", 1)[0])
        except ValueError:
            failures.append(f"{name}: header line is not JSON")
            continue
        if header.get("prev_record_sha256") != previous:
            failures.append(f"{name}: prev_record_sha256 does not link to the previous record")
        previous = hashlib.sha256(data).hexdigest()
        computed.append(previous)
    if computed != chain:
        failures.append("records: hash chain differs from the manifest")
    return failures


def _check_spans(bundle: _Bundle, present: set[str]) -> list[str]:
    failures: list[str] = []
    for name in sorted(n for n in present if n.startswith("csps/")):
        try:
            csp: dict[str, Any] = json.loads(bundle.read(name))
        except ValueError:
            failures.append(f"{name}: not JSON")
            continue
        spans = {s.get("span_id"): s for s in csp.get("spans", []) if isinstance(s, dict)}
        cited = {
            span_id
            for claim in csp.get("claims", [])
            if isinstance(claim, dict)
            for span_id in claim.get("cited_span_ids", [])
        }
        for span_id in sorted(cited - set(spans), key=str):
            failures.append(f"{name}: claim cites unknown span {span_id}")
        for span_id, span in sorted(spans.items(), key=lambda kv: str(kv[0])):
            source = f"sources/{span.get('source_id')}"
            if source not in present or not _safe(source):
                failures.append(f"{name}: span {span_id} cites a source not in the bundle")
                continue
            start, end = span.get("start"), span.get("end")
            if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start <= end:
                failures.append(f"{name}: span {span_id} has a bad range")
                continue
            got = bundle.read(source)[start:end].decode("utf-8", errors="replace")
            if got != span.get("text"):
                failures.append(f"{name}: span {span_id} bytes differ from snapshot {span.get('source_id')}")
    return failures


def resolve_target(target: str, exports_dir: Path = Path("data/exports")) -> Path:
    """A bundle path, or an agent_session_id resolved to its newest export."""
    path = Path(target)
    if path.exists():
        return path
    if _SID.match(target) and exports_dir.is_dir():
        found = sorted(p for p in exports_dir.iterdir() if p.name.startswith(f"{target}-") and p.is_dir())
        if found:
            return found[-1]
    return path


def verify(target: Path | str) -> int:
    """Exit code: 0 when the bundle verifies, 1 otherwise."""
    return 1 if verify_bundle(resolve_target(str(target))) else 0
