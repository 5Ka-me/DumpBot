"""workers.scheduler after downtime (docs/features/iteration-3.md §5): the gap between ticks, reminders held over quiet
hours, the missed evening digest in the next morning digest, the one silent notice — and a restart after a gap.

Quiet hours 23:00-08:00, digests 09:00 / 21:00, grace 6 h (the defaults). Tue 2026-10-06.
"""

from __future__ import annotations

from datetime import time

import pytest
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendMessage

from dumpbot.db.models import AppState, OnceKey, Reminder
from dumpbot.domain.prefs import Prefs
from dumpbot.services import app_state, digest, health, items
from dumpbot.workers import scheduler as scheduler_module
from dumpbot.workers.scheduler import DOWNTIME_KEY, LAST_TICK_KEY, Scheduler

OWNER = 4242


@pytest.fixture
async def no_digests(set_prefs) -> Prefs:
    return await set_prefs(digest_morning_enabled=False, digest_evening_enabled=False)


def network_error() -> TelegramNetworkError:
    return TelegramNetworkError(method=SendMessage(chat_id=OWNER, text="x"), message="timeout")


def texts(bot) -> list[str]:
    return [kw["text"] for kw in bot.sent]


async def mom_at_20(make_items, t0):
    """An explicit 20:00 call (not automatic)."""
    [created] = await make_items({"kind": "reminder", "title": "Позвонить маме", "when": {"time": "20:00"}}, now=t0)
    return created


# --- the gap -------------------------------------------------------------------------------------------------------


async def test_the_spec_example_sleep_from_19_to_23_19(ctx, make_items, t0, bot, local, get) -> None:
    mom = await mom_at_20(make_items, t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 19, 0))
    assert bot.sent == []

    # the laptop sleeps 19:00 -> 23:19: the 20:00 reminder and the 21:00 digest are missed while it is down
    await scheduler.tick(local(2026, 10, 6, 23, 19))
    [notice] = bot.sent
    assert notice["text"] == (
        "😴 Меня не было с 19:00 до 23:19 (компьютер спал?). Опоздало напоминаний: 1 — пришлю в 08:00. "
        "Итог дня — в утреннем дайджесте."
    )
    assert notice["disable_notification"] is True
    # the reminder waits for the end of quiet hours (3 h 19 min late is more than 30 min, and it is 23:19)
    stored = await get(Reminder, mom.reminders[0].id)
    assert (stored.status, stored.fire_at, stored.held_from) == (
        "pending",
        local(2026, 10, 7, 8, 0),
        local(2026, 10, 6, 20, 0),
    )
    # the evening digest is not sent late, it goes into tomorrow's morning digest
    assert await get(OnceKey, "digest:evening:2026-10-06") is not None
    assert await get(OnceKey, digest.folded_key(local(2026, 10, 6, 12, 0).date())) is not None
    assert scheduler.downtime is None

    await scheduler.tick(local(2026, 10, 6, 23, 19, 30))  # one notice only
    await scheduler.tick(local(2026, 10, 7, 7, 59))  # nothing more before 08:00
    assert len(bot.sent) == 1

    # 08:00: the held reminder, silently, saying when it was for
    await scheduler.tick(local(2026, 10, 7, 8, 0))
    reminder = bot.sent[1]
    assert reminder["text"].splitlines() == ["🔔 <b>Позвонить маме</b>", "⏰ вчера 20:00 · опоздал на 12 ч"]
    assert reminder["disable_notification"] is True
    assert (await get(Reminder, mom.reminders[0].id)).status == "sent"

    # 09:00: the morning digest carries yesterday's summary, the call under it (not under "Просрочено")
    await scheduler.tick(local(2026, 10, 7, 9, 0))
    morning = bot.sent[2]["text"]
    assert "🌙 <b>Вчерашний итог</b> (не успел прислать)\nСделано 0 из 1\n1. 20:00 · 📌 Позвонить маме" in morning
    assert "Просрочено" not in morning
    assert len(bot.sent) == 3


async def test_no_notice_when_the_gap_affected_nothing(ctx, no_digests, bot, local) -> None:
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    assert scheduler.downtime is None
    assert bot.sent == []


# --- a long gap alone, and why the bot was down ---------------------------------------------------------------------


def _notice_after(ctx, minutes: float) -> None:
    ctx.settings = ctx.settings.model_copy(update={"downtime_notice_after_min": minutes})


