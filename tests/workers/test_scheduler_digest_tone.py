"""A digest that only repeats reminders goes out silently (docs/features/iteration-4.md §5); every sent digest is
journaled as ``digest_sent`` with ``silent`` and its reason. Digests are never skipped for it."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from dumpbot.db.models import Event, OnceKey, Reminder
from dumpbot.domain.prefs import Prefs
from dumpbot.services import digest, items
from dumpbot.workers.scheduler import Scheduler


async def _sent_events(db) -> list[dict]:
    return [e.data for e in await db(select(Event).where(Event.type == "digest_sent").order_by(Event.id))]


def _digest(bot, head: str) -> dict:
    [message] = [m for m in bot.sent if head in m["text"]]
    return message


async def test_a_morning_digest_of_reminded_lines_is_silent(ctx, set_prefs, make_items, t0, bot, local, db) -> None:
    await set_prefs(digest_evening_enabled=False)
    await make_items({"kind": "reminder", "title": "Спорт", "when": {"day": "+1", "time": "18:00"}}, now=t0)

    await Scheduler(ctx).tick(local(2026, 10, 7, 9, 0))

    message = _digest(bot, "Доброе утро")
    assert "Спорт" in message["text"] and message["disable_notification"] is True
    assert await _sent_events(db) == [{"digest": "morning", "silent": True, "reason": "repeats"}]


async def test_a_failing_tone_check_sends_the_digest_audibly(
    ctx, set_prefs, make_items, t0, bot, local, db, monkeypatch
) -> None:
    """The silent / audible check is optional: when it fails the digest still goes out, with sound."""
    await set_prefs(digest_evening_enabled=False)
    await make_items({"kind": "reminder", "title": "Спорт", "when": {"day": "+1", "time": "18:00"}}, now=t0)

    async def broken(*args, **kwargs):
        raise RuntimeError("tone query failed")

    monkeypatch.setattr(digest, "tone", broken)
    await Scheduler(ctx).tick(local(2026, 10, 7, 9, 0))

    message = _digest(bot, "Доброе утро")
    assert "Спорт" in message["text"] and message["disable_notification"] is not True
    assert await _sent_events(db) == [{"digest": "morning", "silent": False, "reason": "tone_error"}]
    assert await db(select(OnceKey).where(OnceKey.key == "digest:morning:2026-10-07"))  # sent once, kept


async def test_an_overdue_line_makes_the_morning_digest_ring(ctx, set_prefs, make_items, t0, bot, local, db) -> None:
    await set_prefs(digest_evening_enabled=False)
    await make_items({"kind": "reminder", "title": "Спорт", "when": {"day": "+1", "time": "18:00"}}, now=t0)
    await make_items({"kind": "reminder", "title": "Отчёт", "when": {"time": "12:00"}}, now=t0 - timedelta(days=2))

    await Scheduler(ctx).tick(local(2026, 10, 7, 9, 0))

    assert _digest(bot, "Доброе утро")["disable_notification"] is not True
    assert await _sent_events(db) == [{"digest": "morning", "silent": False, "reason": "overdue"}]


async def test_a_line_without_its_own_reminder_makes_the_morning_digest_ring(
    ctx, set_prefs, make_items, t0, bot, sessionmaker, local, db
) -> None:
    await set_prefs(digest_evening_enabled=False)
    [created] = await make_items({"kind": "reminder", "title": "Спорт", "when": {"day": "+1", "time": "18:00"}}, now=t0)
    async with sessionmaker() as session:  # its reminder is for another day ("за день")
        for reminder in created.reminders:
            (await session.get(Reminder, reminder.id)).fire_at = local(2026, 10, 6, 19, 0)
        await session.commit()

    await Scheduler(ctx).tick(local(2026, 10, 7, 9, 0))

    assert _digest(bot, "Доброе утро")["disable_notification"] is not True
    assert await _sent_events(db) == [{"digest": "morning", "silent": False, "reason": "unreminded"}]


async def test_an_evening_digest_of_delivered_reminders_is_silent(
    ctx, set_prefs, make_items, t0, bot, sessionmaker, local, db
) -> None:
    await set_prefs(digest_morning_enabled=False)
    done, _ = await make_items(
        {"kind": "reminder", "title": "Отчёт", "when": {"time": "12:00"}},
        {"kind": "reminder", "title": "Звонок", "when": {"time": "14:00"}},
        now=t0,
    )
    async with sessionmaker() as session:
        await items.mark_done(session, done.occurrence.id, local(2026, 10, 6, 11, 0), Prefs())
        await session.commit()
    await Scheduler(ctx).tick(local(2026, 10, 6, 14, 0))  # the reminder of «Звонок» goes out

    await Scheduler(ctx).tick(local(2026, 10, 6, 21, 0))

    message = _digest(bot, "Итоги дня")
    assert "Звонок" in message["text"] and message["disable_notification"] is True
    assert await _sent_events(db) == [{"digest": "evening", "silent": True, "reason": "repeats"}]


async def test_a_missed_reminder_makes_the_evening_digest_ring(ctx, set_prefs, make_items, t0, bot, local, db) -> None:
    await set_prefs(digest_morning_enabled=False)
    await make_items({"kind": "reminder", "title": "Звонок", "when": {"time": "12:00"}}, now=t0)

    await Scheduler(ctx).tick(local(2026, 10, 6, 21, 0))  # the bot slept: the 12:00 reminder never came

    message = _digest(bot, "Итоги дня")
    assert "Звонок" in message["text"] and message["disable_notification"] is not True
    assert await _sent_events(db) == [{"digest": "evening", "silent": False, "reason": "unreminded"}]


async def test_a_span_makes_the_morning_digest_ring(session, make_items, t0) -> None:
    await make_items(
        {"kind": "reminder", "title": "Карта", "when": {"text": "на этой неделе", "period": "this_week"}}, now=t0
    )
    data = await digest.build_digest(session, "morning", Prefs(), t0)
    assert data is not None and [r.title for r in data.agenda.period_items] == ["Карта"]
    assert await digest.tone(session, data, Prefs(), t0) == digest.Tone(False, "period")


async def test_a_folded_yesterday_makes_the_morning_digest_ring(session, make_items, t0, local) -> None:
    [done] = await make_items({"kind": "reminder", "title": "Отчёт", "when": {"time": "12:00"}}, now=t0)
    await items.mark_done(session, done.occurrence.id, local(2026, 10, 6, 12, 5), Prefs())
    session.add(OnceKey(key=digest.folded_key(date(2026, 10, 6))))
    await session.commit()
    wed = local(2026, 10, 7, 9, 0)
    data = await digest.build_digest(session, "morning", Prefs(), wed)
    assert data is not None
    assert await digest.tone(session, data, Prefs(), wed) == digest.Tone(False, "yesterday")


async def test_tone_of_an_evening_with_nothing_open_is_silent(session, make_items, t0, local) -> None:
    [created] = await make_items({"kind": "reminder", "title": "Сделал", "when": {"time": "12:00"}}, now=t0)
    await items.mark_done(session, created.occurrence.id, t0, Prefs())
    await session.commit()
    data = await digest.build_digest(session, "evening", Prefs(), local(2026, 10, 6, 21, 0))
    assert data is not None
    assert await digest.tone(session, data, Prefs(), local(2026, 10, 6, 21, 0)) == digest.Tone(True, "repeats")
