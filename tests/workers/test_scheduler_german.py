"""workers.scheduler, the German step (docs/features/german.md §2.5): one ``de_send`` at the latest passed exercise
time, earlier ones only marked, nothing when disabled or in quiet hours."""

from __future__ import annotations

from datetime import time

from sqlalchemy import select

from dumpbot.db.models import Job, OnceKey
from dumpbot.workers.scheduler import Scheduler


async def _de_jobs(db) -> list[Job]:
    return [j for j in await db(select(Job).order_by(Job.id)) if j.kind == "de_send"]


async def test_disabled_exercises_are_not_sent(ctx, local, db) -> None:
    await Scheduler(ctx).tick(local(2026, 10, 6, 13, 5))
    assert await _de_jobs(db) == []


async def test_one_exercise_for_the_latest_passed_time(ctx, local, db, set_prefs) -> None:
    await set_prefs(de_enabled=True)
    scheduler = Scheduler(ctx)

    await scheduler.tick(local(2026, 10, 6, 13, 5))  # 09:30 and 13:00 gone: one job, for 13:00
    [job] = await _de_jobs(db)
    assert (job.payload, job.dedupe_key) == ({"origin": "auto"}, "de-auto:de:2026-10-06:1300")
    keys = {k.key for k in await db(select(OnceKey))}
    assert {"de:2026-10-06:0930", "de:2026-10-06:1300"} <= keys

    await scheduler.tick(local(2026, 10, 6, 13, 6))
    await Scheduler(ctx).tick(local(2026, 10, 6, 13, 7))  # a fresh process: the markers are in the database
    assert len(await _de_jobs(db)) == 1

    await scheduler.tick(local(2026, 10, 6, 19, 0))
    assert [j.dedupe_key for j in await _de_jobs(db)][-1] == "de-auto:de:2026-10-06:1900"


async def test_quiet_hours_hold_the_exercise(ctx, local, db, set_prefs) -> None:
    await set_prefs(de_enabled=True, de_times=[time(23, 30)])
    await Scheduler(ctx).tick(local(2026, 10, 6, 23, 40))
    assert await _de_jobs(db) == []


async def test_a_time_inside_quiet_hours_is_skipped_not_sent_later(ctx, local, db, set_prefs) -> None:
    await set_prefs(de_enabled=True, de_times=[time(7, 0), time(13, 0)])
    await Scheduler(ctx).tick(local(2026, 10, 6, 8, 5))  # 07:00 was inside 23:00–08:00
    assert await _de_jobs(db) == []
