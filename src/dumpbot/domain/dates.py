"""Explicit calendar dates read from a time phrase by the code itself (docs/architecture.md §4.1, "text first").

The model describes time as a ``When`` and copies the phrase it read it from into ``When.text``. Its ``day`` for a
date with a month name is not reliable: "17 декабря" said on 17 November came back as ``d17`` (the 17th of *this*
month: today). ``explicit_date`` reads such a date from the phrase, and ``timeresolve`` lets it win over the model's
day (``timeresolve.text_date``).

Forms (case-insensitive, "ё" = "е"): "17 декабря", "17-го декабря", "на 17 декабря", "17 дек", "17 дек.",
"17 декабря 2027", "17 декабря 2027 г.", "в четверг 17 декабря", "17 декабря в 15:00", "17 декабря утром",
"December 17", "Dec 17th, 2027", "17 Dec", "17th of December", "17.12", "17.12.2026", "17.12.26", "17/12".

Rules (when unsure the answer is None and the model's own day stands):

- a day needs a month: "17-го", "через 17 дней" are not dates; a month alone ("в декабре") is a span, not a date;
- slashes are day/month ("17/12"; the owner writes Russian), never a time;
- a pair "D.MM" / "D/MM" without a year is a date when the month part is 01-12 and the day is valid, except where it
  reads as a clock time or an amount: the month part must have two digits ("1.5", "1/2" are numbers), no unit may
  follow it ("утра" / "вечера" / "дня" / "ночи" / "час" / "мин", "дней", "км", "hours"…: "через 1/2 часа"), and a
  dotted pair whose first part is an hour (0-23) is no date after "в" / "во" / "к" / "ко" / "с" / "со" / "до" / "по"
  / "через" / "at" / "by" / "from" / "until" / "till" / "in", nor in a phrase that also names a day or a time of
  day ("завтра 9.10", "в пятницу 8.10", "утром 9.05": 09:10, 08:10, 09:05). So "17.12", "на 17.12", "17/12", "в
  25.12" are dates; "в 17.12", "к 10.12", "завтра 9.05", "9.30" (30 is no month), "через 1.05 часа" are not
  (``lenient=True`` lifts the hour rules, for a caller with other evidence of a date: the model's own "d17"). With a
  year ("17.12.2026") it is always a date. ``clock_reading`` tells whether the date found is such a pair that also
  reads as a clock time ("17.12" -> 17:12, "9.05" -> 09:05);
- a range or more than one date ("с 10 по 17 декабря", "10-17 декабря", "17.12 и 20.12") and "после" / "накануне" /
  "перед" a date ("накануне 17 декабря": the day before, not that date) give None; "за 2 дня до 17 декабря" stays
  17 December (the stated time; "за 2 дня" is the lead);
- an impossible date ("31 ноября", "30.02") gives None; 29 February without a year is kept (the year that has it
  is the resolver's business).

Pure functions, no I/O.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Final, NamedTuple

__all__ = ["ExplicitDate", "clock_reading", "explicit_date", "named_weekday"]


class ExplicitDate(NamedTuple):
    """A date a phrase names: ``year`` None when it names none ("17 декабря")."""

    year: int | None
    month: int
    day: int


_RU_MONTHS: Final[tuple[str, ...]] = (
    r"январ[яе]|янв",
    r"феврал[яе]|февр?",
    r"марта?|марте|мар",
    r"апрел[яе]|апр",
    r"ма[яе]",
    r"июн[яе]|июн",
    r"июл[яе]|июл",
    r"августа?|августе|авг",
    r"сентябр[яе]|сент?",
    r"октябр[яе]|окт",
    r"ноябр[яе]|нояб?",
    r"декабр[яе]|дек",
)
_EN_MONTHS: Final[tuple[str, ...]] = (
    r"january|jan",
    r"february|feb",
    r"march|mar",
    r"april|apr",
    r"may",
    r"june|jun",
    r"july|jul",
    r"august|aug",
    r"september|sept?",
    r"october|oct",
    r"november|nov",
    r"december|dec",
)
_MONTH_GROUPS: Final = "|".join(
    f"(?P<m{i + 1}>{ru}|{en})" for i, (ru, en) in enumerate(zip(_RU_MONTHS, _EN_MONTHS, strict=True))
)
_MONTH: Final = rf"(?:{_MONTH_GROUPS})\.?(?![a-zа-я])"
_DAY: Final = r"(?P<d>0?[1-9]|[12]\d|3[01])"
_YEAR: Final = r"(?:,?\s*(?P<y>20\d{2})(?![\d:])(?:\s*(?:г\b\.?|года?\b))?)?"
# "17 декабря", "17-го декабря", "17th of December" (+ a year).
_DAY_MONTH_RE: Final = re.compile(
    rf"(?<![\w.,:/]){_DAY}(?:-?(?:го|е|ое)|st|nd|rd|th)?(?:\s+of)?\s*{_MONTH}{_YEAR}", re.IGNORECASE
)
# "December 17", "Dec 17th, 2027" (English only: "в мае 2 раза" is no date).
_EN_MONTH_GROUPS: Final = "|".join(f"(?P<m{i + 1}>{en})" for i, en in enumerate(_EN_MONTHS))
_MONTH_DAY_RE: Final = re.compile(
    rf"(?<![a-zа-я])(?:{_EN_MONTH_GROUPS})\.?\s*{_DAY}(?:st|nd|rd|th)?(?![\d:.]\d|\d){_YEAR}", re.IGNORECASE
)
# "17.12", "17.12.2026", "17.12.26", "17/12".
_NUMERIC_RE: Final = re.compile(
    r"(?<![\w.,:/])(?P<d>\d{1,2})(?P<sep>[./])(?P<m>\d{1,2})(?:(?P=sep)(?P<y>\d{4}|\d{2}))?(?![\d:]|[./]\d)"
)
# Before a dotted pair: it is a clock time ("в 17.12", "к 10.30") or an amount ("через 1.15").
_TIME_PREP_RE: Final = re.compile(
    r"(?:^|[\s(])(?:в|во|к|ко|с|со|до|по|через|at|by|from|until|till|in)\s+$", re.IGNORECASE
)
# After a dotted pair: it is a clock time ("17.12 вечера") or an amount ("1.05 часа", "2.10 км").
_TIME_WORD_RE: Final = re.compile(
    r"\s*(?:утра|вечера|дня|ночи|час|ч\b|мин|сек|дн(?:я|ей)\b|день|недел|мес|год|лет\b|раз|км|кг|л\b|руб|%"
    r"|am\b|pm\b|a\.m|p\.m|h\b|hours?\b|min|sec|days?\b|weeks?\b|months?\b|years?\b|km|kg)",
    re.IGNORECASE,
)
# Before a day: a range ("с 10 по 17 декабря", "10-17 декабря", "10 и 17 декабря") or "after" / "the day before" /
# "before" (not that date).
_RANGE_BEFORE_RE: Final = re.compile(
    r"(?:\d(?:-?го)?\s*(?:-|–|—|по|до|и|или|,|to|and|or|through)\s*|(?:после|after|накануне|перед|before)\s+)$",
    re.IGNORECASE,
)
# Weekdays by name (Monday = 0): "в четверг", "пятница", "on Friday".
_WEEKDAY_WORDS: Final[tuple[str, ...]] = (
    r"понедельник\w*|monday",
    r"вторник\w*|tuesday",
    r"сред[аеуы]|wednesday",
    r"четверг\w*|thursday",
    r"пятниц\w*|friday",
    r"суббот\w*|saturday",
    r"воскресень\w*|sunday",
)
_WEEKDAY_RE: Final = re.compile(
    r"(?<![a-zа-я])(?:" + "|".join(f"(?P<w{i}>{w})" for i, w in enumerate(_WEEKDAY_WORDS)) + r")(?![a-zа-я])",
    re.IGNORECASE,
)
# A day or a time of day named elsewhere in the phrase: then a dotted "H.MM" next to it is its clock time ("завтра
# 9.10", "утром 9.05").
_DAY_WORD_RE: Final = re.compile(
    r"(?<![a-zа-я])(?:сегодня|завтра|послезавтра|today|tomorrow|tonight|утром|с утра|вечером|дн[её]м|ночью|в обед"
    r"|morning|evening|afternoon)(?![a-zа-я])",
    re.IGNORECASE,
)
_LEAP_YEAR: Final = 2024


def explicit_date(text: str | None, *, lenient: bool = False) -> ExplicitDate | None:
    """The one explicit calendar date ``text`` names (see the module docstring for the forms and rules), else None.

    ``lenient``: a dotted "H.MM" after a time preposition or next to a day word counts as a date too ("к 17.12")."""
    found = _scan(text, lenient=lenient)
    return None if found is None else found[0]


def clock_reading(text: str | None) -> bool:
    """True when the date ``explicit_date`` (lenient) reads in ``text`` is a pair "H.MM" / "HH.MM" without a year whose
    first part is an hour (0-23): it also reads as a clock time ("17.12" -> 17:12, "9.05" -> 09:05)."""
    found = _scan(text, lenient=True)
    return found is not None and found[1]


def named_weekday(text: str | None) -> int | None:
    """The one weekday ``text`` names (Monday = 0): "в четверг 17 декабря" -> 3; None for none or several."""
    if not text:
        return None
    days = {next(i for i in range(7) if m.group(f"w{i}")) for m in _WEEKDAY_RE.finditer(text.lower())}
    return days.pop() if len(days) == 1 else None


def _scan(text: str | None, *, lenient: bool) -> tuple[ExplicitDate, bool] | None:
    """(the one date, whether it came only from a pair that also reads as a clock time) or None."""
    if not text:
        return None
    low = text.lower().replace("ё", "е")
    found: set[ExplicitDate] = set()
    clock = True
    for rx in (_DAY_MONTH_RE, _MONTH_DAY_RE):
        for m in rx.finditer(low):
            if _RANGE_BEFORE_RE.search(low[: m.start()]):
                return None
            month = next(i for i in range(1, 13) if m.group(f"m{i}"))
            found.add(_checked(m.group("y"), month, m.group("d")))
            clock = False
    for m in _NUMERIC_RE.finditer(low):
        day, month = int(m["d"]), int(m["m"])
        if not 1 <= month <= 12:
            continue
        hour = m["y"] is None and day <= 23
        if m["y"] is None and (len(m["m"]) != 2 or _TIME_WORD_RE.match(low, m.end())):
            continue  # "1.5", "1/2", "через 1.05 часа", "17.12 вечера": a number or a clock time
        if hour and m["sep"] == "." and not lenient and _clock_like(low, m):
            continue
        if _RANGE_BEFORE_RE.search(low[: m.start()]):
            return None
        found.add(_checked(m["y"], month, str(day)))
        clock = clock and hour and m["sep"] == "."
    if len(found) != 1:
        return None
    (result,) = found
    return None if result.day == 0 else (result, clock)


def _clock_like(low: str, m: re.Match[str]) -> bool:
    """A dotted "H.MM" that reads as a clock time: after a time preposition ("в 17.12"), or in a phrase that names a
    day or a time of day too ("завтра 9.10", "в пятницу 8.10", "утром 9.05")."""
    return (
        _TIME_PREP_RE.search(low[: m.start()]) is not None
        or _DAY_WORD_RE.search(low) is not None
        or _WEEKDAY_RE.search(low) is not None
    )


def _checked(year_s: str | None, month: int, day_s: str) -> ExplicitDate:
    """The date, or one with ``day`` 0 when it does not exist (so a bad date spoils the answer)."""
    year = None if year_s is None else int(year_s) + (2000 if len(year_s) == 2 else 0)
    day = int(day_s)
    try:
        date(year or _LEAP_YEAR, month, day)
    except ValueError:
        return ExplicitDate(year, month, 0)
    return ExplicitDate(year, month, day)
