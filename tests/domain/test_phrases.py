"""Phrases the code reads itself (docs/features/iteration-4.md §2): stop phrases and the clock times of a message."""

from __future__ import annotations

from datetime import time

import pytest

from dumpbot.domain.phrases import (
    NamedTime,
    QuickEdit,
    clock_times,
    lost_times,
    named_times,
    only_stop_request,
    quick_edit,
    snooze_minutes,
    stop_request,
    understood_only,
)

# --- stop phrases -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "больше не напоминай",
        "Больше не напоминать!",
        "больше не надо напоминать",
        "больше не повторяй",
        "не напоминай больше",
        "закрывай вообще",
        "Закрой это совсем",
        "закрывай насовсем",
        "хватит повторять",
        "хватит мне напоминать",
        "останови повтор",
        "отмени повторы",
        "выключи повторение",
        "стоп повтор",
        "stop reminding me",
        "don't remind me again",
    ],
)
def test_stop_phrases_are_found_and_alone(text: str):
    assert stop_request(text) is True
    assert only_stop_request(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "всё, больше не напоминай об этом",
        "Ну всё, закрывай вообще, спасибо",
        "хватит повторять это, пожалуйста",
    ],
)
def test_stop_phrase_with_filler_words_is_alone(text: str):
    assert only_stop_request(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "больше не напоминай, перенеси на пятницу",
        "отмени повторы таблеток",  # names what: the AI finds the item
        "хватит повторять, теперь по пятницам",
    ],
)
def test_stop_phrase_with_more_is_not_alone(text: str):
    assert stop_request(text) is True
    assert only_stop_request(text) is False


@pytest.mark.parametrize(
    "text",
    ["", None, "сделал", "готово", "перенеси на завтра", "напоминай каждый день", "повтори ещё раз", "закрой задачу"],
)
def test_not_a_stop(text: str | None):
    assert stop_request(text) is False
    assert only_stop_request(text) is False


# --- clock times --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "times"),
    [
        ("каждый день в 9:00 и 18:00", [time(9), time(18)]),
        ("в 9 и в 18 пить таблетки", [time(9), time(18)]),
        ("в 9 и 18", [time(9), time(18)]),
        ("в 9 утра и 6 вечера", [time(9), time(18)]),
        ("в 9, 13 и 18", [time(9), time(13), time(18)]),
        ("в 8:30 и 20:00", [time(8, 30), time(20)]),
        ("в 9.30 и 20:00", [time(9, 30), time(20)]),
        ("в 18 часов", [time(18)]),
        ("at 9 and 18", [time(9), time(18)]),
        ("в 9:00 и ещё раз в 9:00", [time(9)]),
        # amounts, dates, ranges and other numbers are not times
        ("каждый день в 9 пить 2 таблетки", [time(9)]),
        ("в 9 и 2 таблетки", [time(9)]),
        ("в 2 раза больше в 10", [time(10)]),
        ("9 мая в 10", [time(10)]),
        ("с 9:00 до 18:00", [time(9)]),
        ("9:00-18:00", [time(9)]),
        ("iPhone15 в 2026 году", []),
        ("1.10 в банк", []),
        ("", []),
        # places and the accounting software after "в": no times
        ("каждый вторник в 18:00 кружок в 5 кабинете", [time(18)]),
        ("по пятницам в 17:00 сдать отчёт в 1С", [time(17)]),
        ("в 10:00 пара в 3 корпусе", [time(10)]),
        ("в 9 тренировка в 2 зала, в 3 круга", [time(9)]),
        ("встреча в 9 с Олегом и в 18 с Машей", [time(9), time(18)]),  # "с" after a space is a time's company
    ],
)
def test_clock_times(text: str, times: list[time]):
    assert clock_times(text) == times


