"""``python -m capme.audit verify <bundle or agent_session_id>`` and ``export <agent_session_id>`` (Req 17.5, 17.6)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from capme.audit.verify import resolve_target, verify_bundle

USAGE = "usage: python -m capme.audit (verify <bundle or agent_session_id> | export <agent_session_id> [--data-dir DIR])"


async def _export(sid: str, data_dir: Path) -> Path:
    from capme.audit.session import export_agent_session
    from capme.memory.l3 import L3Store
    from capme.sources.store import LocalFileSourceStore

    db = data_dir / "capme_l3.db"
    if not db.is_file():
        raise FileNotFoundError(f"no L3 database at {db}")
    l3 = await L3Store.open(db)
    try:
        row = await l3.fetchone("SELECT project_id FROM agent_sessions WHERE agent_session_id = ?", (sid,))
        project = str(row[0]) if row else ""
        store = (
            LocalFileSourceStore(project, data_dir / "sources" / project, data_dir / "capme_l4.db", l3=l3)
            if project
            else None
        )
        if store is not None:
            return await export_agent_session(l3, store, sid, data_dir / "exports")
        return await export_agent_session(l3, None, sid, data_dir / "exports")
    finally:
        await l3.close()


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] == "export":
        parser = argparse.ArgumentParser(prog="capme.audit export")
        parser.add_argument("agent_session_id")
        parser.add_argument("--data-dir", default="data")
        ns = parser.parse_args(args[1:])
        try:
            bundle = asyncio.run(_export(ns.agent_session_id, Path(ns.data_dir)))
        except Exception as exc:  # report, exit non-zero
            print(f"FAIL export: {exc}", file=sys.stderr)
            return 1
        failures = verify_bundle(bundle)
        print(bundle)
        for failure in failures:
            print(f"FAIL {failure}", file=sys.stderr)
        return 1 if failures else 0
    if len(args) != 2 or args[0] != "verify":
        print(USAGE, file=sys.stderr)
        return 2
    failures = verify_bundle(resolve_target(args[1]))
    if failures:
        for failure in failures:
            print(f"FAIL {failure}", file=sys.stderr)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
