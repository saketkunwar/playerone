"""CspStreamScanner: events, chunking, fences, draft earcon, errors (Req 2.4-2.7, design D-3)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from helpers import make_doc, make_full_doc

from capme.csp.stream_scanner import CspStreamScanner, ScanEvent
from capme.csp.validator import validate_field

TOP_KEYS = ["epistemic_summary", "spoken_projection", "csp_version", "message_id", "provenance_ledger", "audit_claims"]


def compact(doc: Any) -> str:
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False)


def scan(text: str, chunks: list[str] | None = None) -> list[ScanEvent]:
    scanner = CspStreamScanner()
    events: list[ScanEvent] = []
    for piece in chunks if chunks is not None else [text]:
        events.extend(scanner.feed(piece))
    events.extend(scanner.finish())
    return events


def by_size(text: str, size: int) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)]


def kinds(events: list[ScanEvent]) -> list[str]:
    return [e.kind for e in events]


def fields(events: list[ScanEvent]) -> list[tuple[str | None, str | None]]:
    return [(e.key, e.raw) for e in events if e.kind == "FIELD_COMPLETE"]


def drafts(events: list[ScanEvent]) -> list[ScanEvent]:
    return [e for e in events if e.kind == "DRAFT_EARCON"]


def doc_with_summary(summary_json: str, rest: str = '"spoken_projection":{}') -> str:
    return '{"epistemic_summary":' + summary_json + "," + rest + "}"


# ------------------------------------------------------------ event stream


def test_valid_document_event_sequence() -> None:
    events = scan(compact(make_doc()))
    assert kinds(events) == [
        "DRAFT_EARCON",
        "FIELD_COMPLETE",
        "FIELD_COMPLETE",
        "FIELD_COMPLETE",
        "FIELD_COMPLETE",
        "FIELD_COMPLETE",
        "FIELD_COMPLETE",
        "DOCUMENT_COMPLETE",
    ]


def test_field_events_carry_key_and_raw_json_in_document_order() -> None:
    doc = make_doc()
    events = scan(compact(doc))
    assert [k for k, _ in fields(events)] == TOP_KEYS
    for key, raw in fields(events):
        assert raw == compact(doc[key])
        assert json.loads(raw) == doc[key]


def test_full_document_fields_in_order() -> None:
    doc = make_full_doc()
    events = scan(compact(doc))
    assert [k for k, _ in fields(events)] == list(doc)
    assert {k: json.loads(r) for k, r in fields(events)} == doc  # type: ignore[arg-type]


def test_draft_earcon_comes_before_the_summary_field_completes() -> None:
    events = scan(compact(make_doc()))
    assert events[0].kind == "DRAFT_EARCON"
    assert events[1].kind == "FIELD_COMPLETE" and events[1].key == "epistemic_summary"


def test_document_complete_is_last_and_unique() -> None:
    events = scan(compact(make_full_doc()))
    assert events[-1].kind == "DOCUMENT_COMPLETE"
    assert kinds(events).count("DOCUMENT_COMPLETE") == 1


def test_no_scan_error_for_a_valid_document() -> None:
    assert "SCAN_ERROR" not in kinds(scan(compact(make_full_doc())))


def test_document_complete_event_has_no_key_or_raw() -> None:
    event = scan("{}")[-1]
    assert (event.kind, event.key, event.raw) == ("DOCUMENT_COMPLETE", None, None)


def test_document_complete_is_emitted_by_feed_not_only_finish() -> None:
    scanner = CspStreamScanner()
    assert kinds(scanner.feed('{"a":1}')) == ["FIELD_COMPLETE", "DOCUMENT_COMPLETE"]
    assert scanner.finish() == []


def test_field_complete_is_emitted_when_the_value_ends() -> None:
    scanner = CspStreamScanner()
    assert scanner.feed('{"a":1') == []  # number may continue
    assert fields(scanner.feed(",")) == [("a", "1")]


def test_field_complete_for_last_field_comes_with_document_complete() -> None:
    scanner = CspStreamScanner()
    assert scanner.feed('{"a":[1,2]') == []
    assert kinds(scanner.feed("}")) == ["FIELD_COMPLETE", "DOCUMENT_COMPLETE"]


def test_scan_events_are_frozen_models() -> None:
    event = ScanEvent(kind="FIELD_COMPLETE", key="a", raw="1")
    with pytest.raises(Exception):
        event.raw = "2"  # type: ignore[misc]


def test_scan_event_rejects_unknown_kind() -> None:
    with pytest.raises(Exception):
        ScanEvent(kind="NOPE")  # type: ignore[arg-type]


# ---------------------------------------------------------- value shapes


def test_scalar_values() -> None:
    events = scan('{"s":"text","n":-12.5e3,"t":true,"f":false,"z":null}')
    assert fields(events) == [("s", '"text"'), ("n", "-12.5e3"), ("t", "true"), ("f", "false"), ("z", "null")]


def test_nested_objects_and_arrays_are_one_field() -> None:
    value = '{"a":[1,{"b":[2,3]},[]],"c":{}}'
    assert fields(scan('{"k":' + value + ',"after":1}')) == [("k", value), ("after", "1")]


def test_whitespace_between_tokens_is_tolerated_and_stripped_from_raw() -> None:
    events = scan('  {\n  "a" :  1 ,\n "b"\t:\t[1, 2]  \n}  \n')
    assert fields(events) == [("a", "1"), ("b", "[1, 2]")]
    assert events[-1].kind == "DOCUMENT_COMPLETE"


def test_pretty_printed_document() -> None:
    doc = make_full_doc()
    events = scan(json.dumps(doc, indent=2))
    assert [k for k, _ in fields(events)] == list(doc)
    assert {k: json.loads(r) for k, r in fields(events)} == doc  # type: ignore[arg-type]
    assert len(drafts(events)) == 1


def test_empty_object_completes_immediately() -> None:
    assert kinds(scan("{}")) == ["DOCUMENT_COMPLETE"]
    assert kinds(scan(" { } ")) == ["DOCUMENT_COMPLETE"]


def test_empty_string_and_empty_containers_as_values() -> None:
    assert fields(scan('{"a":"","b":[],"c":{}}')) == [("a", '""'), ("b", "[]"), ("c", "{}")]


def test_commas_and_braces_inside_strings_do_not_end_a_field() -> None:
    text = '{"a":"x,y}z{[","b":"]"}'
    assert fields(scan(text)) == [("a", '"x,y}z{[",'.rstrip(",")), ("b", '"]"')]


def test_escaped_quote_inside_string() -> None:
    text = r'{"a":"say \"hi\", then }","b":1}'
    assert fields(scan(text)) == [("a", r'"say \"hi\", then }"'), ("b", "1")]


def test_escaped_backslash_before_closing_quote() -> None:
    text = r'{"a":"path\\","b":2}'
    events = scan(text)
    assert fields(events) == [("a", r'"path\\"'), ("b", "2")]
    assert events[-1].kind == "DOCUMENT_COMPLETE"


def test_unicode_escape_and_raw_unicode() -> None:
    text = '{"a":"\\u00e9\\ud83d\\ude00","b":"caf\u00e9 \u65e5\u672c \U0001f600"}'
    assert fields(scan(text)) == [("a", '"\\u00e9\\ud83d\\ude00"'), ("b", '"caf\u00e9 \u65e5\u672c \U0001f600"')]


def test_escaped_key_is_decoded() -> None:
    assert fields(scan('{"a\\u0062":1}')) == [("ab", "1")]


def test_key_with_braces_and_quotes() -> None:
    assert fields(scan('{"we{ird\\"key}":1}')) == [('we{ird"key}', "1")]


def test_nested_keys_with_same_name_do_not_become_fields() -> None:
    events = scan('{"a":{"a":1,"b":2},"c":3}')
    assert [k for k, _ in fields(events)] == ["a", "c"]


def test_strings_containing_fence_markers_are_ordinary() -> None:
    text = '{"a":"```json {not a fence}```"}'
    assert fields(scan(text)) == [("a", '"```json {not a fence}```"')]


def test_long_string_value() -> None:
    big = "x" * 100_000
    assert fields(scan('{"a":"' + big + '"}')) == [("a", '"' + big + '"')]


def test_deeply_nested_value() -> None:
    value = "[" * 200 + "1" + "]" * 200
    assert fields(scan('{"a":' + value + "}")) == [("a", value)]


# --------------------------------------------------------- fences, whitespace


def test_json_fence_prefix_and_suffix_are_skipped() -> None:
    doc = make_doc()
    events = scan("```json\n" + compact(doc) + "\n```")
    assert [k for k, _ in fields(events)] == TOP_KEYS
    assert events[-1].kind == "DOCUMENT_COMPLETE"
    assert "SCAN_ERROR" not in kinds(events)


def test_fence_with_leading_whitespace() -> None:
    events = scan("\n  ```json\r\n" + compact(make_doc()) + "\r\n```\n")
    assert "SCAN_ERROR" not in kinds(events)
    assert len(fields(events)) == 6


def test_fence_directly_followed_by_brace() -> None:
    assert "SCAN_ERROR" not in kinds(scan("```json" + compact(make_doc())))


def test_missing_closing_fence_is_accepted() -> None:
    events = scan("```json\n" + compact(make_doc()))
    assert events[-1].kind == "DOCUMENT_COMPLETE"
    assert "SCAN_ERROR" not in kinds(events)


def test_leading_and_trailing_whitespace_without_fence() -> None:
    events = scan("   \n\t" + compact(make_doc()) + "  \n\n")
    assert events[-1].kind == "DOCUMENT_COMPLETE"
    assert "SCAN_ERROR" not in kinds(events)


def test_fenced_and_unfenced_documents_give_identical_events() -> None:
    plain = scan(compact(make_full_doc()))
    fenced = scan("```json\n" + compact(make_full_doc()) + "\n```")
    assert plain == fenced


def test_draft_earcon_is_found_inside_a_fenced_document() -> None:
    events = scan("```json\n" + compact(make_doc()) + "\n```")
    assert [e.raw for e in drafts(events)] == ["CHIME_VERIFIED"]


# ------------------------------------------------------------- chunking


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 13, 50, 1000])
def test_chunk_size_does_not_change_events(size: int) -> None:
    text = compact(make_full_doc())
    assert scan(text, by_size(text, size)) == scan(text)


@pytest.mark.parametrize("size", [1, 3, 11])
def test_chunk_size_does_not_change_events_for_fenced_pretty_document(size: int) -> None:
    text = "```json\n" + json.dumps(make_full_doc(), indent=2) + "\n```\n"
    assert scan(text, by_size(text, size)) == scan(text)


def test_every_two_way_split_gives_the_same_events() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["statement"] = 'tricky "quote", brace } and \\ slash'
    text = "```json\n" + compact(doc) + "\n```"
    expected = scan(text)
    for cut in range(len(text) + 1):
        assert scan(text, [text[:cut], text[cut:]]) == expected, cut


def test_split_inside_escape_sequence() -> None:
    text = r'{"a":"x\"y","b":"\\","c":"\u00e9"}'
    expected = scan(text)
    assert fields(expected) == [("a", r'"x\"y"'), ("b", r'"\\"'), ("c", r'"\u00e9"')]
    for cut in range(len(text) + 1):
        assert scan(text, [text[:cut], text[cut:]]) == expected, cut


def test_split_inside_key_and_between_key_and_colon() -> None:
    text = '{"epistemic_summary" : {"earcon_cue" : "TONE_INFERRED"} , "z": 1 }'
    expected = scan(text)
    for cut in range(len(text) + 1):
        assert scan(text, [text[:cut], text[cut:]]) == expected, cut


def test_empty_chunks_are_harmless() -> None:
    text = compact(make_doc())
    assert scan(text, ["", text[:10], "", "", text[10:], ""]) == scan(text)


def test_one_chunk_may_carry_many_events() -> None:
    scanner = CspStreamScanner()
    events = scanner.feed(compact(make_doc()))
    assert len(events) == 8


def test_events_are_emitted_in_the_chunk_where_they_complete() -> None:
    scanner = CspStreamScanner()
    assert scanner.feed('{"a":"v') == []
    assert scanner.feed('alue"') == []
    assert fields(scanner.feed(',"b":')) == [("a", '"value"')]


def test_multibyte_characters_split_across_chunks_of_characters() -> None:
    text = '{"a":"\u65e5\u672c\u8a9e","b":"\U0001f600"}'
    assert scan(text, list(text)) == scan(text)


# --------------------------------------------------------- draft earcon


def test_draft_earcon_event_shape() -> None:
    event = drafts(scan(compact(make_doc())))[0]
    assert (event.kind, event.key, event.raw) == ("DRAFT_EARCON", "earcon_cue", "CHIME_VERIFIED")


@pytest.mark.parametrize("cue", ["CHIME_VERIFIED", "TONE_INFERRED", "TONE_SPECULATIVE", "ALERT_CONFLICT", "PROMPT_HITL"])
def test_every_earcon_name_drafts(cue: str) -> None:
    text = doc_with_summary('{"earcon_cue":"' + cue + '","dominant_derivation":"DIRECT_EXTRACTION","has_unresolved_conflict":false}')
    assert [e.raw for e in drafts(scan(text))] == [cue]


def test_draft_is_emitted_when_the_cue_string_closes_not_later() -> None:
    scanner = CspStreamScanner()
    assert scanner.feed('{"epistemic_summary":{"earcon_cue":"TONE_INF') == []
    assert scanner.feed("ERRED") == []
    events = scanner.feed('"')
    assert [(e.kind, e.raw) for e in events] == [("DRAFT_EARCON", "TONE_INFERRED")]


def test_draft_is_emitted_before_the_rest_of_the_summary_arrives() -> None:
    scanner = CspStreamScanner()
    events = scanner.feed('{"epistemic_summary": { "earcon_cue" :  "ALERT_CONFLICT" ')
    assert [e.raw for e in events] == ["ALERT_CONFLICT"]


def test_draft_with_flexible_whitespace() -> None:
    text = '{ "epistemic_summary" :\n {\n  "earcon_cue"\t:\n "PROMPT_HITL" ,\n "has_unresolved_conflict": false } }'
    assert [e.raw for e in drafts(scan(text))] == ["PROMPT_HITL"]


def test_draft_with_escaped_earcon_name_is_decoded() -> None:
    text = doc_with_summary('{"earcon_cue":"CHIME\\u005fVERIFIED"}')
    assert [e.raw for e in drafts(scan(text))] == ["CHIME_VERIFIED"]


def test_draft_is_emitted_only_once() -> None:
    text = doc_with_summary(
        '{"earcon_cue":"CHIME_VERIFIED","extra":{"earcon_cue":"ALERT_CONFLICT"},"more":["TONE_INFERRED"]}'
    )
    assert len(drafts(scan(text))) == 1


@pytest.mark.parametrize(
    "summary",
    [
        '{"dominant_derivation":"DIRECT_EXTRACTION","earcon_cue":"CHIME_VERIFIED"}',  # not first key
        '{"has_unresolved_conflict":false,"earcon_cue":"CHIME_VERIFIED"}',
        '{"earcon_cue":"LOUD_NOISE"}',  # not a valid Earcon
        '{"earcon_cue":"chime_verified"}',
        '{"earcon_cue":""}',
        '{"earcon_cue":null}',
        '{"earcon_cue":3}',
        '{"earcon_cue":["CHIME_VERIFIED"]}',
        '{"earcon_cue":{"x":"CHIME_VERIFIED"}}',
        '{"Earcon_Cue":"CHIME_VERIFIED"}',
        '{"earcon_cue_extra":"CHIME_VERIFIED"}',
        "{}",
        "[]",
        '"CHIME_VERIFIED"',
        "null",
    ],
)
def test_no_draft_for_other_shapes(summary: str) -> None:
    assert drafts(scan(doc_with_summary(summary))) == []


def test_no_draft_when_the_first_top_level_key_is_not_epistemic_summary() -> None:
    text = (
        '{"spoken_projection":{},"epistemic_summary":{"earcon_cue":"CHIME_VERIFIED"}}'
    )
    events = scan(text)
    assert drafts(events) == []
    assert [k for k, _ in fields(events)] == ["spoken_projection", "epistemic_summary"]


def test_no_draft_for_a_second_top_level_field_even_if_named_epistemic_summary() -> None:
    text = '{"csp_version":"1.0.0","epistemic_summary":{"earcon_cue":"CHIME_VERIFIED"}}'
    assert drafts(scan(text)) == []


def test_no_draft_for_a_differently_named_first_key_with_cue_shape() -> None:
    text = '{"summary":{"earcon_cue":"CHIME_VERIFIED"}}'
    assert drafts(scan(text)) == []


def test_invalid_cue_still_yields_the_field_complete_for_later_validation() -> None:
    events = scan(doc_with_summary('{"earcon_cue":"LOUD_NOISE"}'))
    assert fields(events)[0] == ("epistemic_summary", '{"earcon_cue":"LOUD_NOISE"}')


def test_chunking_does_not_change_draft_presence_or_value() -> None:
    for summary in ('{"earcon_cue":"TONE_SPECULATIVE","dominant_derivation":"SPECULATIVE_EXTRAPOLATION"}', '{"dominant_derivation":"X","earcon_cue":"TONE_SPECULATIVE"}'):
        text = doc_with_summary(summary)
        assert drafts(scan(text, list(text))) == drafts(scan(text))


# ------------------------------------------------------------- errors


def error_reason(events: list[ScanEvent]) -> str | None:
    errors = [e for e in events if e.kind == "SCAN_ERROR"]
    assert len(errors) <= 1
    return errors[0].raw if errors else None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "{",
        '{"a"',
        '{"a":',
        '{"a":1',
        '{"a":1,',
        '{"a":"unterminated',
        '{"a":[1,2',
        '{"a":{"b":1}',
        "```json\n",
        "```json\n{",
        "plain prose without a brace",
    ],
)
def test_incomplete_input_errors_on_finish(text: str) -> None:
    events = scan(text)
    assert events[-1].kind == "SCAN_ERROR"
    assert "DOCUMENT_COMPLETE" not in kinds(events)


def test_incomplete_error_reason() -> None:
    assert error_reason(scan('{"a":1,')) == "incomplete document"


def test_truncated_document_keeps_events_for_completed_fields() -> None:
    text = compact(make_doc())
    cut = text.index('"csp_version"') + 5
    events = scan(text[:cut])
    assert [k for k, _ in fields(events)] == ["epistemic_summary", "spoken_projection"]
    assert events[-1].kind == "SCAN_ERROR"


def test_prose_before_the_object_is_an_error() -> None:
    events = scan('Sure! Here is the JSON: {"a":1}')
    assert error_reason(events) == "text before the JSON object"
    assert fields(events) == []


def test_wrong_fence_label_before_the_object_is_an_error() -> None:
    assert error_reason(scan('```python\n{"a":1}\n```')) == "text before the JSON object"


def test_bare_fence_without_json_label_is_an_error() -> None:
    assert error_reason(scan('```\n{"a":1}\n```')) == "text before the JSON object"


def test_text_after_the_object_is_an_error() -> None:
    events = scan('{"a":1} and then some more')
    assert error_reason(events) == "text after the JSON object"
    assert fields(events) == [("a", "1")]  # events before the error are kept
    assert "DOCUMENT_COMPLETE" in kinds(events)


def test_a_second_object_after_the_first_is_an_error() -> None:
    assert error_reason(scan('{"a":1}{"b":2}')) == "text after the JSON object"


def test_closing_fence_followed_by_text_is_an_error() -> None:
    assert error_reason(scan('```json\n{"a":1}\n```\ntrailing')) == "text after the JSON object"


def test_comma_after_the_object_is_an_error() -> None:
    assert error_reason(scan('{"a":1},')) == "text after the JSON object"


def test_mismatched_brackets() -> None:
    assert error_reason(scan('{"a":[1,2}')) == "mismatched bracket"
    assert error_reason(scan('{"a":{"b":[}}')) == "mismatched bracket"


def test_missing_value() -> None:
    assert error_reason(scan('{"a":}')) == "missing value"
    assert error_reason(scan('{"a":1,"b":}')) == "missing value"
    assert error_reason(scan('{"a": ,"b":1}')) == "missing value"


@pytest.mark.parametrize(
    "text",
    [
        "{a:1}",  # unquoted key
        "{'a':1}",  # single quotes
        '{"a" 1}',  # missing colon
        '{"a":1,}',  # trailing comma
        '{"a":1,,"b":2}',
        '{,"a":1}',
        '{"a"}',
        '{1:2}',
    ],
)
def test_malformed_structure_is_an_error(text: str) -> None:
    events = scan(text)
    assert "SCAN_ERROR" in kinds(events)
    assert "DOCUMENT_COMPLETE" not in kinds(events)


@pytest.mark.parametrize("text,raw", [('{"a"::1}', ":1"), ('{"a":1 "b":2}', '1 "b":2'), ('{"a":tru e}', "tru e")])
def test_invalid_value_text_is_passed_through_and_caught_by_field_validation(text: str, raw: str) -> None:
    # The scanner tracks structure only; the value text itself is validated by validate_field.
    events = scan(text)
    assert fields(events) == [("a", raw)]
    failure = validate_field("csp_version", raw)
    assert failure is not None and failure.step == 1


def test_unexpected_character_reason() -> None:
    assert error_reason(scan("{a:1}")) == "unexpected character"


def test_invalid_escape_in_key() -> None:
    assert error_reason(scan('{"\\x":1}')) == "invalid key"


def test_top_level_array_is_an_error() -> None:
    assert "SCAN_ERROR" in kinds(scan("[1,2,3]"))


def test_scanner_ignores_input_after_an_error() -> None:
    scanner = CspStreamScanner()
    assert kinds(scanner.feed("oops {")) == ["SCAN_ERROR"]
    assert scanner.feed('{"a":1}') == []
    assert scanner.feed("more") == []
    assert scanner.finish() == []


def test_only_one_error_is_ever_reported() -> None:
    events = scan('{"a":[1}' + "}}}}" + "garbage")
    assert kinds(events).count("SCAN_ERROR") == 1


def test_error_inside_one_chunk_stops_events_for_the_rest_of_that_chunk() -> None:
    events = scan('{"a":1,x:2,"c":3}')
    assert fields(events) == [("a", "1")]
    assert kinds(events) == ["FIELD_COMPLETE", "SCAN_ERROR"]


def test_finish_after_complete_document_returns_nothing() -> None:
    scanner = CspStreamScanner()
    scanner.feed(compact(make_doc()))
    assert scanner.finish() == []


def test_finish_after_complete_document_with_fence_returns_nothing() -> None:
    scanner = CspStreamScanner()
    scanner.feed("```json\n" + compact(make_doc()) + "\n```\n")
    assert scanner.finish() == []


def test_finish_twice_does_not_repeat_the_error() -> None:
    scanner = CspStreamScanner()
    scanner.feed("{")
    assert kinds(scanner.finish()) == ["SCAN_ERROR"]
    assert scanner.finish() == []


def test_errors_are_chunking_invariant() -> None:
    for text in ('{"a":[1,2}', "{a:1}", '{"a":1} x', "hello {", '{"a":'):
        assert kinds(scan(text, list(text))) == kinds(scan(text)), text


# --------------------------------------------- integration with validate_field


def test_every_completed_field_validates_against_the_schema() -> None:
    for key, raw in fields(scan(compact(make_full_doc()))):
        assert key is not None and raw is not None
        assert validate_field(key, raw) is None, key


def test_bad_field_is_flagged_by_validate_field_once_scanned() -> None:
    doc = make_doc()
    doc["epistemic_summary"]["dominant_derivation"] = "GUESSWORK"
    results = {k: validate_field(k, r) for k, r in fields(scan(compact(doc)))}  # type: ignore[arg-type]
    assert results["epistemic_summary"] is not None
    assert results["spoken_projection"] is None


def test_reassembling_scanned_fields_gives_back_the_document() -> None:
    doc = make_full_doc()
    members = ",".join(f'{json.dumps(k)}:{r}' for k, r in fields(scan(json.dumps(doc, indent=1))))  # type: ignore[arg-type,misc]
    assert json.loads("{" + members + "}") == doc


def test_stream_of_a_document_with_tricky_strings_reassembles() -> None:
    doc = make_doc()
    doc["audit_claims"][0]["statement"] = 'He said "stop", then {left} [right] \\ and \u00e9 \n newline'
    text = compact(doc)
    members = ",".join(f"{json.dumps(k)}:{r}" for k, r in fields(scan(text, list(text))))  # type: ignore[misc]
    assert json.loads("{" + members + "}") == doc
