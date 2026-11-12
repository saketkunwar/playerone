"""Unit tests for the agent front end config sections (A23, Req 23.1 to 23.4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from capme.config import ConfigError, FrontendConfig, load_frontend_config, parse_size

ROOT = Path(__file__).resolve().parents[3]


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "capme.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    cfg = load_frontend_config(tmp_path / "none.toml")
    assert cfg == FrontendConfig()
    assert cfg.agent.idle_timeout_min == 15
    assert cfg.limits.max_agent_processes == 2


def test_example_file_loads_and_matches_defaults() -> None:
    assert load_frontend_config(ROOT / "config" / "capme.example.toml") == FrontendConfig()


def test_values_override(tmp_path: Path) -> None:
    p = _write(tmp_path, '[agent]\nidle_timeout_min = 30\n[budgets]\nmuse_tokens_per_day = "unlimited"\n')
    cfg = load_frontend_config(p)
    assert cfg.agent.idle_timeout_min == 30
    assert cfg.budgets.muse_tokens_per_day == "unlimited"


def test_unknown_key_reports_key_and_line(tmp_path: Path) -> None:
    p = _write(tmp_path, '[agent]\nkiro_bin = "x"\nidle_timeout = 3\n')
    with pytest.raises(ConfigError) as ei:
        load_frontend_config(p)
    msg = str(ei.value)
    assert "agent.idle_timeout" in msg and "line 3" in msg and "unknown key" in msg


def test_out_of_range_reports_key_and_line(tmp_path: Path) -> None:
    p = _write(tmp_path, "# c\n[limits]\n\nmax_agent_processes = 9\n")
    with pytest.raises(ConfigError) as ei:
        load_frontend_config(p)
    assert "limits.max_agent_processes" in str(ei.value)
    assert "line 4" in str(ei.value)


@pytest.mark.parametrize(
    "text",
    [
        "[agent]\nprompt_queue_max = 6\n",
        "[agent]\nstall_timeout_s = 29\n",
        '[agent]\npresenter = "never"\n',
        '[limits]\nagent_memory_max = "lots"\n',
        '[limits]\nsource_file_max = "2G"\n',
        "[budgets]\nkiro_credits_per_day = 0\n",
    ],
)
def test_bad_values_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError):
        load_frontend_config(_write(tmp_path, text))


def test_unknown_key_in_muse(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"muse\.key.*line 2"):
        load_frontend_config(_write(tmp_path, '[muse]\nkey = "x"\n'))


def test_bad_toml_names_line(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="line 2"):
        load_frontend_config(_write(tmp_path, "[agent]\n= =\n"))


def test_other_tables_ignored(tmp_path: Path) -> None:
    assert load_frontend_config(_write(tmp_path, "[engine]\nfoo = 1\n")) == FrontendConfig()


def test_parse_size() -> None:
    assert parse_size("2G") == 2 * 1024**3
    assert parse_size("512m") == 512 * 1024**2
    assert parse_size("100") == 100
    with pytest.raises(ValueError):
        parse_size("x")


def test_example_lists_every_key() -> None:
    text = (ROOT / "config" / "capme.example.toml").read_text()
    for model in (FrontendConfig(),):
        for sec in ("agent", "muse", "budgets", "limits"):
            for key in type(getattr(model, sec)).model_fields:
                assert f"\n{key} = " in text or f"\n{key}=" in text, key
