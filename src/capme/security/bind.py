"""Bind address resolution (design component 20; Req 23.4, 23.5).

An explicitly configured address wins, including ``0.0.0.0``. Otherwise the host's
Tailscale IPv4 address is used when it has one (100.64.0.0/10), else ``127.0.0.1``.
"""

from __future__ import annotations

import ipaddress
import subprocess
from collections.abc import Callable

from capme.config import ConfigError

LOOPBACK = "127.0.0.1"
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_TIMEOUT_S = 2.0

# Returns (exit_code, stdout). May raise OSError or subprocess.TimeoutExpired.
TailscaleRunner = Callable[[], tuple[int, str]]


def run_tailscale_ip() -> tuple[int, str]:
    proc = subprocess.run(
        ["tailscale", "ip", "-4"],
        capture_output=True,
        text=True,
        timeout=TAILSCALE_TIMEOUT_S,
        check=False,
    )
    return proc.returncode, proc.stdout


def tailscale_address(runner: TailscaleRunner = run_tailscale_ip) -> str | None:
    """The host's Tailscale IPv4 address, or None when there is none."""
    try:
        code, out = runner()
    except (OSError, subprocess.SubprocessError):
        return None
    if code != 0:
        return None
    for line in out.splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            return None
        if isinstance(addr, ipaddress.IPv4Address) and addr in TAILSCALE_NET:
            return str(addr)
        return None
    return None


def resolve_bind_address(
    configured: str | None, runner: TailscaleRunner = run_tailscale_ip
) -> str:
    """Resolve the address to bind (Req 23.4, 23.5)."""
    if configured:
        try:
            return str(ipaddress.ip_address(configured.strip()))
        except ValueError:
            raise ConfigError("CAPME_BIND_ADDRESS is not a valid IP address") from None
    return tailscale_address(runner) or LOOPBACK