def test_lost_times_compares_on_a_twelve_hour_dial():
    assert lost_times([time(9), time(18)], [time(9)]) == [time(18)]
    assert lost_times([time(9), time(6)], [time(9), time(18)]) == []  # "в 6" saved as 18:00
    assert lost_times([time(9), time(18)], []) == [time(9), time(18)]


def test_named_times_know_a_bare_hour():
    assert named_times("в 8 и 20:00, в 7 утра, в 6 вечера, в 9.30, в 10 часов") == [
        NamedTime(time(8), either_half=True),
        NamedTime(time(20)),
        NamedTime(time(7)),
        NamedTime(time(18)),
        NamedTime(time(9, 30)),
        NamedTime(time(10), either_half=True),
    ]


def test_only_a_bare_hour_may_be_the_other_half_of_the_day():
    """ "8:00 и 20:00" kept as 08:00 lost 20:00 (the 12-hour dial would have hidden it); "в 6" kept as 18:00 did not."""
    assert lost_times(named_times("каждый день в 8:00 и 20:00"), [time(8)]) == [time(20)]
    assert lost_times(named_times("в 9 и в 6"), [time(9), time(18)]) == []


def test_one_kept_time_stands_for_one_named_time():
    assert lost_times(named_times("в 8 и в 20"), [time(8)]) == [time(20)]  # one 08:00 is not both
    assert lost_times(named_times("в 8 и в 20"), [time(8), time(20)]) == []


def test_understood_only():
    assert understood_only([time(9)]) == "понял только 09:00"
    assert understood_only([time(9), time(13)]) == "понял только 09:00 и 13:00"
    assert understood_only([time(8), time(13), time(18)]) == "понял только 08:00, 13:00 и 18:00"


# --- quick edits (docs/analysis/usage-2026-11.md §3.2) ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "when"),
    [
        ("Отложи на пол часа", {"in_min": 30}),
        ("Через 10 минут", {"in_min": 10}),
        ("через 5 мин.", {"in_min": 5}),
        ("на полчаса", {"in_min": 30}),
        ("перенеси на 2 часа", {"in_min": 120}),
        ("через час", {"in_min": 60}),
        ("через полтора часа", {"in_min": 90}),
        ("через 1 час 30 минут", {"in_min": 90}),
        ("через двадцать минут", {"in_min": 20}),
        ("На вечер", {"time": "evening"}),
        ("на утро", {"time": "morning"}),
        ("в обед", {"time": "lunch"}),
        ("на ночь", {"time": "night"}),
        ("Завтра утром", {"day": "+1", "time": "morning"}),
        ("завтра вечером", {"day": "+1", "time": "evening"}),
        ("на завтра", {"day": "+1"}),
        ("послезавтра", {"day": "+2"}),
        ("На субботу", {"day": "SA"}),
        ("в пятницу вечером", {"day": "FR", "time": "evening"}),
        ("во вторник в 18:00", {"day": "TU", "time": "18:00"}),
        ("на выходные", {"day": "weekend"}),
        ("На 13:00", {"time": "13:00"}),
        ("в 15:30", {"time": "15:30"}),
        ("на 9.30", {"time": "09:30"}),
        ("в 17", {"time": "17:00"}),
        ("в 3", {"time": "15:00"}),  # 1-7 are PM, as the prompt reads them
        ("в 9 утра", {"time": "09:00"}),
        ("завтра в 9 вечера", {"day": "+1", "time": "21:00"}),
        ("утром в 8", {"time": "08:00"}),
        ("на час", {"time": "13:00"}),  # a time, not a delay
        ("Отложи на час", {"in_min": 60}),  # ... but a delay after "отложи" / "сдвинь"
        ("сдвинь на час", {"in_min": 60}),
        ("отложи на 1 час", {"in_min": 60}),
        ("в 17.45", {"time": "17:45"}),  # minutes over 12: no date
        ("в 3 дня", {"time": "15:00"}),
        ("в час", {"time": "13:00"}),
        ("Сегодня на час", {"day": "+0", "time": "13:00"}),
        ("на следующую неделю", {"period": "next_week"}),
        ("давай на следующей неделе", {"period": "next_week"}),
        ("на следующий месяц", {"period": "next_month"}),
    ],
)
def test_quick_edit_moves(text, when):
    edit = quick_edit(text)
    assert edit is not None and edit.action == "update"
    assert {k: v for k, v in edit.when.items() if k != "text"} == when


