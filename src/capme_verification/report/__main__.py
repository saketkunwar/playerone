"""``python -m capme_verification.report`` regenerates verification/log/summary_report.md."""
from __future__ import annotations

from pathlib import Path

from capme_verification.report.render import DEFAULT_LOG, DEFAULT_REPORT, generate_showcase_report

if __name__ == "__main__":
    print(generate_showcase_report(Path(DEFAULT_LOG), Path(DEFAULT_REPORT)))
