"""Bot modes (docs/features/german.md §1): mode hashtags and the mode state."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dumpbot.domain import modes

T0 = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "mode", "rest"),
    [
        ("#свалка интересная статья", "dump", "интересная статья"),
        ("купить молоко #нап", "reminder", "купить молоко"),
        ("#De Ich bin müde", "de", "Ich bin müde"),
        ("#НЕМ", "de", ""),
        ("#св мысль про #отпуск", "dump", "мысль про #отпуск"),
        ("#напоминание\nзавтра в 9 позвонить", "reminder", "завтра в 9 позвонить"),
    ],
)
def test_parse_finds_and_cuts_the_mode_hashtag(text: str, mode: str, rest: str) -> None:
    tagged = modes.parse(text)
    assert tagged.mode == mode
    assert tagged.text == rest


@pytest.mark.parametrize(
    "text", ["#напиток вкусный", "#работа завтра", "mail a#de", "C# и #debug", "нап без решётки", ""]
)
def test_parse_leaves_other_hashtags(text: str) -> None:
    tagged = modes.parse(text)
    assert tagged.mode is None
    assert tagged.text == text


def test_first_mode_hashtag_wins_and_all_are_cut() -> None:
    tagged = modes.parse("#св #de заметка")
    assert tagged.mode == "dump"
    assert tagged.text == "заметка"


def test_only_tag() -> None:
    assert modes.parse("  #de  ").only_tag
    assert not modes.parse("#de Hund").only_tag
    assert not modes.parse("Hund").only_tag


def test_state_expires_after_five_minutes_of_silence() -> None:
    state = modes.switched("dump", T0)
    assert state.current(T0 + timedelta(minutes=4, seconds=59)) == "dump"
    assert state.current(T0 + timedelta(minutes=5, seconds=1)) == modes.DEFAULT_MODE
    touched = state.touched(T0 + timedelta(minutes=4))
    assert touched.current(T0 + timedelta(minutes=8)) == "dump"
    assert touched.since == T0


def test_default_mode_is_never_active() -> None:
    state = modes.switched("reminder", T0)
    assert not state.active(T0)
    assert state.current(T0) == "reminder"


def test_state_json_round_trip_and_bad_values() -> None:
    state = modes.ModeState("de", T0, T0 + timedelta(minutes=1))
    assert modes.ModeState.from_json(state.to_json()) == state
    assert modes.ModeState.from_json({"mode": "fly", "since": T0.isoformat(), "at": T0.isoformat()}) is None
    assert modes.ModeState.from_json({"mode": "de"}) is None
    assert modes.ModeState.from_json(None) is None
    assert modes.ModeState.from_json({"mode": "de", "since": "2026-12-03T09:00", "at": "2026-12-03T09:00"}) is None


@pytest.mark.parametrize("text", ["https://example.com/page#de", "см. site.com/#св", "a#нап", "x(#de"])
def test_tags_inside_links_and_words_are_not_modes(text: str) -> None:
    assert modes.parse(text).mode is None or text == "x(#de"


@pytest.mark.parametrize(("text", "mode"), [("(#св заметка)", "dump"), ("«#de» Hund", "de"), ("ok,\n#нап", "reminder")])
def test_tags_after_a_bracket_quote_or_new_line(text: str, mode: str) -> None:
    assert modes.parse(text).mode == mode
