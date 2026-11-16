from pathlib import Path

import pytest

from capme.audit.export import ExportError, export_session
from capme.audit.verify import verify_bundle

SID = "sid-1"


def _session(secret: str) -> dict[str, object]:
    text = "hello"
    return {
        "agent_session_id": SID,
        "turn_records": [{"turn_index": 0, "events": [{"kind": "X", "text": secret}]}],
        "csps": [{"message_id": "m", "claims": [{"cited_span_ids": ["s"]}],
                  "spans": [{"span_id": "s", "source_id": "src", "start": 0, "end": 5, "text": text}]}],
        "sources": [{"source_id": "src", "bytes": b"hello world " + secret.encode()}],
    }


def test_roundtrip_verifies_and_redacts(tmp_path: Path) -> None:
    bundle = export_session(_session("SECRETVALUE1"), tmp_path, ["SECRETVALUE1"])
    assert verify_bundle(bundle) == []
    assert all(b"SECRETVALUE1" not in p.read_bytes() for p in bundle.rglob("*") if p.is_file())


def test_verify_detects_tamper(tmp_path: Path) -> None:
    bundle = export_session(_session("SECRETVALUE1"), tmp_path, ["SECRETVALUE1"])
    (bundle / "sources" / "src").write_bytes(b"changed")
    assert verify_bundle(bundle)


def test_missing_bundle_fails(tmp_path: Path) -> None:
    assert verify_bundle(tmp_path / "nope")


def test_unsafe_name_aborts(tmp_path: Path) -> None:
    s = _session("SECRETVALUE1")
    s["ledger"] = []
    s["checks"] = [{"check_id": "..", "x": 1}]
    with pytest.raises(ExportError):
        export_session(s, tmp_path, [])
