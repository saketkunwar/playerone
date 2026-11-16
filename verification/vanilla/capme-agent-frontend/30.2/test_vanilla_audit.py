"""Vanilla tests for audit export and verify (A16; Req 17.5, 17.6, 20.6)."""

from __future__ import annotations

import json
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from capme.audit import __main__ as audit_cli
from capme.audit.export import ExportError, export_session
from capme.audit.verify import resolve_target, verify, verify_bundle

SOURCE = b"The quick brown fox jumps over the lazy dog."
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def make_session(**over):  # type: ignore[no-untyped-def]
    session = {
        "agent_session_id": "sess1",
        "turn_records": [
            {"turn_index": 0, "events": [{"kind": "msg", "text": "hello"}], "status": "ok"},
            {"turn_index": 1, "events": [{"kind": "msg", "text": "again"}], "status": "ok"},
            {"turn_index": 2, "events": [], "status": "ok"},
        ],
        "sources": [{"source_id": "src1", "bytes": SOURCE}],
        "csps": [
            {
                "message_id": "m1",
                "spans": [{"span_id": "sp1", "source_id": "src1", "start": 4, "end": 9, "text": "quick"}],
                "claims": [{"cited_span_ids": ["sp1"]}],
            }
        ],
        "workdiffs": [{"diff_id": "d1", "path": "a.py"}],
        "checks": [{"check_id": "c1", "ok": True}],
        "ledger": [{"id": 1}],
    }
    session.update(over)
    return session


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    return export_session(make_session(), tmp_path, now=NOW)


def test_layout(bundle: Path) -> None:
    names = {str(p.relative_to(bundle)) for p in bundle.rglob("*") if p.is_file()}
    assert names == {
        "manifest.json", "records/0.jsonl", "records/1.jsonl", "records/2.jsonl",
        "csps/m1.json", "sources/src1", "workdiffs/d1.json", "checks/c1.json", "ledger.json",
    }
    assert bundle.name == "sess1-20260102T030405Z"
    assert bundle.with_name(bundle.name + ".zip").is_file()


def test_manifest_lists_hashes_and_chain(bundle: Path) -> None:
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert manifest["agent_session_id"] == "sess1"
    assert set(manifest["files"]) == {
        str(p.relative_to(bundle)) for p in bundle.rglob("*") if p.is_file() and p.name != "manifest.json"
    }
    assert len(manifest["record_chain"]) == 3


def test_records_link_by_prev_hash(bundle: Path) -> None:
    h0 = json.loads((bundle / "records/0.jsonl").read_text().splitlines()[0])
    h1 = json.loads((bundle / "records/1.jsonl").read_text().splitlines()[0])
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert h0["prev_record_sha256"] == "0" * 64
    assert h1["prev_record_sha256"] == manifest["record_chain"][0]


def test_valid_bundle_verifies(bundle: Path) -> None:
    assert verify_bundle(bundle) == []
    assert verify(bundle) == 0


def test_zip_verifies(bundle: Path) -> None:
    assert verify_bundle(bundle.with_name(bundle.name + ".zip")) == []


def test_empty_session_verifies(tmp_path: Path) -> None:
    b = export_session(
        make_session(turn_records=[], csps=[], sources=[], workdiffs=[], checks=[], ledger=[]), tmp_path, now=NOW
    )
    assert verify_bundle(b) == []


def test_secret_is_redacted_and_bundle_still_verifies(tmp_path: Path) -> None:
    secret = "s3cr3t-token-VALUE-123"
    src = b"key=" + secret.encode() + b" then the cited words"
    start = src.index(b"cited")
    session = make_session(
        sources=[{"source_id": "src1", "bytes": src}],
        csps=[{
            "message_id": "m1",
            "spans": [{"span_id": "sp1", "source_id": "src1", "start": start, "end": start + 5, "text": "cited"}],
            "claims": [{"cited_span_ids": ["sp1"]}],
        }],
        turn_records=[{"turn_index": 0, "events": [{"text": f"used {secret}"}]}],
        ledger=[{"note": secret}],
    )
    b = export_session(session, tmp_path, [secret], now=NOW)
    for p in b.rglob("*"):
        if p.is_file():
            assert secret.encode() not in p.read_bytes(), p
    assert verify_bundle(b) == []


def test_export_aborts_when_secret_survives_redaction(tmp_path: Path) -> None:
    secret = "abcdefgh"
    # binary source is not redacted, so the final scan must catch it
    session = make_session(sources=[{"source_id": "src1", "bytes": b"\xff\xfe" + secret.encode()}], csps=[])
    with pytest.raises(ExportError):
        export_session(session, tmp_path, [secret], now=NOW)
    assert not list(tmp_path.glob("sess1-*"))


def test_unsafe_names_are_sanitised(tmp_path: Path) -> None:
    session = make_session(sources=[{"source_id": "../evil", "bytes": b"x"}], csps=[])
    b = export_session(session, tmp_path, now=NOW)
    assert not (tmp_path / "evil").exists()
    assert all(tmp_path in p.parents for p in b.rglob("*"))


