#!/usr/bin/env python3
"""Scan a folder that is about to be published for secrets. Exit 1 if any are found.

    .venv/bin/python scripts/showcase/scan_recording.py showcase/dist

Two checks:
1. Patterns of well-known credentials (API keys, tokens, private keys, bearer headers).
2. The actual secret values on this machine (the CAPME secrets file, the Muse auth file, the live backend's
   environment file), so a key that matches no pattern is still caught. Values are compared in memory and never
   printed; a hit reports only the file and which secret it was.

3. Personal details that ``redact.py`` should have replaced: Tailscale addresses and this machine's user name.

Also lists home-folder paths as a note (not a failure).
"""
from __future__ import annotations

import getpass
import json
import re
import sys
from pathlib import Path

PATTERNS = {
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "Anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"),
    "OpenAI-style key": re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "Slack token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "bearer header": re.compile(r"Authorization[\"']?\s*[:=]\s*[\"']?Bearer\s+[A-Za-z0-9._\-]{16,}", re.I),
    "capme bearer subprotocol": re.compile(r"capme\.bearer\.[A-Za-z0-9]{16,}"),
    "token in a URL": re.compile(r"[#?&]token=[A-Za-z0-9._\-]{16,}"),
}
NOTES = {
    "home-folder path": re.compile(r"/home/[a-z_][a-z0-9_-]*/"),
}
# (?<![\d.]) rather than \b: in JSON an address often follows an escaped newline ("\n100..."), and \b sees "n1"
# as one word.
TAILNET = re.compile(r"(?<![\d.])100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?!\d)")
TEXT = {".json", ".html", ".js", ".css", ".txt", ".md", ".map", ".svg"}


def local_secrets() -> dict[str, str]:
    """Secret values on this machine, by name. Only values of 12 characters or more (shorter ones match by chance)."""
    found: dict[str, str] = {}
    home = Path.home()
    for env_file in (home / "playerone/config/secrets.env", home / "capme-run/config/secrets.env", home / "capme-run/.env"):
        if env_file.is_file():
            for line in env_file.read_text(errors="replace").splitlines():
                key, sep, value = line.partition("=")
                value = value.strip().strip("'\"")
                if sep and len(value) >= 12 and re.search(r"KEY|TOKEN|SECRET|PASS", key, re.I):
                    found[f"{env_file.name}:{key.strip()}"] = value
    auth = home / ".config/muse/auth.json"
    if auth.is_file():
        def walk(node: object, path: str) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    walk(v, f"{path}.{k}")
            elif isinstance(node, str) and len(node) >= 12:
                found[f"muse auth{path}"] = node
        try:
            walk(json.loads(auth.read_text()), "")
        except ValueError:
            pass
    return found


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "showcase/dist")
    secrets = local_secrets()
    hits: list[str] = []
    notes: dict[str, set[str]] = {k: set() for k in NOTES}
    files = 0
    for f in root.rglob("*"):
        if not f.is_file() or (f.suffix not in TEXT and f.suffix != ""):
            continue
        files += 1
        text = f.read_text(errors="replace")
        rel = f.relative_to(root)
        for name, pat in PATTERNS.items():
            if pat.search(text):
                hits.append(f"{rel}: {name}")
        for name, value in secrets.items():
            if value in text:
                hits.append(f"{rel}: the value of {name}")
        if TAILNET.search(text):
            hits.append(f"{rel}: Tailscale address (run redact.py)")
        if re.search(rf"\b{re.escape(getpass.getuser())}\b", text):
            hits.append(f"{rel}: this machine's user name (run redact.py)")
        for name, pat in NOTES.items():
            notes[name].update(m.group(0) for m in pat.finditer(text))
    print(f"scanned {files} files under {root}; {len(secrets)} local secret values checked")
    for name, values in notes.items():
        if values:
            print(f"note: {name}s present: {', '.join(sorted(values)[:6])}")
    if hits:
        print("SECRETS OR PERSONAL DETAILS FOUND, do not publish:")
        for h in sorted(set(hits)):
            print("  " + h)
        return 1
    print("no secrets or personal details found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
