"""Tests for capme.security.redact (Req 23.8, 23.9, 23.11)."""
from __future__ import annotations

import io
import logging
import sys

import pytest

from capme.security import redact as r
from helpers import FAKE_SECRET_A, FAKE_SECRET_B

MARKER = "[REDACTED]"


def _ant_key(n: int = 20) -> str:
    # Built from parts so no key-shaped literal sits in the file.
    return "sk-ant-" + "A" * n


# --------------------------------------------------------------------------- validation


class TestValidateSecretValues:
    def test_marker_constant(self) -> None:
        assert r.MARKER == MARKER

    def test_min_length_is_eight(self) -> None:
        assert r.MIN_SECRET_LENGTH == 8

    def test_accepts_exactly_eight_chars(self) -> None:
        assert r.validate_secret_values(["abcdefgh"]) == ("abcdefgh",)

    def test_rejects_seven_chars(self) -> None:
        with pytest.raises(r.RedactionConfigError):
            r.validate_secret_values(["abcdefg"])

    def test_error_message_never_contains_the_value(self) -> None:
        value = "short1!"
        with pytest.raises(r.RedactionConfigError) as exc:
            r.validate_secret_values([value])
        assert value not in str(exc.value)

    @pytest.mark.parametrize("bad", ["REDACTED", "[REDACTED]", "[REDACTE", "EDACTED]"])
    def test_rejects_values_contained_in_marker(self, bad: str) -> None:
        with pytest.raises(r.RedactionConfigError):
            r.validate_secret_values([bad])

    def test_marker_error_does_not_leak_value(self) -> None:
        with pytest.raises(r.RedactionConfigError) as exc:
            r.validate_secret_values(["REDACTED"])
        assert "REDACTED" not in str(exc.value)

    def test_empty_strings_are_ignored(self) -> None:
        assert r.validate_secret_values(["", "", FAKE_SECRET_A]) == (FAKE_SECRET_A,)

    def test_empty_input(self) -> None:
        assert r.validate_secret_values([]) == ()

    def test_deduplicates(self) -> None:
        assert r.validate_secret_values([FAKE_SECRET_A, FAKE_SECRET_A]) == (FAKE_SECRET_A,)

    def test_longest_first_then_lexicographic(self) -> None:
        out = r.validate_secret_values(["bbbbbbbb", "aaaaaaaa", "cccccccccc"])
        assert out == ("cccccccccc", "aaaaaaaa", "bbbbbbbb")

    def test_accepts_generator(self) -> None:
        assert r.validate_secret_values(v for v in [FAKE_SECRET_A]) == (FAKE_SECRET_A,)

    def test_one_bad_value_rejects_whole_set(self) -> None:
        with pytest.raises(r.RedactionConfigError):
            r.validate_secret_values([FAKE_SECRET_A, "tiny"])

    def test_config_error_is_value_error(self) -> None:
        assert issubclass(r.RedactionConfigError, ValueError)


