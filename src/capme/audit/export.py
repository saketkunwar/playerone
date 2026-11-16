"""Write an Audit_Bundle for one Agent_Session (Req 17.5, 20.6).

Layout: ``manifest.json``, ``records/<turn>.jsonl``, ``csps/<message_id>.json``,
``sources/<source_id>``, ``workdiffs/<id>.json``, ``checks/<id>.json``, ``ledger.json``.
Every text file passes through redaction, then a final scan aborts the export if any
configured secret value is still present in any file.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capme.security.redact import redact_with

ZERO_HASH = "0" * 64
_SAFE = re.compile(r"[^A-Za-z0-9._-]")


class ExportError(Exception):
    """The export was aborted; no bundle is left behind."""


def _name(value: Any) -> str:
    text = _SAFE.sub("_", str(value))
    if not text or text.strip(".") == "":
        raise ExportError(f"unusable file name {value!r}")
    return text


def _json_bytes(value: Any, secrets: Sequence[str]) -> bytes:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, indent=1, default=_default)
    return redact_with(text, secrets).encode("utf-8")


def _default(value: Any) -> Any:
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    raise TypeError(f"not serialisable: {type(value).__name__}")


def _source_bytes(raw: Any, secrets: Sequence[str]) -> bytes:
    data = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data  # binary: the final scan decides
    return redact_with(text, secrets).encode("utf-8")


def _record_file(record: Mapping[str, Any], prev: str, secrets: Sequence[str]) -> bytes:
    header = {
        "type": "header",
        "agent_session_id": record.get("agent_session_id"),
        "turn_index": record.get("turn_index"),
        "prev_record_sha256": prev,
    }
    lines = [header]
    for event in record.get("events", []):
        lines.append({"type": "event", **event} if isinstance(event, Mapping) else {"type": "event", "value": event})
    extra = {k: v for k, v in record.items() if k not in ("events", "agent_session_id", "turn_index")}
    lines.append({"type": "footer", **extra})
    text = "\n".join(json.dumps(line, sort_keys=True, ensure_ascii=False, default=_default) for line in lines) + "\n"
    return redact_with(text, secrets).encode("utf-8")


def _redacted_len(data: bytes, secrets: Sequence[str]) -> int:
    return len(_source_bytes(data, secrets))


def _shift_spans(csp: Mapping[str, Any], originals: Mapping[str, bytes], secrets: Sequence[str]) -> dict[str, Any]:
    """Re-point each span at the redacted snapshot, since redaction changes byte offsets."""
    out = dict(csp)
    spans = []
    for span in csp.get("spans", []):
        span = dict(span)
        data = originals.get(str(span.get("source_id")))
        start, end = span.get("start"), span.get("end")
        if data is not None and isinstance(start, int) and isinstance(end, int) and 0 <= start <= end:
            new_start = _redacted_len(data[:start], secrets)
            span["start"] = new_start
            span["end"] = new_start + _redacted_len(data[start:end], secrets)
        spans.append(span)
    if "spans" in csp:
        out["spans"] = spans
    return out


def _collect(session: Mapping[str, Any], secrets: Sequence[str]) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    chain: list[str] = []
    prev = ZERO_HASH
    for position, record in enumerate(session.get("turn_records", [])):
        index = record.get("turn_index", position)
        data = _record_file(record, prev, secrets)
        files[f"records/{_name(index)}.jsonl"] = data
        prev = hashlib.sha256(data).hexdigest()
        chain.append(prev)
    originals = {
        str(src["source_id"]): (src["bytes"] if isinstance(src["bytes"], bytes) else str(src["bytes"]).encode("utf-8"))
        for src in session.get("sources", [])
    }
    for csp in session.get("csps", []):
        files[f"csps/{_name(csp['message_id'])}.json"] = _json_bytes(_shift_spans(csp, originals, secrets), secrets)
    for source in session.get("sources", []):
        files[f"sources/{_name(source['source_id'])}"] = _source_bytes(source["bytes"], secrets)
    for diff in session.get("workdiffs", []):
        files[f"workdiffs/{_name(diff['diff_id'])}.json"] = _json_bytes(diff, secrets)
    for check in session.get("checks", []):
        files[f"checks/{_name(check['check_id'])}.json"] = _json_bytes(check, secrets)
    files["ledger.json"] = _json_bytes(session.get("ledger", []), secrets)
    return files, chain


def _final_scan(files: Mapping[str, bytes], secrets: Iterable[str]) -> None:
    for secret in secrets:
        if not secret:
            continue
        needle = secret.encode("utf-8")
        for name, data in files.items():
            if needle in data:
                raise ExportError(f"a configured secret value appears in {name}")


def export_session(
    session: Mapping[str, Any],
    destination: Path,
    configured_secrets: Sequence[str] = (),
    *,
    now: datetime | None = None,
) -> Path:
    """Write the bundle under ``destination`` and return the bundle directory.

    A zip of the bundle is written next to it as ``<directory name>.zip``.
    """
    secrets = [s for s in configured_secrets if s]
    sid = str(session["agent_session_id"])
    files, chain = _collect(session, secrets)
    manifest = {
        "agent_session_id": sid,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())},
        "record_chain": chain,
    }
    files["manifest.json"] = _json_bytes(manifest, secrets)
    _final_scan(files, secrets)

    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    bundle = Path(destination) / f"{_name(sid)}-{stamp}"
    if bundle.exists():
        shutil.rmtree(bundle)
    try:
        for name, data in files.items():
            target = bundle / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        archive = bundle.with_name(bundle.name + ".zip")
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in files.items():
                zf.writestr(f"{bundle.name}/{name}", data)
    except OSError as exc:
        shutil.rmtree(bundle, ignore_errors=True)
        raise ExportError(str(exc)) from exc
    return bundle