async def _store_exit(sessionmaker, at, reason: str) -> None:
    async with sessionmaker() as session:
        await app_state.put(session, health.PROCESS_EXIT_KEY, {"at": at.isoformat(), "reason": reason})
        await session.commit()


async def test_a_long_gap_gets_a_silent_notice_even_if_it_affected_nothing(ctx, no_digests, bot, local, get) -> None:
    _notice_after(ctx, 30)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    [notice] = bot.sent
    assert notice["text"] == "😴 Меня не было с 10:00 до 14:00 (4 ч). Напоминания и дайджесты это не задело."
    assert notice["disable_notification"] is True
    assert scheduler.downtime is None and await get(AppState, DOWNTIME_KEY) is None


async def test_a_gap_under_the_threshold_alone_gets_no_notice(ctx, no_digests, bot, local) -> None:
    _notice_after(ctx, 30)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 10, 25))  # a downtime (over GAP_AFTER), but under 30 min
    assert scheduler.downtime is None
    assert bot.sent == []


async def test_the_notice_names_the_last_exit_in_the_gap(ctx, sessionmaker, no_digests, bot, local) -> None:
    _notice_after(ctx, 30)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await _store_exit(sessionmaker, local(2026, 10, 6, 10, 0, 20), "shutdown")  # SIGTERM right after that tick
    await scheduler.tick(local(2026, 10, 6, 11, 30))
    [notice] = bot.sent
    assert notice["text"] == (
        "😴 Меня не было с 10:00 до 11:30 (1 ч 30 мин). Причина: штатная остановка (хостинг усыпил или перезапустил "
        "сервис, или его остановили). Напоминания и дайджесты это не задело."
    )


async def test_an_old_exit_does_not_explain_a_gap(ctx, sessionmaker, no_digests, make_items, t0, bot, local) -> None:
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "12:00"}}, now=t0)
    await _store_exit(sessionmaker, local(2026, 10, 5, 22, 0), "crash")  # a day before the gap
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    assert bot.sent[-1]["text"] == "😴 Меня не было с 10:00 до 14:00 (компьютер спал?). Опоздало напоминаний: 1."


async def test_an_affected_gap_names_the_crash(ctx, sessionmaker, no_digests, make_items, t0, bot, local) -> None:
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "12:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await _store_exit(sessionmaker, local(2026, 10, 6, 11, 0), "stall")
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    assert bot.sent[-1]["text"] == (
        "😴 Меня не было с 10:00 до 14:00 (4 ч). Причина: завис фоновый цикл — бот перезапустился. "
        "Опоздало напоминаний: 1."
    )


async def test_a_short_gap_is_no_downtime(ctx, no_digests, make_items, t0, bot, local) -> None:
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "10:05"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 10, 14))  # 14 min: under GAP_AFTER
    assert scheduler.downtime is None
    [reminder] = bot.sent
    assert "опоздал на 9 мин" in reminder["text"]  # late, as before — but no notice


async def test_late_reminder_in_the_daytime_comes_at_once_with_sound(
    ctx, no_digests, make_items, t0, bot, local
) -> None:
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "12:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    reminder, notice = bot.sent
    assert reminder["text"].splitlines()[1] == "⏰ сегодня 12:00 · опоздал на 2 ч"
    assert reminder["disable_notification"] is False  # outside quiet hours: as it always was
    assert notice["text"] == "😴 Меня не было с 10:00 до 14:00 (компьютер спал?). Опоздало напоминаний: 1."
    assert notice["disable_notification"] is True


async def test_little_late_explicit_reminder_in_quiet_hours_is_not_held(
    ctx, no_digests, make_items, t0, bot, local, get
) -> None:
    [train] = await make_items({"kind": "reminder", "title": "Поезд", "when": {"time": "23:10"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 22, 50))
    await scheduler.tick(local(2026, 10, 6, 23, 30))  # 20 min late: not more than 30
    reminder, notice = bot.sent
    assert reminder["text"].startswith("🔔 <b>Поезд</b>\n⏰ сегодня 23:10 · опоздал на 20 мин")
    assert (await get(Reminder, train.reminders[0].id)).held_from is None
    assert notice["text"].endswith("Опоздало напоминаний: 1.")


async def test_too_old_reminders_are_counted_as_not_sent(ctx, no_digests, make_items, t0, bot, local, get) -> None:
    [call] = await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "10:30"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 17, 0))  # 6 h 30 min late: beyond the grace
    [notice] = bot.sent
    assert notice["text"] == (
        "😴 Меня не было с 10:00 до 17:00 (компьютер спал?). Не прислал устаревших напоминаний: 1 — эти дела в /today."
    )
    assert (await get(Reminder, call.reminders[0].id)).status == "missed"


