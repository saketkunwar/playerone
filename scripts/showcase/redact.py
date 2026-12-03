#!/usr/bin/env python3
"""Replace personal details in the showcase recording with placeholders, in place.

    .venv/bin/python scripts/showcase/redact.py [showcase/capme/public/recording]

``record_capme.py`` runs this after every recording; run it by hand only on an older recording.

What is replaced (found at run time, so this file names none of them):
- Tailscale addresses (100.64.0.0/10): every digit after ``100.`` becomes ``x``, e.g. ``100.xx.xxx.xx``.
- The Linux user name: in ``/home/<user>`` and anywhere else, e.g. the owner columns of ``ls -l``.
- Tailscale login names, taken from ``tailscale status`` lines in the recording (``<address> <host> <login>@``).

Every placeholder has exactly the length of what it replaces. Source citations point at byte offsets inside
``sources/*.txt``, so equal lengths keep every highlighted span on the right text.

Kept as recorded: hashes (``record_sha256``, ``entry_sha256``) were computed over the original records and are only
displayed, never recomputed by the page. Private LAN addresses (192.168.x.x) and device names are kept.
"""
from __future__ import annotations

import getpass
import re
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[2] / "showcase" / "capme" / "public" / "recording"
TEXT = {".json", ".txt"}
TAILNET = re.compile(rb"(?<![\d.])100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?![\d])")
STATUS_LOGIN = re.compile(rb"100\.[\dx]+\.[\dx]+\.[\dx]+\s+\S+\s+([A-Za-z0-9._-]{3,})@\s")
HOME_USER = re.compile(rb"/home/([a-z_][a-z0-9_-]{2,})/")


def placeholder(word: bytes) -> bytes:
    return (b"example" + b"x" * len(word))[: len(word)]


def mask_address(m: re.Match[bytes]) -> bytes:
    return b"100." + re.sub(rb"\d", b"x", m.group(0)[4:])


def names(files: list[Path]) -> set[bytes]:
    """User and login names to replace: this machine's user, every /home/<user>, every tailscale status login."""
    found = {getpass.getuser().encode()}
    for f in files:
        data = f.read_bytes()
        found.update(HOME_USER.findall(data))
        found.update(STATUS_LOGIN.findall(TAILNET.sub(mask_address, data)))
    return {n for n in found if len(n) >= 3}


def split_pieces(files: list[Path]) -> list[tuple[bytes, bytes]]:
    """Streamed text arrives in chunks, so an address can be cut in two ("...address 100.67" then ".231.50:8000").
    For every address in the recording, the pieces that end one JSON string or start the next, with their masks."""
    addrs: set[bytes] = set()
    for f in files:
        addrs.update(m.group(0) for m in TAILNET.finditer(f.read_bytes()))
    pieces: list[tuple[bytes, bytes]] = []
    for a in addrs:
        for k in range(3, len(a) - 3):
            head, tail = a[:k], a[k:]
            if k >= 6:  # "100.6" and longer; "100" alone is too common to touch
                pieces.append((head + b'"', re.sub(rb"\d", b"x", head) + b'"'))
            if b"." in tail and len(tail) >= 5:
                pieces.append((b'"' + tail, b'"' + re.sub(rb"\d", b"x", tail)))
    return sorted(pieces, key=lambda p: len(p[0]), reverse=True)


def redact_dir(root: Path) -> dict[str, int]:
    """Rewrite every text file under root. Returns counts per kind (no values, so nothing personal is printed)."""
    files = [f for f in root.rglob("*") if f.is_file() and f.suffix in TEXT]
    words = sorted(names(files), key=len, reverse=True)
    pieces = split_pieces(files)
    counts = {"Tailscale addresses": 0, "split address pieces": 0, "user and login names": 0}
    for f in files:
        data = f.read_bytes()
        size = len(data)
        data, n = TAILNET.subn(mask_address, data)
        counts["Tailscale addresses"] += n
        for old, new in pieces:
            counts["split address pieces"] += data.count(old)
            data = data.replace(old, new)
        for w in words:
            counts["user and login names"] += data.count(w)
            data = data.replace(w, placeholder(w))
        assert len(data) == size, f
        f.write_bytes(data)
    counts["distinct names"] = len(words)
    return counts


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    for kind, n in redact_dir(root).items():
        print(f"{n:6d}  {kind}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
