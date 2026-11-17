"""dates.explicit_date: an explicit calendar date read from a time phrase (text first, docs/architecture.md §4.1)."""

from __future__ import annotations

import pytest

from dumpbot.domain.dates import ExplicitDate, clock_reading, explicit_date, named_weekday

DEC17 = ExplicitDate(None, 12, 17)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("17 декабря", DEC17),
        ("17-го декабря", DEC17),
        ("на 17 декабря", DEC17),
        ("17 дек", DEC17),
        ("17 дек.", DEC17),
        ("17 Декабря", DEC17),
        ("17.12", DEC17),
        ("на 17.12", DEC17),
        ("17/12", DEC17),
        ("17.12.2026", ExplicitDate(2026, 12, 17)),
        ("17.12.26", ExplicitDate(2026, 12, 17)),
        ("17 декабря 2027", ExplicitDate(2027, 12, 17)),
        ("17 декабря 2027 г.", ExplicitDate(2027, 12, 17)),
        ("1 января", ExplicitDate(None, 1, 1)),
        ("05 мая", ExplicitDate(None, 5, 5)),
        ("December 17", DEC17),
        ("Dec 17th, 2027", ExplicitDate(2027, 12, 17)),
        ("17 Dec", DEC17),
        ("17th of December", DEC17),
        ("в четверг 17 декабря", DEC17),
        ("17 декабря в 15:00", DEC17),
        ("17 декабря 15:00", DEC17),
        ("17 декабря утром", DEC17),
        ("17.12 в 15:00", DEC17),
        ("до 17 декабря", DEC17),
        ("к 17 декабря", DEC17),
        ("за 2 дня до 17 декабря", DEC17),
        ("в 25.12", ExplicitDate(None, 12, 25)),  # 25 is no hour
        ("29 февраля", ExplicitDate(None, 2, 29)),  # the resolver finds the year that has it
        ("8 мар", ExplicitDate(None, 3, 8)),
        ("1 мар.", ExplicitDate(None, 3, 1)),
        ("17/12 вечером", DEC17),  # a slash is no clock time
    ],
)
def test_explicit_dates(text: str, expected: ExplicitDate) -> None:
    assert explicit_date(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "в 17.30",  # times
        "9.30",
        "в 17.12",  # after "в" an hour.minute is a time
        "к 10.12",
        "17.12 вечера",
        "через 1.05 часа",  # amounts
        "1.5",
        "через 17 дней",
        "17-го",  # no month
        "в декабре",  # a month alone is a span
        "с 10 по 17 декабря",  # ranges and several dates
        "10-17 декабря",
        "17.12 и 20.12",
        "17 декабря и 18 декабря",
        "после 17 декабря",
        "31 ноября",  # impossible
        "30.02",
        "17 марок",
        "в мае 2 раза",
        "2026-12-17",
        "завтра 9.10",  # a dotted pair next to a day or a time of day is its clock time
        "утром 9.05",
        "в пятницу 8.10",
        "сегодня 12.12",
        "в четверг 17.12",
        "через 1/2 часа",  # fractions, not 1 February
        "1/2 стакана",
        "3/4",
        "накануне 17 декабря",  # the day before, not that date
        "в выходные перед 17 декабря",
        "the day before December 17",
    ],
)
def test_not_an_explicit_date(text: str | None) -> None:
    assert explicit_date(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("к 17.12", DEC17),  # the caller has other evidence of a date (the model's "d17")
        ("до 17.12", DEC17),
        ("завтра 9.10", ExplicitDate(None, 10, 9)),
        ("через 1/2 часа", None),  # amounts stay amounts
        ("через 1.05 часа", None),
    ],
)
def test_lenient_reads_a_dotted_pair_a_time_word_does_not_follow(text: str, expected: ExplicitDate | None) -> None:
    assert explicit_date(text, lenient=True) == expected


@pytest.mark.parametrize(
    ("text", "clock"),
    [
        ("17.12", True),
        ("9.05", True),
        ("к 17.12", True),
        ("25.12", False),  # 25 is no hour
        ("17.12.2026", False),
        ("17/12", False),
        ("17 декабря", False),
        ("в 17:00", False),  # no date at all
    ],
)
def test_clock_reading(text: str, clock: bool) -> None:
    assert clock_reading(text) is clock


@pytest.mark.parametrize(
    ("text", "weekday"),
    [
        ("в пятницу 17 декабря", 4),
        ("четверг, 17.12", 3),
        ("в среду", 2),
        ("on Monday", 0),
        ("17 декабря", None),
        ("в пятницу или в субботу", None),
        ("по средам", None),
        ("среди дня", None),
    ],
)
def test_named_weekday(text: str, weekday: int | None) -> None:
    assert named_weekday(text) == weekday