async def test_reminders_due_before_the_gap_do_not_count(ctx, no_digests, make_items, t0, bot, local, sessionmaker):
    """A reminder that was overdue already before the bot went down (it kept failing) is not the gap's doing."""
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "10:30"}}, now=t0)
    bot.fail("send_message", network_error())
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 30))  # Telegram is down at 10:30
    await scheduler.tick(local(2026, 10, 6, 11, 0))  # sent 30 min late, but not because of a downtime
    assert len(bot.sent) == 2 and scheduler.downtime is None


async def test_the_notice_waits_until_telegram_takes_the_late_reminders(ctx, no_digests, make_items, t0, bot, local):
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "12:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    bot.fail("send_message", network_error())  # the network is not up yet after the wake-up
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    assert len(bot.sent) == 1 and scheduler.downtime is not None  # the failed reminder only
    await scheduler.tick(local(2026, 10, 6, 14, 0, 30))
    assert [t.splitlines()[0] for t in texts(bot)[1:]] == [
        "🔔 <b>Созвон</b>",
        "😴 Меня не было с 10:00 до 14:00 (компьютер спал?). Опоздало напоминаний: 1.",
    ]


async def test_a_failed_notice_is_sent_on_the_next_tick(ctx, no_digests, make_items, t0, bot, local):
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "12:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    original = bot.send_message
    calls = {"n": 0}

    async def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] == 2:  # the reminder goes through, the notice does not
            bot.calls.append(("send_message", kwargs))
            raise network_error()
        return await original(**kwargs)

    bot.send_message = flaky
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    assert scheduler.downtime is not None
    await scheduler.tick(local(2026, 10, 6, 14, 0, 30))
    assert scheduler.downtime is None
    assert texts(bot)[-1].startswith("😴 Меня не было с 10:00 до 14:00")
    assert sum("😴" in t for t in texts(bot)) == 2  # the failed attempt and the one that went out