@pytest.mark.parametrize(
    ("text", "action"),
    [("удали", "delete"), ("Удалить!", "delete"), ("выполнено", "done"), ("Сделано", "done"), ("закрой", "done")],
)
def test_quick_edit_actions(text, action):
    assert quick_edit(text) == QuickEdit(action)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "это",
        "сегодня",
        "завтра в 8",  # a bare 8-12: the AI asks
        "в 12",
        "на 15",  # minutes or 15:00?
        "15",
        "час",
        "завтра купить молоко",
        "перенеси на завтра и переименуй в «Позвонить»",
        "удали и создай новую",
        "сделано, теперь каждую неделю",
        "на утро пятницы",
        "через 3 дня",
        "в 15 утра",
        "на 3 дня",  # a number of days, not 15:00
        "перенеси на 2 дня",
        "на 2 ночи",
        "на 20.11",  # a date (day.month) or 20:11? left to the AI
        "перенеси на 15.12",
        "на 1.12",
        "на 10.10",
        "9.05",  # 09:05 or 9 May?
        "10.10",
        "17.12",
        "в субботу 9.05",
        "в 17.12",  # after "в" a dotted pair is a time question (17:12?), not a date
        "к 10.12",
        "17 декабря 2027 года и в 15",
        "перенеси на час",  # +1 h or 13:00?
    ],
)
def test_quick_edit_leaves_anything_else_to_the_ai(text):
    assert quick_edit(text) is None


@pytest.mark.parametrize(
    ("text", "minutes"),
    [
        ("Через 5 минут", 5),
        ("Это через 5 минут", 5),
        ("3 минуты", 3),
        ("отложи на 10 минут", 10),
        ("через полчаса", 30),
        ("через час", 60),
        ("отложи на час", 60),
    ],
)
def test_snooze_minutes(text, minutes):
    assert snooze_minutes(text) == minutes


@pytest.mark.parametrize("text", ["на час", "через 5 минут позвонить маме", "5", "на вечер", "минута", ""])
def test_not_a_snooze(text):
    assert snooze_minutes(text) is None


# --- quick edits: a calendar date (dates.explicit_date) ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "when"),
    [
        ("17 декабря", {"day": "12-17"}),
        ("на 17 декабря", {"day": "12-17"}),
        ("перенеси на 17-го декабря", {"day": "12-17"}),
        ("в четверг 17 декабря", {"day": "12-17"}),
        ("17 дек.", {"day": "12-17"}),
        ("17 декабря 2027", {"day": "2027-12-17"}),
        ("17 декабря в 15:00", {"day": "12-17", "time": "15:00"}),
        ("17 декабря утром", {"day": "12-17", "time": "morning"}),
        ("25.12", {"day": "12-25"}),  # 25 is no hour
        ("на 25.12", {"day": "12-25"}),
        ("17.12.2026", {"day": "2026-12-17"}),
        ("17.12.2026 вечером", {"day": "2026-12-17", "time": "evening"}),
    ],
)
def test_quick_edit_reads_a_calendar_date(text, when):
    edit = quick_edit(text)
    assert edit is not None and edit.action == "update"
    assert {k: v for k, v in edit.when.items() if k != "text"} == when


@pytest.mark.parametrize("text", ["17 декабря напомнить Владу", "17 декабря в 8", "17-го", "в декабре", "17 марок"])
def test_quick_edit_date_with_anything_else_is_left_to_the_ai(text):
    assert quick_edit(text) is None
