"""End-to-end: an explicit calendar date is read from the phrase, not from the model's day (text first,
docs/architecture.md §4.1, ``timeresolve.text_date``).

Live bug (2026-11-17): "17 декабря напомнить Владу про консультацию у стоматолога" came back as
``when {"text": "17 декабря", "day": "d17"}`` (the 17th of *this* month: today) -> "сегодня 19:00"; moving it with
[✏️ Изменить] -> [🕒 Время] "17 декабря" went the same way and did not move it.

Harness: conftest.py (``e2e``); the clock is moved to Tue 2026-11-17 13:20 Europe/Warsaw.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

WARSAW = ZoneInfo("Europe/Warsaw")
TEXT = "17 декабря напомнить Владу про консультацию у стоматолога"
TITLE = "Напомнить Владу про консультацию у стоматолога"


def local(y: int, mo: int, d: int, h: int, mi: int = 0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=WARSAW).astimezone(UTC)


def wall(dt: datetime) -> str:
    return dt.astimezone(WARSAW).strftime("%Y-%m-%d %H:%M")


async def test_d17_with_december_in_the_phrase_is_december_17(e2e: Any) -> None:
    e2e.clock.set(local(2026, 11, 17, 13, 20))
    when = {"text": "17 декабря", "day": "d17", "role": "event"}  # what the model really sent
    e2e.ai.script(TEXT, {"intent": "save", "items": [{"kind": "reminder", "title": TITLE, "when": when}]})
    card = await e2e.card_for(e2e.tg.push_message(TEXT))
    assert "17 дек" in card.text
    assert "сегодня" not in card.text
    item = await e2e.item(TITLE)
    [occ] = await e2e.occurrences(item.id)
    assert wall(occ.due_at) == "2026-12-17 10:00"


async def test_moving_to_17_december_through_the_time_button_needs_no_ai(e2e: Any) -> None:
    e2e.clock.set(local(2026, 11, 17, 13, 20))
    when = {"text": "сегодня", "day": "+0"}  # where the live item ended up
    e2e.ai.script(TEXT, {"intent": "save", "items": [{"kind": "reminder", "title": TITLE, "when": when}]})
    card = await e2e.card_for(e2e.tg.push_message(TEXT))
    item = await e2e.item(TITLE)
    [occ] = await e2e.occurrences(item.id)
    assert occ.due_at.astimezone(WARSAW).date().isoformat() == "2026-11-17"
    await e2e.idle()

    e2e.tg.push_callback(card, card.button(f"i:edit:{item.id}"))
    [menu] = await e2e.wait(lambda: e2e.tg.edits_of(card.message_id), "edit menu")
    e2e.tg.push_callback(menu, menu.button(f"i:time:{item.id}"))
    prompt = (await e2e.wait(lambda: e2e.tg.edits_of(card.message_id)[1:], "time prompt"))[0]
    assert prompt.text.startswith("🕒 Когда?")
    calls = len(e2e.ai.extraction_requests())

    e2e.clock.set(local(2026, 11, 17, 13, 22))
    answer = e2e.tg.push_message("17 декабря")  # read by the code itself: no "перенеси на: …" prompt
    new_card = await e2e.card_for(answer)
    await e2e.reaction(answer, "👌")
    assert "17 дек" in new_card.text
    assert len(e2e.ai.extraction_requests()) == calls
    [occ] = await e2e.occurrences(item.id)
    assert wall(occ.due_at) == "2026-12-17 10:00"
