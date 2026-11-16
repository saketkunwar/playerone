"""``python -m capme.inspect <path> [--json]``."""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from capme.inspect.report import inspect_project, render_text


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m capme.inspect")
    ap.add_argument("path")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    report = inspect_project(args.path)
    sys.stdout.write((json.dumps(report, indent=2) if args.json else render_text(report)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
