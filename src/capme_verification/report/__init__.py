"""Showcase_Report generation (engine Req 26.11-26.18; capme-agent-frontend Req 24.8).

PARTIAL: engine task 34 (full generator) is not implemented. This package holds the part that
task 23.1 needs: the per-task tables, the "hardened false negatives" row and one section per
HARDENED_FALSE_NEGATIVE event. Cells the log cannot fill are ``n/a``. No LLM calls.
"""
from capme_verification.report.render import generate_showcase_report, render_report

__all__ = ["generate_showcase_report", "render_report"]
