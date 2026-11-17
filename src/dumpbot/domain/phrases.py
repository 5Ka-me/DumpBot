"""A few phrases read by the code itself, not only by the AI (docs/features/iteration-4.md §2).

- **Stop phrases**: «больше не напоминай», «закрывай вообще», «хватит повторять», «останови повтор» (and close
  variants) about a repeating item mean "stop the repetition and close this time", about a one-off one just "done".
  ``stop_request`` finds one in a message; ``only_stop_request`` says the message is nothing but that (then the
  processor needs no AI at all to apply it to the item replied to).
- **Clock times** of a message (``clock_times``, ``named_times``): "в 9:00 и 18:00", "в 9 и в 18", "в 9 утра и 6
  вечера", "at 9 and 18". A repeating item that kept fewer of them than the message named says so on its card:
  «⚠️ понял только 09:00» (``lost_times``: one saved time stands for one named time; only a bare hour 1-12 — "в 8" —
  may have been saved in the other half of the day, 20:00; "8:00" or "8 утра" is 08:00 and nothing else).
- **Quick edits** (docs/analysis/usage-2026-11.md §3.2): a reply to a card or reminder that only moves, deletes or
  closes it ("отложи на полчаса", "на вечер", "завтра утром", "на субботу", "на 13:00", "на час" = 13:00, "на
  следующую неделю", "удали", "сделано") is read here, without the AI (``quick_edit``). Only whole messages count,
  so a reply that says anything more is left to the model. ``snooze_minutes``: a message that is nothing but a short
  delay ("через 5 минут", "это через 10 минут", "3 минуты").

Pure functions, no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import time
from typing import Any, Final

from dumpbot.domain.dates import explicit_date
from dumpbot.domain.fmt import fmt_time

__all__ = [
    "NamedTime",
    "QuickEdit",
    "clock_times",
    "lost_times",
    "named_times",
    "only_stop_request",
    "quick_edit",
    "snooze_minutes",
    "stop_request",
    "understood_only",
]

_STOP_RE: Final = re.compile(
    r"больше\s+не\s+(?:(?:надо|нужно)\s+)?(?:мне\s+)?(?:напомина|повторя|присыла|пиш)\w*"
    r"|не\s+(?:напомина|повторя)\w*\s+больше"
    r"|закр(?:ыва|о)\w*\s+(?:\w+\s+)?(?:вообще|совсем|насовсем|навсегда)"
    r"|хватит\s+(?:\w+\s+)?(?:повтор|напомина)\w*"
    r"|(?:останов|выключ|отключ|убер|убра|отмен|прекрат)\w*\s+(?:\w+\s+)?повтор\w*"
    r"|стоп\s+повтор\w*"
    r"|stop\s+(?:repeating|reminding)\w*|(?:don'?t|do\s+not)\s+remind\s+(?:me\s+)?(?:again|anymore|any\s+more)",
    re.IGNORECASE,
)
# Words that may come with a stop phrase without asking for anything else ("всё, больше не напоминай об этом").
_FILLER: Final = frozenset(
    {
        "а",
        "и",
        "ну",
        "все",
        "уже",
        "да",
        "ок",
        "окей",
        "ok",
        "okay",
        "please",
        "пожалуйста",
        "плиз",
        "спасибо",
        "давай",
        "тогда",
        "теперь",
        "просто",
        "лучше",
        "вообще",
        "совсем",
        "это",
        "этот",
        "эту",
        "этого",
        "эти",
        "этом",
        "том",
        "его",
        "ее",
        "их",
        "мне",
        "меня",
        "об",
        "обо",
        "о",
        "про",
        "по",
        "ему",
        "ей",
        "напоминание",
        "напоминания",
        "напоминаний",
        "задачу",
        "задача",
        "дело",
        "повтор",
        "повторы",
        "him",
        "it",
        "this",
        "me",
        "about",
    }
)
_WORD_RE: Final = re.compile(r"[a-zа-я0-9']+")

# "9:00", "18:30", "9.30", a bare hour "9" (with "утра", "вечера", "часов" after it).
_TIME_RE: Final = re.compile(
    r"(?<![\w:.,])(?P<h>[01]?\d|2[0-3])(?:(?P<sep>[:.])(?P<m>[0-5]\d))?(?![\d:])"
    r"(?P<post>\s*(?:утра|утром|дня|днем|вечера|вечером|ночи|часов|часа|час|ч|am|pm|a\.m\.|p\.m\.))?",
    re.IGNORECASE,
)
# A bare hour counts after "в" / "во" / "at"…
_LEAD_RE: Final = re.compile(r"(?:^|[\s(])(?:в|во|at)\s+$", re.IGNORECASE)
# …or right after another time: "в 9 и 18", "в 9, 13 и в 18", "at 9 and 18".
_JOIN_RE: Final = re.compile(r"\s*(?:,|и|and)?\s*(?:в|во|at)?\s*", re.IGNORECASE)
# A bare number followed by one of these is an amount, a date or a place, not a time ("в 2 раза", "и 3 таблетки",
# "9 мая", "в 5 кабинете", "в 3 корпусе", "в 3 круга"); "1С" right after it is the accounting software ("сдать отчёт
# в 1С"), while "в 9 с Олегом" is a time.
_NOT_TIME_RE: Final = re.compile(
    r"[сc]\b"
    r"|\s*(?:-?го\b|-?е\b|числ|раз\b|раза|таблет|капсул|капел|шт|минут|мин\b|сек|дн|день|дня|недел|месяц|год|лет\b"
    r"|янв|фев|мар|апр|мая|май|июн|июл|авг|сен|окт|ноя|дек|%|руб|р\b|\$|€|кг|км|мл|л\b|г\b|стакан|человек|чел\b"
    r"|пункт|страниц|стр\b|литр|ложк|kg|km|times|min|day|week|month|year|pills?|tablets?"
    r"|кабинет|каб\b|корпус|зал(?:а|е|ах|ов)?\b|этаж|подъезд|класс(?:а|е|ах)?\b|аудитори|комнат|кв\b"
    r"|круг(?:а|е|ов)?\b|сло(?:й|я|е|ев|ях)\b|подход(?:а|ов)?\b|ряд(?:а|у|ах|ов)?\b|раунд|сет(?:а|ов)?\b"
    r"|room|floor|building|rounds?\b|sets?\b)",
    re.IGNORECASE,
)
# The end of a range is not a time of its own: "с 9:00 до 18:00", "9:00-18:00".
_RANGE_END_RE: Final = re.compile(r"(?:\bдо|\bпо|\bto|\btill|\buntil|[-–—])\s*$", re.IGNORECASE)
_PM_WORDS: Final = ("вечера", "вечером", "дня", "днем", "pm", "p.m.")
_HALF_OF_DAY_WORDS: Final = ("утра", "утром", "ночи", "am", "a.m.", *_PM_WORDS)


@dataclass(frozen=True)
class NamedTime:
    """A clock time a message names. ``either_half``: a bare hour 1-12 ("в 8", "в 8 часов") that may mean the other
    half of the day too (20:00); "8:00", "8 утра" and "20" mean just that."""

    at: time
    either_half: bool = False


def stop_request(text: str | None) -> bool:
    """The message asks to stop a repetition (or to stop reminding at all): «больше не напоминай», «закрывай
    вообще», «хватит повторять», «останови повтор», "stop reminding me"…"""
    return bool(text) and _STOP_RE.search(_norm(text or "")) is not None


def only_stop_request(text: str | None) -> bool:
    """The message is a stop phrase and nothing more (filler words aside): «Закрывай вообще!», «всё, больше не
    напоминай об этом». A message that also says something else ("больше не напоминай, перенеси на пятницу") is
    left to the AI."""
    low = _norm(text or "")
    if not _STOP_RE.search(low):
        return False
    rest = _STOP_RE.sub(" ", low)
    return all(word in _FILLER for word in _WORD_RE.findall(rest))


def clock_times(text: str | None) -> list[time]:
    """The clock times a message names, in order, without repeats: "в 9:00 и 18:00" -> 09:00, 18:00; "в 9 утра и 6
    вечера" -> 09:00, 18:00; "в 9, 13 и 18". HH:MM always counts; a bare hour (or "9.30") only after "в" / "at", or
    right after another time ("и" / "," / "and" between); amounts, dates and places ("в 2 раза", "9 мая", "в 5
    кабинете", "в 1С") and the end of a range ("с 9:00 до 18:00", "9:00-18:00") do not. Hours 1-7 without "вечера"
    stay as they are (``named_times`` marks such a bare hour: ``lost_times`` lets it match either half of the day)."""
    return [named.at for named in named_times(text)]


def named_times(text: str | None) -> list[NamedTime]:
    """``clock_times`` with what each one may mean (``NamedTime.either_half``)."""
    if not text:
        return []
    low = _norm(text)
    out: list[NamedTime] = []
    last_end = -1
    for m in _TIME_RE.finditer(low):
        before = low[: m.start()]
        if _RANGE_END_RE.search(before):
            continue
        post = (m.group("post") or "").strip()
        if m.group("sep") != ":":
            lead = _LEAD_RE.search(before) is not None
            joined = last_end >= 0 and _JOIN_RE.fullmatch(low, last_end, m.start()) is not None
            if not (lead or (joined and m.group("sep") is None)):
                continue
            if not post and _NOT_TIME_RE.match(low, m.end()):
                continue
        hour, minute = int(m.group("h")), int(m.group("m") or 0)
        bare = m.group("m") is None and post not in _HALF_OF_DAY_WORDS and 1 <= hour <= 12
        if post in _PM_WORDS and hour < 12:
            hour += 12
        last_end = m.end()
        if (t := time(hour, minute)) not in (n.at for n in out):
            out.append(NamedTime(t, either_half=bare))
    return out


def lost_times(named: Sequence[NamedTime | time], saved: Iterable[time]) -> list[time]:
    """The times of ``named`` (``named_times`` of a message) that ``saved`` does not keep. Each saved time stands for
    one named time (a single 08:00 is not both "8:00" and "20:00"): the same time first, then — only for a bare hour
    ("в 6", ``either_half``) — the same time on a 12-hour dial, since "в 6" may well have been saved as 18:00. A plain
    ``time`` in ``named`` is taken as a bare hour when its hour is 1-12."""
    wanted = [n if isinstance(n, NamedTime) else NamedTime(n, either_half=1 <= n.hour <= 12) for n in named]
    left = list(saved)
    pending: list[NamedTime] = []
    for n in wanted:
        if n.at in left:
            left.remove(n.at)
        else:
            pending.append(n)
    lost: list[time] = []
    for n in pending:
        dial = (n.at.hour % 12, n.at.minute)
        match = next((t for t in left if (t.hour % 12, t.minute) == dial), None) if n.either_half else None
        if match is None:
            lost.append(n.at)
        else:
            left.remove(match)
    return lost


def understood_only(times: Sequence[time]) -> str:
    """The card warning of a series that kept fewer times than the message named: "понял только 09:00" ("09:00 и
    13:00", "08:00, 13:00 и 18:00")."""
    words = [fmt_time(t) for t in times]
    listed = words[0] if len(words) == 1 else f"{', '.join(words[:-1])} и {words[-1]}"
    return f"понял только {listed}"


# --- quick edits ------------------------------------------------------------------------------------------------

_NUM_WORDS: Final[dict[str, int]] = {
    "одну": 1,
    "одна": 1,
    "один": 1,
    "пару": 2,
    "две": 2,
    "два": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "десять": 10,
    "пятнадцать": 15,
    "двадцать": 20,
    "тридцать": 30,
    "сорок пять": 45,
    "сорок": 40,
}
_NUM: Final = r"(?:\d{1,3}|" + "|".join(_NUM_WORDS) + ")"
_MIN_UNIT: Final = r"(?:минут[уы]?|мин|м)"
_HOUR_UNIT: Final = r"(?:час(?:а|ов)?|ч)"
# A delay: "10 минут", "2 часа", "1 час 30 минут", "полчаса", "пол часа", "полтора часа", "четверть часа"; a lone "час"
# only after "через" ("на час" is 13:00).
_DURATION_RE: Final = re.compile(
    rf"(?:(?P<prep>через|на)\s+)?(?:"
    rf"(?P<h>{_NUM})\s*{_HOUR_UNIT}(?:\s+(?:и\s+)?(?P<hm>{_NUM})\s*{_MIN_UNIT})?"
    rf"|(?P<m>{_NUM})\s*{_MIN_UNIT}"
    r"|(?P<half>пол\s*-?\s*часа|полчаса)"
    r"|(?P<oneh>полтора\s+часа)"
    r"|(?P<quarter>четверть\s+часа)"
    r"|(?P<hour>час))"
)
_WEEKDAYS: Final[dict[str, str]] = {
    "понедельник": "MO",
    "вторник": "TU",
    "среду": "WE",
    "среда": "WE",
    "четверг": "TH",
    "пятницу": "FR",
    "пятница": "FR",
    "субботу": "SA",
    "суббота": "SA",
    "воскресенье": "SU",
}
_DAY_RE: Final = re.compile(
    r"(?:на\s+)?(?P<rel>сегодня|завтра|послезавтра)\b"
    rf"|(?:на|в|во)\s+(?P<wd>{'|'.join(_WEEKDAYS)})\b"
    r"|на\s+(?P<wkend>выходные)\b"
)
# Times of day by name -> the ``Prefs`` slot, and the half of the day a bare hour said with them is in.
_SLOT_WORDS: Final[dict[str, tuple[str, str]]] = {
    "утром": ("morning", "am"),
    "с утра": ("morning", "am"),
    "на утро": ("morning", "am"),
    "в обед": ("lunch", "pm"),
    "на обед": ("lunch", "pm"),
    "днем": ("afternoon", "pm"),
    "после обеда": ("afternoon", "pm"),
    "вечером": ("evening", "pm"),
    "на вечер": ("evening", "pm"),
    "после работы": ("after_work", "pm"),
    "ночью": ("night", "night"),
    "на ночь": ("night", "night"),
}
_SLOT_RE: Final = re.compile("|".join(sorted(_SLOT_WORDS, key=len, reverse=True)))
# A calendar date first ("17 декабря", "на 17-го декабря", "в четверг 17 декабря", "25.12", "17.12.2026"), read by
# ``dates.explicit_date``; a time of day may follow ("17 декабря в 15:00", "17.12.2026 утром").
_DATE_LEAD_RE: Final = re.compile(
    rf"(?:на\s+)?(?:(?:в|во)\s+(?:{'|'.join(_WEEKDAYS)})\s+)?"
    r"(?P<date>\d{1,2}(?:\s*-?\s*го)?\s+[а-яa-z]+(?:\s+20\d{2})?|\d{1,2}\.\d{2}(?:\.\d{2}|\.\d{4})?)(?=\s|$)"
)
# A dotted pair without a year that is a clock time as well ("9.05", "10.10", "17.12": 09:05? 9 May?): no date here,
# the AI reads it (as before dates were read); "25.12" (25 is no hour) and "17.12.2026" are dates.
_CLOCK_PAIR_RE: Final = re.compile(r"(?:[01]?\d|2[0-3])\.\d{2}")
_CLOCK_RE: Final = re.compile(
    r"(?:(?P<prep>на|в|во|к)\s+)?(?:(?P<one>час)|(?P<h>[01]?\d|2[0-3])(?:(?P<sep>[:.])(?P<mm>[0-5]\d))?"
    r"(?:\s*(?P<part>утра|вечера|дня|ночи))?)"
)
_PERIOD_RE: Final = re.compile(
    r"(?:на\s+)?(?:следующ(?:ую|ей|ий)|след)\s+(?P<w>недел[юеи]|месяц)|(?:в|на)\s+следующем\s+месяце"
)
_DELETE_RE: Final = re.compile(r"удали(?:ть|те)?|удаляй")
_DONE_RE: Final = re.compile(r"выполнено|сделано|сделал[аи]?|готово|закрой|закрыть|закрывай|done")
# Words around the change itself: "отложи", "давай", "ну", "это", "пожалуйста"…
_LEAD_WORDS: Final = frozenset(
    {
        "давай",
        "ну",
        "ок",
        "окей",
        "ok",
        "тогда",
        "лучше",
        "пожалуйста",
        "это",
        "его",
        "ее",
        "мне",
        "все",
        "уже",
        "да",
        "отложи",
        "отложить",
        "отложим",
        "перенеси",
        "перенести",
        "перенесем",
        "передвинь",
        "сдвинь",
        "напомни",
        "напомнить",
        "поставь",
        "переставь",
    }
)
# Lead words that shift the item by a delay: "отложи на час" is +60 min, not 13:00 (a bare "на час" is 13:00).
_SHIFT_WORDS: Final = frozenset({"отложи", "отложить", "отложим", "сдвинь", "передвинь"})
# ... and the ones that may mean either: "перенеси на час" (+1 h or 13:00?) is left to the AI.
_MOVE_WORDS: Final = frozenset({"перенеси", "перенести", "перенесем"})
_TAIL_WORDS: Final = frozenset({"пожалуйста", "плиз", "спасибо"})
_MAX_DELAY: Final = 7 * 24 * 60
_HALVES: Final[dict[str, str]] = {"утра": "am", "вечера": "pm", "дня": "pm", "ночи": "night"}


@dataclass(frozen=True)
class QuickEdit:
    """A reply read without the AI: ``action`` as in ``EditPatch`` ("update", "delete", "done") and, for "update",
    ``when`` as the fields of a ``When`` (``text``, ``day``, ``time``, ``in_min``, ``period``)."""

    action: str
    when: dict[str, Any] | None = None


def quick_edit(text: str | None) -> QuickEdit | None:
    """A reply that only moves, deletes or closes the item, read without the AI; None for anything else (the AI
    reads it as before). The whole message must be one of these (punctuation, case and words like "отложи",
    "давай", "пожалуйста" aside):

    - a delay: "через 10 минут", "на полчаса", "полтора часа", "через час" -> ``in_min``;
    - a time of day: "на вечер", "утром", "в обед" -> the slot; "на 13:00", "в 15:30", "в 17", "в 9 утра", "на час" /
      "в час" (13:00) -> HH:MM. A bare hour 1-7 is PM ("в 3" -> 15:00, as the prompt reads it); a bare 8-12 is left
      to the AI (it asks), and so is "на 15" (minutes?);
    - a day, alone or with one of those times: "завтра", "завтра утром", "на субботу", "во вторник в 18:00",
      "на выходные";
    - a calendar date, alone or with one of those times: "17 декабря", "на 17-го декабря", "в четверг 17 декабря",
      "25.12", "17.12.2026", "17 декабря в 15:00" -> ``day`` MM-DD / YYYY-MM-DD (``dates.explicit_date``); a dotted
      pair without a year that is a clock time too ("17.12", "на 10.10", "9.05": 09:05 or 9 May?) is for the AI;
    - "на следующую неделю" / "на следующий месяц" -> ``period``;
    - "удали" -> delete; "выполнено", "сделано", "готово", "закрой" -> done.
    """
    words, verb = _core_and_verb(text)
    if not words:
        return None
    if _DELETE_RE.fullmatch(words):
        return QuickEdit("delete")
    if _DONE_RE.fullmatch(words):
        return QuickEdit("done")
    when = _quick_when(words, verb=verb)
    return QuickEdit("update", when) if when is not None else None


def snooze_minutes(text: str | None) -> int | None:
    """Minutes of a message that is nothing but a delay: "через 5 минут", "это через 10 минут", "3 минуты",
    "отложи на полчаса", "через час", "отложи на час"; None otherwise (also for a bare "на час": that is 13:00)."""
    words, verb = _core_and_verb(text)
    return _delay(words, verb=verb) if words else None


def _core(text: str | None) -> str:
    """The message without punctuation, case, "ё" and the words around the change itself."""
    return _core_and_verb(text)[0]


def _core_and_verb(text: str | None) -> tuple[str, str | None]:
    """``_core`` and the last verb stripped with the lead words ("отложи", "перенеси"), if any."""
    low = re.sub(r"[^\w:.\s-]", " ", _norm(text or ""))
    low = re.sub(r"(?<!\d)[.:]|[.:](?!\d)", " ", low)  # a dot / colon outside a clock time
    low = re.sub(r"(?<![а-я])-|-(?![а-я])", " ", low)
    words = low.split()
    verb: str | None = None
    while words and words[0] in _LEAD_WORDS:
        word = words.pop(0)
        if word in _SHIFT_WORDS or word in _MOVE_WORDS:
            verb = word
    while words and words[-1] in _TAIL_WORDS:
        words.pop()
    return " ".join(words), verb


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _NUM_WORDS[" ".join(word.split())]


def _delay(words: str, *, verb: str | None = None) -> int | None:
    """Minutes of a delay; a lone "час" only after "через" or after a shift verb ("отложи на час")."""
    m = _DURATION_RE.fullmatch(words)
    if m is None or (m["hour"] and m["prep"] != "через" and not (m["prep"] == "на" and verb in _SHIFT_WORDS)):
        return None
    if m["h"]:
        minutes = _number(m["h"]) * 60 + (_number(m["hm"]) if m["hm"] else 0)
    elif m["m"]:
        minutes = _number(m["m"])
    else:
        minutes = 30 if m["half"] else 90 if m["oneh"] else 15 if m["quarter"] else 60
    return minutes if 0 < minutes <= _MAX_DELAY else None


def _quick_when(words: str, *, verb: str | None = None) -> dict[str, Any] | None:
    text = words[:80]
    if (minutes := _delay(words, verb=verb)) is not None:
        return {"text": text, "in_min": minutes}
    if verb in _MOVE_WORDS and re.fullmatch(r"на\s+час", words):  # "перенеси на час": +1 h or 13:00?
        return None
    if m := _PERIOD_RE.fullmatch(words):
        week = m["w"] is not None and m["w"].startswith("недел")
        return {"text": text, "period": "next_week" if week else "next_month"}
    when: dict[str, Any] = {"text": text}
    rest = words
    if (
        (m := _DATE_LEAD_RE.match(rest))
        and not _CLOCK_PAIR_RE.fullmatch(m["date"])
        and (found := explicit_date(re.sub(r"\s*-?\s*го\b", "-го", m["date"])))
    ):
        year, month, dom = found
        when["day"] = f"{year:04d}-{month:02d}-{dom:02d}" if year else f"{month:02d}-{dom:02d}"
        rest = rest[m.end() :].strip()
        if rest and (at := _time_of_day(rest)) is None:
            return None
        return when | ({"time": at} if rest else {})
    if m := _DAY_RE.match(rest):
        if m["rel"]:
            when["day"] = {"сегодня": "+0", "завтра": "+1", "послезавтра": "+2"}[m["rel"]]
        else:
            when["day"] = _WEEKDAYS[m["wd"]] if m["wd"] else "weekend"
        rest = rest[m.end() :].strip()
    if rest:
        at = _time_of_day(rest)
        if at is None:
            return None
        when["time"] = at
    elif when.get("day") in (None, "+0"):  # "сегодня" alone says nothing new
        return None
    return when


def _time_of_day(words: str) -> str | None:
    """A slot name or HH:MM for "вечером", "на 13:00", "утром в 8", "в 9 вечера", "в час"; None otherwise."""
    if m := _SLOT_RE.fullmatch(words):
        return _SLOT_WORDS[m.group()][0]
    half: str | None = None
    if (m := _SLOT_RE.match(words)) and words[m.end() :].startswith(" "):  # "утром в 8"
        half, words = _SLOT_WORDS[m.group()][1], words[m.end() :].strip()
    elif m := re.search(rf"\s({_SLOT_RE.pattern})$", words):  # "в 8 утром"
        half, words = _SLOT_WORDS[m.group(1)][1], words[: m.start()].strip()
    m = _CLOCK_RE.fullmatch(words)
    if m is None or (m["prep"] is None and half is None and m["mm"] is None and m["part"] is None):
        return None  # a bare number ("15") is not a time
    if m["one"]:  # "на час" / "в час": 13:00, a time, not a delay
        return "13:00" if m["prep"] in ("на", "в") and half in (None, "pm") else None
    hour, minute = int(m["h"]), int(m["mm"] or 0)
    if m["mm"] is None and m["prep"] == "на" and half is None and m["part"] is None:
        return None  # "на 15" may be minutes: left to the AI
    if m["mm"] is None and m["prep"] == "на" and m["part"] in ("дня", "ночи"):
        return None  # "на 3 дня" / "на 2 ночи": a number of days, not 15:00
    if m["sep"] == "." and 1 <= minute <= 12:
        return None  # "на 20.11" / "на 1.12" may be a date (day.month): left to the AI; "на 9.30" is a time
    if m["part"] is not None:
        half = _HALVES[m["part"]]
    hour_24 = _with_half(hour, half, clock=m["mm"] is not None)
    return f"{hour_24:02d}:{minute:02d}" if hour_24 is not None else None


def _with_half(hour: int, half: str | None, *, clock: bool) -> int | None:
    """The hour 0-23 of a written hour read with the half of the day said with it ("am" / "pm" / "night"); None when
    it stays ambiguous (a bare 8-12) or does not fit ("в 15 утра")."""
    if hour > 12 or hour == 0:
        return hour if half is None or half == ("night" if hour == 0 else "pm") else None
    if half == "am":
        return hour if hour < 12 else None
    if half == "pm":
        return hour + 12 if hour < 12 else 12
    if half == "night":
        return hour if hour <= 5 else hour + 12 if 9 <= hour <= 11 else 0 if hour == 12 else None
    if clock:
        return hour
    return hour + 12 if hour <= 7 else None  # bare: 1-7 are PM (as the prompt reads them), 8-12 ask


def _norm(text: str) -> str:
    return text.lower().replace("ё", "е")
