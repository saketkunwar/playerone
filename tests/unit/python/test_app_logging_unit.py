"""The application's own INFO lines are shown, once, and pass the redactor (a decision left no trace before)."""
from __future__ import annotations

import logging

from capme.security.logconfig import RedactingAppFormatter, install_app_logging


def test_install_is_idempotent_and_sets_info() -> None:
    app = logging.getLogger("capme")
    before = list(app.handlers)
    try:
        install_app_logging()
        install_app_logging()
        added = [h for h in app.handlers if h not in before]
        assert len(added) == 1 and app.level == logging.INFO and app.propagate is False
    finally:
        for h in [h for h in app.handlers if h not in before]:
            app.removeHandler(h)
        app.setLevel(logging.NOTSET)
        app.propagate = True


def test_a_line_shows_time_level_logger_and_message() -> None:
    record = logging.LogRecord("capme.agent.orchestrator", logging.INFO, __file__, 1, "permission request %s", ("7",), None)
    line = RedactingAppFormatter().format(record)
    assert line.endswith("INFO capme.agent.orchestrator: permission request 7")
