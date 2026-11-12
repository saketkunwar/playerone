"""Facts about the Muse Model API through the `anthropic` SDK (task 2.2; marker ``muse``).

Calls https://api.meta.ai with one fixed short prompt (a few hundred tokens). Skipped when no
Muse key is found. Run on its own:  pytest tests/unit/python/test_muse_facts.py -m muse
"""
from __future__ import annotations

import asyncio

import pytest

import muse_probe

pytestmark = [
    pytest.mark.muse,
    pytest.mark.skipif(muse_probe.load_key() is None, reason="no Muse key (MODEL_API_KEY or auth file)"),
]


def test_streaming_works_and_reports_usage() -> None:
    out = asyncio.run(muse_probe.main())
    assert "stream_error" not in out, out.get("stream_error")
    s = out["stream"]
    assert s["text"].lower().startswith("ready") and s["stop_reason"] == "end_turn"
    assert s["ttft_s"] is not None and s["ttft_s"] < 15
    assert s["usage"]["input_tokens"] > 0 and s["usage"]["output_tokens"] > 0
    assert out["complete"]["text"].lower().startswith("ready")


def test_a_bad_key_is_an_authentication_error_with_status_401() -> None:
    out = asyncio.run(muse_probe.bad_key())
    assert out["type"] == "AuthenticationError" and out["status"] == 401