def test_dot_only_name_rejected(tmp_path: Path) -> None:
    with pytest.raises(ExportError):
        export_session(make_session(sources=[{"source_id": "..", "bytes": b"x"}], csps=[]), tmp_path, now=NOW)


# --- verify detects tampering -------------------------------------------------------------


def test_changed_record_detected(bundle: Path) -> None:
    p = bundle / "records/1.jsonl"
    p.write_bytes(p.read_bytes().replace(b"again", b"AGAIN"))
    assert verify_bundle(bundle)


def test_changed_snapshot_detected(bundle: Path) -> None:
    (bundle / "sources/src1").write_bytes(SOURCE.replace(b"quick", b"slow!"))
    assert verify_bundle(bundle)


def test_changed_csp_text_detected(bundle: Path) -> None:
    p = bundle / "csps/m1.json"
    p.write_text(p.read_text().replace('"quick"', '"quack"'))
    assert verify_bundle(bundle)


def test_changed_manifest_detected(bundle: Path) -> None:
    p = bundle / "manifest.json"
    m = json.loads(p.read_text())
    m["files"]["ledger.json"] = "0" * 64
    p.write_text(json.dumps(m))
    assert verify_bundle(bundle)


def test_changed_chain_detected(bundle: Path) -> None:
    p = bundle / "manifest.json"
    m = json.loads(p.read_text())
    m["record_chain"][0] = "f" * 64
    p.write_text(json.dumps(m))
    assert any("chain" in f for f in verify_bundle(bundle))


def test_removed_file_detected(bundle: Path) -> None:
    (bundle / "ledger.json").unlink()
    assert any("ledger.json" in f for f in verify_bundle(bundle))


def test_extra_file_detected(bundle: Path) -> None:
    (bundle / "extra.txt").write_text("x")
    assert any("extra.txt" in f for f in verify_bundle(bundle))


def test_removed_record_detected(bundle: Path) -> None:
    (bundle / "records/1.jsonl").unlink()
    assert verify_bundle(bundle)


def test_missing_manifest(bundle: Path) -> None:
    (bundle / "manifest.json").unlink()
    assert verify_bundle(bundle) == ["manifest.json is missing"]


def test_invalid_manifest(bundle: Path) -> None:
    (bundle / "manifest.json").write_text("not json")
    assert verify_bundle(bundle)


def test_missing_path_fails(tmp_path: Path) -> None:
    assert verify_bundle(tmp_path / "nope")
    assert verify(tmp_path / "nope") == 1


def test_claim_citing_unknown_span(tmp_path: Path) -> None:
    session = make_session()
    session["csps"][0]["claims"] = [{"cited_span_ids": ["ghost"]}]
    b = export_session(session, tmp_path, now=NOW)
    assert any("ghost" in f for f in verify_bundle(b))


def test_span_cites_source_not_in_bundle(tmp_path: Path) -> None:
    session = make_session(sources=[])
    b = export_session(session, tmp_path, now=NOW)
    assert any("not in the bundle" in f for f in verify_bundle(b))


def test_tampered_zip_detected(bundle: Path, tmp_path: Path) -> None:
    z = bundle.with_name(bundle.name + ".zip")
    out = tmp_path / "t.zip"
    with zipfile.ZipFile(z) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename.endswith("sources/src1"):
                data = data.replace(b"quick", b"quack")
            dst.writestr(info, data)
    assert verify_bundle(out)


def test_not_a_zip(tmp_path: Path) -> None:
    f = tmp_path / "x.zip"
    f.write_bytes(b"garbage")
    assert verify_bundle(f)


# --- target resolution and CLI -----------------------------------------------------------


def test_resolve_session_id_to_newest_export(tmp_path: Path) -> None:
    old = export_session(make_session(), tmp_path, now=datetime(2026, 1, 1, tzinfo=UTC))
    new = export_session(make_session(), tmp_path, now=datetime(2026, 1, 3, tzinfo=UTC))
    assert resolve_target("sess1", tmp_path) == new
    assert old != new


def test_resolve_unknown_returns_path(tmp_path: Path) -> None:
    assert resolve_target("zzz", tmp_path) == Path("zzz")


def test_cli_ok(bundle: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert audit_cli.main(["verify", str(bundle)]) == 0
    assert "OK" in capsys.readouterr().out


def test_cli_failure_nonzero(bundle: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (bundle / "sources/src1").write_bytes(b"changed")
    assert audit_cli.main(["verify", str(bundle)]) == 1
    assert "FAIL" in capsys.readouterr().err


def test_cli_by_session_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    export_session(make_session(), tmp_path / "data/exports", now=NOW)
    monkeypatch.chdir(tmp_path)
    assert audit_cli.main(["verify", "sess1"]) == 0


def test_cli_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert audit_cli.main([]) == 2
    assert audit_cli.main(["bogus", "x"]) == 2
    assert audit_cli.main(["verify"]) == 2


def test_verify_makes_no_network_call(bundle: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def boom(*a, **k):  # type: ignore[no-untyped-def]
        raise AssertionError("network used")

    monkeypatch.setattr(socket.socket, "connect", boom)
    assert verify_bundle(bundle) == []


def test_copy_of_bundle_still_verifies(bundle: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(bundle, copy)
    assert verify_bundle(copy) == []