class TestConfigureSecrets:
    def test_configured_value_is_redacted(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        assert r.redact(f"x {FAKE_SECRET_A} y") == f"x {MARKER} y"

    def test_unconfigured_text_untouched(self) -> None:
        assert r.redact("nothing to see here") == "nothing to see here"

    def test_configure_replaces_previous_set(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        r.configure_secrets([FAKE_SECRET_B])
        text = f"{FAKE_SECRET_A} and {FAKE_SECRET_B}"
        assert r.redact(text) == f"{FAKE_SECRET_A} and {MARKER}"

    def test_configure_empty_clears(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        r.configure_secrets([])
        assert r.redact(FAKE_SECRET_A) == FAKE_SECRET_A

    def test_failed_configure_keeps_previous_set(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        with pytest.raises(r.RedactionConfigError):
            r.configure_secrets(["short"])
        assert r.redact(FAKE_SECRET_A) == MARKER


# --------------------------------------------------------------------------- redact


class TestRedactValues:
    def test_every_occurrence_replaced(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        out = r.redact(f"{FAKE_SECRET_A}|{FAKE_SECRET_A}|{FAKE_SECRET_A}")
        assert out == f"{MARKER}|{MARKER}|{MARKER}"

    def test_multiple_secrets(self) -> None:
        r.configure_secrets([FAKE_SECRET_A, FAKE_SECRET_B])
        out = r.redact(f"a={FAKE_SECRET_A} b={FAKE_SECRET_B}")
        assert out == f"a={MARKER} b={MARKER}"

    def test_adjacent_secrets(self) -> None:
        r.configure_secrets([FAKE_SECRET_A, FAKE_SECRET_B])
        out = r.redact(FAKE_SECRET_A + FAKE_SECRET_B)
        assert FAKE_SECRET_A not in out and FAKE_SECRET_B not in out

    def test_secret_that_is_a_prefix_of_another(self) -> None:
        short, long_ = "prefix-secret", "prefix-secret-and-more"
        r.configure_secrets([short, long_])
        out = r.redact(f"v={long_}")
        assert out == f"v={MARKER}"  # longest match wins, no "-and-more" tail left over

    def test_overlapping_secrets_leave_neither_in_full(self) -> None:
        s1, s2 = "ABCDEFGH12", "FGH12XYZ99"
        r.configure_secrets([s1, s2])
        out = r.redact(s1 + "XYZ99")
        assert s1 not in out and s2 not in out

    def test_regex_metacharacters_are_literal(self) -> None:
        secret = "a.b*c+d?e(f)[g]"
        r.configure_secrets([secret])
        assert r.redact(f"<{secret}>") == f"<{MARKER}>"
        assert r.redact("aXbbbcccde") == "aXbbbcccde"

    def test_unicode_secret(self) -> None:
        secret = "pässwörd-日本語-1234"
        r.configure_secrets([secret])
        assert r.redact(f"[{secret}]") == f"[{MARKER}]"

    def test_multiline_text(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        out = r.redact(f"line1\n{FAKE_SECRET_A}\nline3")
        assert out == f"line1\n{MARKER}\nline3"

    def test_empty_text(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        assert r.redact("") == ""

    def test_case_sensitive(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        upper = FAKE_SECRET_A.upper()
        assert r.redact(upper) == upper

    def test_redaction_invariant_for_several_payloads(self) -> None:
        # Req 23.11: no substring equal to a configured secret survives.
        secrets = [FAKE_SECRET_A, FAKE_SECRET_B]
        r.configure_secrets(secrets)
        payloads = [
            f"{FAKE_SECRET_A}",
            f"x{FAKE_SECRET_A}{FAKE_SECRET_B}y",
            f"{FAKE_SECRET_A[:5]}{FAKE_SECRET_A}{FAKE_SECRET_A[5:]}",
            f'{{"k": "{FAKE_SECRET_B}"}}',
            f"{FAKE_SECRET_A}{FAKE_SECRET_A}",
        ]
        for p in payloads:
            out = r.redact(p)
            for s in secrets:
                assert s not in out

    def test_idempotent(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        once = r.redact(f"Bearer abc {FAKE_SECRET_A}")
        assert r.redact(once) == once

    def test_marker_is_not_re_redacted(self) -> None:
        assert r.redact(MARKER) == MARKER


class TestRedactWith:
    def test_explicit_values_used(self) -> None:
        assert r.redact_with(f"a {FAKE_SECRET_A}", [FAKE_SECRET_A]) == f"a {MARKER}"

    def test_does_not_use_global_configuration(self) -> None:
        r.configure_secrets([FAKE_SECRET_B])
        assert r.redact_with(FAKE_SECRET_B, []) == FAKE_SECRET_B

    def test_patterns_still_applied(self) -> None:
        assert r.redact_with("Bearer abc123", []) == MARKER

    def test_empty_values_ignored(self) -> None:
        assert r.redact_with("hello", [""]) == "hello"


class TestRedactPatterns:
    def test_anthropic_style_key(self) -> None:
        key = _ant_key()
        assert r.redact(f"key={key}!") == f"key={MARKER}!"

    def test_anthropic_key_length_boundary(self) -> None:
        assert r.redact(_ant_key(10)) == MARKER
        assert r.redact(_ant_key(9)) == _ant_key(9)

    def test_anthropic_key_with_underscore_and_dash(self) -> None:
        key = "sk-ant-" + "ab_-" * 5
        assert r.redact(f"[{key}]") == f"[{MARKER}]"

    @pytest.mark.parametrize("prefix", ["pk-lf-", "sk-lf-"])
    def test_langfuse_style_keys(self, prefix: str) -> None:
        key = prefix + "a1-" * 5
        assert r.redact(f"x {key} y") == f"x {MARKER} y"

    @pytest.mark.parametrize("prefix", ["pk-lf-", "sk-lf-"])
    def test_langfuse_key_length_boundary(self, prefix: str) -> None:
        assert r.redact(prefix + "a" * 10) == MARKER
        assert r.redact(prefix + "a" * 9) == prefix + "a" * 9

    def test_bearer_header(self) -> None:
        assert r.redact("Authorization: Bearer abc.def-123") == f"Authorization: {MARKER}"

    def test_bearer_with_multiple_spaces(self) -> None:
        assert r.redact("Bearer    token123") == MARKER

    def test_bearer_without_token_not_matched(self) -> None:
        assert r.redact("Bearer") == "Bearer"

    def test_capme_bearer_token(self) -> None:
        assert r.redact("token=capme.bearer.abcdef123456 rest") == f"token={MARKER} rest"

    def test_multiple_patterns_in_one_text(self) -> None:
        text = f"{_ant_key()} and Bearer zzz and capme.bearer.qqq"
        out = r.redact(text)
        assert "sk-ant-" not in out and "zzz" not in out and "qqq" not in out

    def test_pattern_and_value_together(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        out = r.redact(f"{FAKE_SECRET_A} {_ant_key()}")
        assert out == f"{MARKER} {MARKER}"

    def test_ordinary_text_untouched(self) -> None:
        text = "The sk-learn model and a bearer of news."
        assert r.redact(text) == text


# --------------------------------------------------------------------------- logging


def _record(msg: str, args: tuple[object, ...] | None = None, exc_info: object = None) -> logging.LogRecord:
    return logging.LogRecord("t", logging.ERROR, __file__, 1, msg, args, exc_info)  # type: ignore[arg-type]


class TestRedactingFilter:
    def test_message_redacted_and_record_kept(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        rec = _record(f"hello {FAKE_SECRET_A}")
        assert r.RedactingFilter().filter(rec) is True
        assert rec.getMessage() == f"hello {MARKER}"

    def test_args_are_merged_then_redacted(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        rec = _record("token=%s n=%d", (FAKE_SECRET_A, 3))
        r.RedactingFilter().filter(rec)
        assert rec.getMessage() == f"token={MARKER} n=3"
        assert rec.args is None

    def test_pattern_in_message(self) -> None:
        rec = _record("sent Bearer abc123 to server")
        r.RedactingFilter().filter(rec)
        assert "abc123" not in rec.getMessage()

    def test_exception_info_is_redacted(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        try:
            raise RuntimeError(f"failed with {FAKE_SECRET_A}")
        except RuntimeError:
            rec = _record("boom", exc_info=sys.exc_info())
        r.RedactingFilter().filter(rec)
        assert rec.exc_info is None
        assert rec.exc_text is not None
        assert FAKE_SECRET_A not in rec.exc_text
        assert "RuntimeError" in rec.exc_text

    def test_existing_exc_text_is_redacted(self) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        rec = _record("boom")
        rec.exc_text = f"Traceback ... {FAKE_SECRET_A}"
        r.RedactingFilter().filter(rec)
        assert rec.exc_text == f"Traceback ... {MARKER}"

    def test_record_without_exception_has_no_exc_text(self) -> None:
        rec = _record("plain")
        r.RedactingFilter().filter(rec)
        assert not rec.exc_text


class TestInstallLogFilter:
    def test_installs_on_root(self, clean_root_logger: logging.Logger) -> None:
        flt = r.install_log_filter()
        assert flt in clean_root_logger.filters

    def test_idempotent(self, clean_root_logger: logging.Logger) -> None:
        a = r.install_log_filter()
        b = r.install_log_filter()
        assert a is b
        assert sum(isinstance(f, r.RedactingFilter) for f in clean_root_logger.filters) == 1

    def test_attaches_to_existing_handlers_once(self, clean_root_logger: logging.Logger) -> None:
        handler = logging.StreamHandler(io.StringIO())
        clean_root_logger.addHandler(handler)
        r.install_log_filter()
        r.install_log_filter()
        assert sum(isinstance(f, r.RedactingFilter) for f in handler.filters) == 1


class TestIntegrationLogging:
    def test_child_logger_output_is_redacted(self, clean_root_logger: logging.Logger) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        clean_root_logger.addHandler(handler)
        clean_root_logger.setLevel(logging.INFO)
        r.install_log_filter()

        logging.getLogger("capme.test.child").info("calling with %s", FAKE_SECRET_A)
        logging.getLogger("capme.test.child").warning("auth: Bearer abc123xyz")

        out = stream.getvalue()
        assert FAKE_SECRET_A not in out
        assert "abc123xyz" not in out
        assert MARKER in out

    def test_logged_exception_traceback_is_redacted(self, clean_root_logger: logging.Logger) -> None:
        r.configure_secrets([FAKE_SECRET_A])
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        clean_root_logger.addHandler(handler)
        clean_root_logger.setLevel(logging.INFO)
        r.install_log_filter()

        try:
            raise ValueError(f"bad token {FAKE_SECRET_A}")
        except ValueError:
            logging.getLogger("capme.test.exc").exception("request failed")

        out = stream.getvalue()
        assert "request failed" in out
        assert "ValueError" in out
        assert FAKE_SECRET_A not in out

    def test_secret_configured_after_install_is_still_redacted(
        self, clean_root_logger: logging.Logger
    ) -> None:
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        clean_root_logger.addHandler(handler)
        clean_root_logger.setLevel(logging.INFO)
        r.install_log_filter()
        r.configure_secrets([FAKE_SECRET_B])

        logging.getLogger("capme.test.late").info("v=%s", FAKE_SECRET_B)

        assert FAKE_SECRET_B not in stream.getvalue()
