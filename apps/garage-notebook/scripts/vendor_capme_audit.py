#!/usr/bin/env python3
"""Copy the CAPME desktop audit page into showcase/garage/capme/src/audit (repository root), unchanged, and record where it came from.

Reads the CAPME repository (never writes to it). The three files are copied byte for byte. The one type
they import from the rest of CAPME (RefTarget) is kept as a small excerpt. `showcase/garage/capme/VENDORED.json`
holds the source commit and the SHA-256 of every file, so a test can tell if a vendored file was edited.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3]  # the CAPME repository root
FILES = ["AuditPage.tsx", "api.ts", "target.ts"]
DEST = SOURCE / "showcase" / "garage" / "capme"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    audit = SOURCE / "src/desktop/src/audit"
    if not audit.is_dir():
        print(f"No CAPME audit folder at {audit}")
        return 1
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(SOURCE), *args], capture_output=True, text=True, check=True).stdout.strip()

    commit = git("rev-parse", "HEAD")
    dirty = [f for f in FILES if git("status", "--porcelain", "--", f"src/desktop/src/audit/{f}")]
    if dirty:
        print(f"Not copying: these differ from commit {commit[:12]}: {dirty}")
        return 1
    manifest: dict[str, object] = {"source_repo": str(SOURCE), "source_commit": commit, "files": {}, "excerpts": {}}
    for name in FILES:
        target = DEST / "src/audit" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((audit / name).read_bytes())
        manifest["files"][f"src/audit/{name}"] = {"from": f"src/desktop/src/audit/{name}", "sha256": sha(target)}  # type: ignore[index]
    ref = DEST / "src/views/ref.ts"
    manifest["excerpts"]["src/views/ref.ts"] = {  # type: ignore[index]
        "from": "src/desktop/src/views/ref.ts", "what": "the RefTarget type only", "sha256": sha(ref),
    }
    (DEST / "VENDORED.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Vendored {len(FILES)} files from commit {commit[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
