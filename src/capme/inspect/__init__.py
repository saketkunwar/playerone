"""Spec_Inspector (design A18; Req 21): read-only report on Kiro spec projects."""
from __future__ import annotations

from capme.inspect.report import inspect_project, render_text
from capme.inspect.verdict import compute_verdict

__all__ = ["compute_verdict", "inspect_project", "render_text"]
