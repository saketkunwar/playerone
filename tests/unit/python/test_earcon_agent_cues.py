from capme.csp.earcon_rule import agent_turn_dedupe_key
from capme.csp.models import Earcon


def test_agent_cues_exist_with_name_values() -> None:
    assert Earcon.AGENT_DONE.value == "AGENT_DONE"
    assert Earcon.AGENT_FAILED.value == "AGENT_FAILED"
    assert Earcon["AGENT_DONE"] is Earcon.AGENT_DONE


def test_existing_cues_unchanged() -> None:
    names = [e.name for e in Earcon]
    assert names[:5] == ["CHIME_VERIFIED", "TONE_INFERRED", "TONE_SPECULATIVE", "ALERT_CONFLICT", "PROMPT_HITL"]
    assert names[5:] == ["AGENT_DONE", "AGENT_FAILED"]


def test_agent_dedupe_key() -> None:
    assert agent_turn_dedupe_key("s1", 2) == "s1:2"