async def test_two_gaps_before_the_notice_make_one_notice(ctx, no_digests, make_items, t0, bot, local):
    await make_items({"kind": "reminder", "title": "Созвон", "when": {"time": "12:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    bot.fail("send_message", network_error(), network_error())  # the reminder fails, then the next try
    await scheduler.tick(local(2026, 10, 6, 14, 0))
    await scheduler.tick(local(2026, 10, 6, 16, 0))  # asleep again before the notice went out
    await scheduler.tick(local(2026, 10, 6, 16, 0, 30))
    assert texts(bot)[-1] == "😴 Меня не было с 10:00 до 16:00 (компьютер спал?). Опоздало напоминаний: 1."
    assert sum("😴" in t for t in texts(bot)) == 1


# --- a restart after a gap -------------------------------------------------------------------------------------------


async def test_restart_after_a_gap_is_noticed_from_the_stored_tick(ctx, make_items, t0, bot, local, get) -> None:
    await mom_at_20(make_items, t0)
    await Scheduler(ctx).tick(local(2026, 10, 6, 19, 0))
    stored = await get(AppState, LAST_TICK_KEY)
    assert stored.value == local(2026, 10, 6, 19, 0).isoformat()

    # Docker stood still; a new process (a new Scheduler) starts at 23:19
    await Scheduler(ctx).tick(local(2026, 10, 6, 23, 19))
    [notice] = bot.sent
    assert notice["text"].startswith("😴 Меня не было с 19:00 до 23:19 (компьютер спал?). Опоздало напоминаний: 1")
    assert (await get(AppState, LAST_TICK_KEY)).value == local(2026, 10, 6, 23, 19).isoformat()


async def test_first_tick_ever_and_a_garbled_stored_tick_are_no_downtime(ctx, no_digests, bot, local, sessionmaker):
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 10, 0))
    assert scheduler.downtime is None
    async with sessionmaker() as session:
        row = await session.get(AppState, LAST_TICK_KEY)
        row.value = {"not": "a time"}
        await session.commit()
    await scheduler.tick(local(2026, 10, 6, 18, 0))
    assert scheduler.downtime is None
    await scheduler.tick(local(2026, 10, 6, 17, 0))  # the clock went back: no gap either
    assert scheduler.downtime is None and bot.sent == []


# --- the missed evening digest ---------------------------------------------------------------------------------------


async def test_evening_digest_missed_overnight_goes_into_the_morning_digest(ctx, make_items, t0, bot, local, get):
    await make_items({"kind": "reminder", "title": "Купить хлеб", "when": {"time": "18:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 18, 0))  # the 18:00 reminder, on time
    assert len(bot.sent) == 1

    # asleep from 18:00 to 08:30: the digest window (21:00-24:00) closed meanwhile
    await scheduler.tick(local(2026, 10, 7, 8, 30))
    notice = bot.sent[1]
    assert notice["text"] == (
        "😴 Меня не было с вчера 18:00 до 08:30 (компьютер спал?). Вчерашний итог — в утреннем дайджесте."
    )
    await scheduler.tick(local(2026, 10, 7, 9, 0))
    morning = bot.sent[2]["text"]
    assert morning.splitlines()[2:7] == [
        "На сегодня ничего не запланировано.",
        "",
        "🌙 <b>Вчерашний итог</b> (не успел прислать)",
        "Сделано 0 из 1",
        "1. 18:00 · 📌 Купить хлеб",
    ]
    assert await get(OnceKey, "digest:morning:2026-10-07") is not None


async def test_evening_digest_is_sent_late_when_the_bot_wakes_before_quiet_hours(ctx, make_items, t0, bot, local):
    await make_items({"kind": "reminder", "title": "Купить хлеб", "when": {"time": "18:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 18, 0))
    await scheduler.tick(local(2026, 10, 6, 22, 0))  # 21:00 passed while down, but the window is still open
    digest_text = texts(bot)[1]
    assert digest_text.startswith("🌙 <b>Итоги дня</b>")
    assert len(bot.sent) == 2  # no notice: nothing was lost
    await scheduler.tick(local(2026, 10, 7, 9, 0))
    assert "Вчерашний итог" not in texts(bot)[-1]


async def test_an_empty_missed_evening_digest_is_not_folded(ctx, bot, local, get) -> None:
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 19, 0))
    await scheduler.tick(local(2026, 10, 6, 23, 19))
    assert bot.sent == []
    assert await get(OnceKey, "digest:evening:2026-10-06") is not None
    assert await get(OnceKey, digest.folded_key(local(2026, 10, 6, 12, 0).date())) is None


async def test_without_a_morning_digest_the_notice_points_to_today(ctx, set_prefs, make_items, t0, bot, local, get):
    await set_prefs(digest_morning_enabled=False)
    await make_items({"kind": "reminder", "title": "Купить хлеб", "when": {"time": "18:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 18, 0))
    await scheduler.tick(local(2026, 10, 6, 23, 30))
    assert texts(bot)[-1] == (
        "😴 Меня не было с 18:00 до 23:30 (компьютер спал?). Итог дня не прислал — несделанное в /today."
    )


async def test_digest_window_in_quiet_hours_after_a_late_evening_time(ctx, set_prefs, make_items, t0, bot, local, get):
    """Evening digest at 22:30: the bot comes back at 23:10, inside its window but in quiet hours."""
    await set_prefs(digest_evening_time=time(22, 30))
    await make_items({"kind": "reminder", "title": "Купить хлеб", "when": {"time": "18:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 18, 0))
    await scheduler.tick(local(2026, 10, 6, 22, 0))  # 4 h gap: the 18:00 reminder was on time, nothing affected
    await scheduler.tick(local(2026, 10, 6, 23, 10))
    assert texts(bot)[-1].endswith("Итог дня — в утреннем дайджесте.")
    assert await get(OnceKey, digest.folded_key(local(2026, 10, 6, 12, 0).date())) is not None


# --- the lost morning digest -----------------------------------------------------------------------------------------


async def test_a_morning_digest_lost_to_the_gap_is_named_in_the_notice(ctx, make_items, t0, bot, local) -> None:
    """Down 06:00-12:30: the 09:00 digest's window (09:00-12:00) closed meanwhile; no reminder fell into the gap."""
    _notice_after(ctx, 30)
    await make_items({"kind": "reminder", "title": "Купить хлеб", "when": {"time": "15:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 6, 0))
    await scheduler.tick(local(2026, 10, 6, 12, 30))
    [notice] = texts(bot)
    assert notice == (
        "😴 Меня не было с 06:00 до 12:30 (компьютер спал?). Утренний дайджест не прислал — дела на сегодня в /today."
    )
    assert "не задело" not in notice


async def test_an_empty_morning_digest_is_not_lost(ctx, bot, local) -> None:
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 6, 0))
    await scheduler.tick(local(2026, 10, 6, 12, 30))  # nothing to report this morning: nothing lost
    assert bot.sent == [] and scheduler.downtime is None


async def test_a_morning_digest_sent_before_the_gap_is_not_lost(ctx, make_items, t0, bot, local) -> None:
    await make_items({"kind": "reminder", "title": "Купить хлеб", "when": {"time": "15:00"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 9, 0))  # the morning digest goes out on time
    assert len(bot.sent) == 1
    await scheduler.tick(local(2026, 10, 6, 12, 30))  # a gap after it
    assert len(bot.sent) == 1 and scheduler.downtime is None


async def test_held_reminder_not_lost_to_the_grace_but_lost_to_a_second_long_gap(
    ctx, no_digests, make_items, t0, bot, local, get
) -> None:
    mom = await mom_at_20(make_items, t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 19, 0))
    await scheduler.tick(local(2026, 10, 6, 23, 19))  # held until 08:00
    await scheduler.tick(local(2026, 10, 7, 14, 30))  # down again over 08:00: 6 h 30 min after its new time
    assert (await get(Reminder, mom.reminders[0].id)).status == "missed"
    assert texts(bot)[-1].endswith("Не прислал устаревших напоминаний: 1 — эти дела в /today.")


# --- review fixes -------------------------------------------------------------------------------------------------


async def test_a_restart_right_after_waking_up_still_folds_and_reports(ctx, make_items, t0, bot, local, get) -> None:
    await mom_at_20(make_items, t0)
    first = Scheduler(ctx)
    await first.tick(local(2026, 10, 6, 19, 0))
    # 23:19: the PC wakes up, the tick is stored ... and the process dies before its digests step (Docker restarting)
    await first._note_tick(local(2026, 10, 6, 23, 19))
    stored = await get(AppState, DOWNTIME_KEY)
    assert stored.value == {
        "start": local(2026, 10, 6, 19, 0).isoformat(),
        "end": local(2026, 10, 6, 23, 19).isoformat(),
    }

    await Scheduler(ctx).tick(local(2026, 10, 6, 23, 19, 30))  # the new process: no gap since 23:19

    [notice] = bot.sent
    assert notice["text"] == (
        "😴 Меня не было с 19:00 до 23:19 (компьютер спал?). Опоздало напоминаний: 1 — пришлю в 08:00. "
        "Итог дня — в утреннем дайджесте."
    )
    assert await get(OnceKey, digest.folded_key(local(2026, 10, 6, 12, 0).date())) is not None
    assert await get(AppState, DOWNTIME_KEY) is None  # handled: a later restart does not report it again


async def test_a_fold_done_before_a_restart_is_still_reported(ctx, make_items, t0, bot, local, get) -> None:
    await mom_at_20(make_items, t0)
    first = Scheduler(ctx)
    await first.tick(local(2026, 10, 6, 19, 0))
    bot.fail("send_message", RuntimeError("the process is killed while it sends the notice"))
    await first.tick(local(2026, 10, 6, 23, 19))  # folded, reminder held; the notice did not go out
    assert await get(OnceKey, digest.folded_key(local(2026, 10, 6, 12, 0).date())) is not None

    await Scheduler(ctx).tick(local(2026, 10, 6, 23, 20))

    assert texts(bot)[-1].endswith("Итог дня — в утреннем дайджесте.")


async def test_overdue_items_alone_do_not_fold_the_missed_evening(ctx, make_items, t0, bot, local, get) -> None:
    yesterday = t0.replace(day=5)
    await make_items({"kind": "reminder", "title": "Старое", "when": {"time": "18:00"}}, now=yesterday)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 19, 0))
    await scheduler.tick(local(2026, 10, 6, 23, 19))  # nothing was due today: the evening had nothing to sum up

    assert await get(OnceKey, "digest:evening:2026-10-06") is not None
    assert await get(OnceKey, digest.folded_key(local(2026, 10, 6, 12, 0).date())) is None
    assert bot.sent == []  # no "Итог дня — в утреннем дайджесте" promise
    await scheduler.tick(local(2026, 10, 7, 9, 0))
    [morning] = texts(bot)
    assert "Вчерашний итог" not in morning and "Старое" in morning  # under "Просрочено", as always


async def test_items_closed_from_their_held_reminder_count_in_yesterdays_summary(
    ctx, make_items, t0, bot, local, get
) -> None:
    mom = await mom_at_20(make_items, t0)
    await make_items({"kind": "reminder", "title": "Купить хлеб", "when": {"time": "20:30"}}, now=t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 19, 0))
    await scheduler.tick(local(2026, 10, 6, 23, 19))  # both held until 08:00, the evening digest folded
    await scheduler.tick(local(2026, 10, 7, 8, 0))  # the held reminders come
    async with ctx.sessionmaker() as session:  # 08:05: ✅ on mom's
        await items.mark_done(session, mom.occurrence.id, local(2026, 10, 7, 8, 5), Prefs())
        await session.commit()

    await scheduler.tick(local(2026, 10, 7, 9, 0))

    morning = texts(bot)[-1]
    assert "🌙 <b>Вчерашний итог</b> (не успел прислать)\nСделано 1 из 2\n1. 20:30 · 📌 Купить хлеб" in morning
    assert "Позвонить маме" not in morning


async def test_a_morning_digest_for_a_folded_day_closed_in_the_morning_is_still_sent(
    ctx, set_prefs, make_items, t0, bot, local
) -> None:
    mom = await mom_at_20(make_items, t0)
    scheduler = Scheduler(ctx)
    await scheduler.tick(local(2026, 10, 6, 19, 0))
    await scheduler.tick(local(2026, 10, 6, 23, 19))  # the notice promises the summary in the morning digest
    await scheduler.tick(local(2026, 10, 7, 8, 0))
    async with ctx.sessionmaker() as session:
        await items.mark_done(session, mom.occurrence.id, local(2026, 10, 7, 8, 5), Prefs())
        await session.commit()

    await scheduler.tick(local(2026, 10, 7, 9, 0))  # nothing else today: sent all the same

    assert "🌙 <b>Вчерашний итог</b> (не успел прислать)\nВсё сделано 🎉" in texts(bot)[-1]


class FakePace:
    """``scheduler._monotonic``: moves only when told to (a send under flood control, a frozen process)."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def pace(monkeypatch) -> FakePace:
    fake = FakePace()
    monkeypatch.setattr(scheduler_module, "_monotonic", fake)
    return fake


def slow_sends(monkeypatch, bot, pace: FakePace, seconds: float) -> None:
    send = bot.send_message

    async def slow(**kwargs):
        pace.now += seconds
        return await send(**kwargs)

    monkeypatch.setattr(bot, "send_message", slow)


async def test_a_slow_tick_is_no_downtime(ctx, no_digests, make_items, t0, bot, local, pace, monkeypatch) -> None:
    before = t0.replace(hour=t0.hour - 1)
    for title in ("Раз", "Два", "Три"):
        await make_items({"kind": "reminder", "title": title, "when": {"time": "10:00"}}, now=before)
    await make_items({"kind": "reminder", "title": "Четыре", "when": {"time": "10:10"}}, now=before)
    slow_sends(monkeypatch, bot, pace, 6 * 60)  # flood control: 6 min per message
    scheduler = Scheduler(ctx)

    await scheduler.tick(local(2026, 10, 6, 10, 0))  # 3 reminders: the tick ends at 10:18
    await scheduler.tick(local(2026, 10, 6, 10, 18, 30))

    assert scheduler.downtime is None
    assert len(bot.sent) == 4 and not any("Меня не было" in t for t in texts(bot))
    assert "опоздал на 8 мин" in texts(bot)[3]


async def test_a_process_frozen_during_a_tick_is_still_a_downtime(
    ctx, no_digests, make_items, t0, bot, local, pace, monkeypatch
) -> None:
    before = t0.replace(hour=t0.hour - 1)
    await make_items({"kind": "reminder", "title": "Раз", "when": {"time": "10:00"}}, now=before)
    await make_items({"kind": "reminder", "title": "Обед", "when": {"time": "12:00"}}, now=before)
    slow_sends(monkeypatch, bot, pace, 5 * 3600)  # the PC slept while the 10:00 reminder was being sent
    scheduler = Scheduler(ctx)

    await scheduler.tick(local(2026, 10, 6, 10, 0))
    await scheduler.tick(local(2026, 10, 6, 15, 0))

    assert texts(bot)[-1] == "😴 Меня не было с 10:00 до 15:00 (компьютер спал?). Опоздало напоминаний: 1."
