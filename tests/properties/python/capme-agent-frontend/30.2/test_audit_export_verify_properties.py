"""Locked properties for A16 audit export and offline verification.

The task does not expose a fixture factory for an Agent_Session.  These tests use
only the public export entry point and pass it a small, serialisable session
fixture.  The fixture deliberately has one item in every bundle section so a
mutation can target each integrity boundary.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from hypothesis import given, strategies as st

from capme.audit import export as audit_export
from capme.audit import verify as audit_verify


_ASCII = st.characters(
    whitelist_categories=("Ll", "Lu"),
    whitelist_characters=" _-",
)
_SECRET = st.text(alphabet=st.characters(min_codepoint=65, max_codepoint=90), min_size=8, max_size=24)
_NOTE = st.text(alphabet=_ASCII, min_size=1, max_size=32)


# The exporter is part of the task's public module, but the task specification
# intentionally leaves its Python helper name open because the REST route is
# the normative interface.  Keep the adapter limited to conventional names;
# it must fail loudly when no export implementation exists.
def _export_session(session: dict[str, Any], destination: Path, secrets: list[str]) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    candidates = (
        "export_session",
        "export_audit_bundle",
        "create_audit_bundle",
        "build_bundle",
    )
    function = next(
        (getattr(audit_export, name, None) for name in candidates if callable(getattr(audit_export, name, None))),
        None,
    )
    assert function is not None, "capme.audit.export must expose an Agent_Session export helper"

    aliases: dict[str, Any] = {
        "session": session,
        "session_data": session,
        "agent_session": session,
        "data": session,
        "session_id": session["agent_session_id"],
        "agent_session_id": session["agent_session_id"],
        "destination": destination,
        "output_dir": destination,
        "output_path": destination,
        "target": destination,
        "secrets": secrets,
        "configured_secrets": secrets,
        "secret_values": secrets,
    }
    signature = inspect.signature(function)
    accepts_kwargs = any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in signature.parameters.values())
    if accepts_kwargs:
        arguments = {
            "session": session,
            "destination": destination,
            "configured_secrets": secrets,
        }
    else:
        arguments = {
            name: aliases[name]
            for name, parameter in signature.parameters.items()
            if name in aliases
            and parameter.kind
            in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        }
    result = function(**arguments)

    if isinstance(result, (str, Path)):
        return Path(result)
    if isinstance(result, dict):
        for key in ("bundle_path", "path", "output"):
            if key in result:
                return Path(result[key])
    for key in ("bundle_path", "path", "output"):
        value = getattr(result, key, None)
        if value is not None:
            return Path(value)

    archives = sorted(destination.rglob("*.zip"))
    if len(archives) == 1:
        return archives[0]
    manifests = sorted(path.parent for path in destination.rglob("manifest.json") if path.is_file())
    if len(manifests) == 1:
        return manifests[0]
    raise AssertionError("the export helper did not return or create an Audit_Bundle")


def _fixture(secret: str, note: str) -> dict[str, Any]:
    source_text = f"cited source {note}"
    source_bytes = source_text.encode("utf-8") + f"\nprivate={secret}".encode("utf-8")
    return {
        "agent_session_id": "00000000-0000-4000-8000-000000000030",
        "session_id": "00000000-0000-4000-8000-000000000030",
        "turn_records": [
            {
                "turn_index": 0,
                "agent_session_id": "00000000-0000-4000-8000-000000000030",
                "events": [{"kind": "MESSAGE_CHUNK", "text": f"answer {note} {secret}"}],
                "csp_message_id": "message-30",
            }
        ],
        "csps": [
            {
                "message_id": "message-30",
                "claims": [
                    {
                        "claim_id": "claim-30",
                        "text": source_text,
                        "cited_span_ids": ["span-30"],
                    }
                ],
                "spans": [
                    {
                        "span_id": "span-30",
                        "source_id": "source-30",
                        "start": 0,
                        "end": len(source_text.encode("utf-8")),
                        "text": source_text,
                    }
                ],
                "source_ids": ["source-30"],
            }
        ],
        "sources": [
            {
                "source_id": "source-30",
                "bytes": source_bytes,
                "text": source_text,
            }
        ],
        "workdiffs": [{"diff_id": "diff-30", "file": "notes.txt", "content": secret}],
        "checks": [{"check_id": "check-30", "command": "test", "result": "passed"}],
        "ledger": [{"entry_id": "ledger-30", "csp_ref": "message-30"}],
    }


def _member_names(bundle: Path) -> list[str]:
    if bundle.is_dir():
        return [str(path.relative_to(bundle)) for path in bundle.rglob("*") if path.is_file()]
    with zipfile.ZipFile(bundle) as archive:
        return [name for name in archive.namelist() if not name.endswith("/")]


def _read_member(bundle: Path, name: str) -> bytes:
    if bundle.is_dir():
        return (bundle / name).read_bytes()
    with zipfile.ZipFile(bundle) as archive:
        return archive.read(name)


def _write_member(bundle: Path, name: str, content: bytes, destination: Path) -> Path:
    if bundle.is_dir():
        shutil.copytree(bundle, destination)
        (destination / name).write_bytes(content)
        return destination

    with zipfile.ZipFile(bundle) as source:
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as target:
            for info in source.infolist():
                data = content if info.filename == name else source.read(info.filename)
                target.writestr(info, data)
    return destination


def _manifest_entries(raw: bytes) -> list[tuple[str, str]]:
    document = json.loads(raw)
    entries = document.get("files", document)
    if isinstance(entries, dict):
        return [(str(path), str(value)) for path, value in entries.items()]
    return [
        (str(entry.get("path", entry.get("name"))), str(entry.get("sha256")))
        for entry in entries
        if isinstance(entry, dict)
    ]


def _verify_cli(bundle: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "capme.audit", "verify", str(bundle)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def _verify_helper(bundle: Path) -> Any:
    function = next(
        (
            getattr(audit_verify, name, None)
            for name in ("verify_bundle", "verify_audit_bundle", "verify")
            if callable(getattr(audit_verify, name, None))
        ),
        None,
    )
    if function is None:
        return None
    return function(bundle)


def _assert_helper_success(result: Any) -> None:
    if result is None:
        return
    if isinstance(result, bool):
        assert result
    elif isinstance(result, int):
        assert result == 0
    elif hasattr(result, "ok"):
        assert bool(result.ok)
    elif hasattr(result, "exit_code"):
        assert result.exit_code == 0


@given(secret=_SECRET, note=_NOTE)
def test_export_redacts_secrets_and_hashes_every_bundle_file(secret: str, note: str) -> None:
    """Req 17.5 and 20.6: export is complete, hashed, and secret-free."""
    session = _fixture(secret, note)
    with tempfile.TemporaryDirectory() as directory:
        bundle = _export_session(session, Path(directory), [secret])
        names = _member_names(bundle)
        assert "manifest.json" in {Path(name).name for name in names}
        assert any(name.startswith("records/") for name in names)
        assert any(name.startswith("csps/") for name in names)
        assert any(name.startswith("sources/") for name in names)
        assert any(name.startswith("workdiffs/") for name in names)
        assert any(name.startswith("checks/") for name in names)
        assert any(Path(name).name == "ledger.json" for name in names)

        for name in names:
            assert secret.encode("utf-8") not in _read_member(bundle, name)

        manifest_name = next(name for name in names if Path(name).name == "manifest.json")
        for name, expected_hash in _manifest_entries(_read_member(bundle, manifest_name)):
            if name == manifest_name or name == "manifest.json":
                continue
            assert name in names
            assert hashlib.sha256(_read_member(bundle, name)).hexdigest() == expected_hash

        result = _verify_helper(bundle)
        _assert_helper_success(result)
        completed = _verify_cli(bundle)
        assert completed.returncode == 0, completed.stderr or completed.stdout


@given(
    mutation=st.sampled_from(("record", "csp", "source", "manifest")),
    note=_NOTE,
)
def test_verify_rejects_each_single_bundle_member_change(mutation: str, note: str) -> None:
    """Property A30: every one-member change makes offline verification fail."""
    secret = "FIXED-SECRET-30"
    session = _fixture(secret, note)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        bundle = _export_session(session, root / "export", [secret])
        names = _member_names(bundle)
        candidates = {
            "record": next(name for name in names if name.startswith("records/")),
            "csp": next(name for name in names if name.startswith("csps/")),
            "source": next(name for name in names if name.startswith("sources/")),
            "manifest": next(name for name in names if Path(name).name == "manifest.json"),
        }
        member = candidates[mutation]
        original = _read_member(bundle, member)
        if mutation == "manifest":
            document = json.loads(original)
            entries = document.get("files", document)
            if isinstance(entries, dict):
                first = next(iter(entries))
                entries[first] = "0" * 64
            else:
                entries[0]["sha256"] = "0" * 64
            changed = json.dumps(document, sort_keys=True).encode("utf-8")
        elif mutation == "source":
            changed = original + b"\nchanged"
        else:
            changed = original + b"\n "

        mutation_path = root / ("mutated.zip" if bundle.suffix == ".zip" else "mutated")
        mutated = _write_member(bundle, member, changed, mutation_path)
        completed = _verify_cli(mutated)
        assert completed.returncode != 0, completed.stdout


@given(note=_NOTE)
def test_verify_checks_cited_span_after_manifest_is_rewritten(note: str) -> None:
    """A manifest update must not make a source/CSP span mismatch valid."""
    secret = "FIXED-SECRET-30"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        bundle = _export_session(_fixture(secret, note), root / "export", [secret])
        names = _member_names(bundle)
        source_name = next(name for name in names if name.startswith("sources/"))
        manifest_name = next(name for name in names if Path(name).name == "manifest.json")
        changed_source = b"X" + _read_member(bundle, source_name)[1:]

        if bundle.is_dir():
            changed = root / "changed"
            shutil.copytree(bundle, changed)
            (changed / source_name).write_bytes(changed_source)
            manifest = json.loads((changed / manifest_name).read_text())
            entries = manifest.get("files", manifest)
            if isinstance(entries, dict):
                entries[source_name] = hashlib.sha256(changed_source).hexdigest()
            else:
                next(entry for entry in entries if entry.get("path", entry.get("name")) == source_name)["sha256"] = hashlib.sha256(changed_source).hexdigest()
            (changed / manifest_name).write_text(json.dumps(manifest, sort_keys=True))
            changed_bundle = changed
        else:
            with zipfile.ZipFile(bundle) as source:
                members = {info.filename: source.read(info.filename) for info in source.infolist()}
            members[source_name] = changed_source
            manifest = json.loads(members[manifest_name])
            entries = manifest.get("files", manifest)
            if isinstance(entries, dict):
                entries[source_name] = hashlib.sha256(changed_source).hexdigest()
            else:
                next(entry for entry in entries if entry.get("path", entry.get("name")) == source_name)["sha256"] = hashlib.sha256(changed_source).hexdigest()
            members[manifest_name] = json.dumps(manifest, sort_keys=True).encode("utf-8")
            changed_bundle = root / "span-mismatch.zip"
            with zipfile.ZipFile(changed_bundle, "w", compression=zipfile.ZIP_DEFLATED) as target:
                for name, content in members.items():
                    target.writestr(name, content)

        completed = _verify_cli(changed_bundle)
        assert completed.returncode != 0, completed.stdout
