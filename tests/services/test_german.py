"""German exercises in the database (docs/features/german.md §2): the vocabulary, the queue, answers, Leitner,
the level rule, automatic slots and the statistics."""

from __future__ import annotations

import random
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from dumpbot.db.models import DeAnswer, DeExercise, DeWord
from dumpbot.domain.german import bank
from dumpbot.domain.german.check import ALMOST, RIGHT, WRONG, Verdict
from dumpbot.domain.prefs import Prefs
from dumpbot.services import german
from dumpbot.workers.jobs import try_once

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)  # 10:00 in Warsaw


async def _exercise(session: AsyncSession, kind: str = "type_de", *, status: str = german.PENDING, **kw) -> DeExercise:
    ex = german.new_exercise(kind, {"prompt": "?"}, "demand", word_id=kw.pop("word_id", None))
    ex.status = status
    for k, v in kw.items():
        setattr(ex, k, v)
    session.add(ex)
    await session.flush()
    return ex


async def test_seed_is_idempotent(session: AsyncSession) -> None:
    added = await german.seed(session)
    assert added == len(bank.words())
    assert await german.seed(session) == 0
    total = await session.scalar(select(func.count()).select_from(DeWord))
    assert total == len(bank.words())


async def test_add_words_skips_known_ones(session: AsyncSession) -> None:
    await german.seed(session)
    words = [
        {"de": "hund", "pos": "noun", "article": "der", "plural": "Hunde", "ru": "собака"},  # known, other case
        {"de": "Gurke", "pos": "noun", "article": "die", "plural": "Gurken", "ru": "огурец"},
        {"de": "Gurke", "pos": "noun", "article": "die", "plural": "Gurken", "ru": "огурец"},  # twice in the list
        {"de": "reparieren", "pos": "verb", "ru": "чинить", "forms": ["repariere", "reparierst"]},  # forms cut short
    ]
    assert await german.add_words(session, words, level=9) == 2
    gurke = await session.scalar(select(DeWord).where(DeWord.de == "Gurke"))
    verb = await session.scalar(select(DeWord).where(DeWord.de == "reparieren"))
    assert gurke is not None and gurke.source == "ai" and gurke.level == 3
    assert verb is not None and verb.forms is None


async def test_word_exercise_prefers_a_due_word(session: AsyncSession) -> None:
    await german.seed(session)
    due = await session.scalar(select(DeWord).where(DeWord.de == "Haus", DeWord.pos == "noun"))
    assert due is not None
    due.box, due.due_at = 2, NOW - timedelta(hours=1)
    await session.flush()
    rnd = random.Random(0)
    picked = [(await german.word_exercise(session, "article", 1, NOW, rnd))[1].id for _ in range(30)]  # type: ignore[index]
    assert picked.count(due.id) > 10
    data, word = await german.word_exercise(session, "conj", 3, NOW, rnd)  # type: ignore[misc]
    assert word.pos == "verb" and data["expected"]


async def test_wrong_answer_goes_back_to_the_queue_and_resets_the_word(session: AsyncSession, prefs: Prefs) -> None:
    await german.seed(session)
    word = await session.scalar(select(DeWord).where(DeWord.de == "Hund"))
    assert word is not None
    word.box = 3
    ex = await _exercise(session, word_id=word.id)
    done = await german.record_answer(session, ex, Verdict(WRONG, "der Hund"), prefs, NOW)
    assert done.new_level is None
    assert (ex.status, ex.retry_at, ex.attempts) == (german.QUEUED, NOW + german.RETRY_AFTER, 1)
    assert (word.box, word.wrong_count) == (1, 1)
    assert await german.queue_count(session, NOW) == german.QueueCount(1, 0)
    assert await german.next_queued(session, NOW) is None
    assert (await german.next_queued(session, NOW + timedelta(hours=5))) is ex

    again = await german.record_answer(session, ex, Verdict(ALMOST, "der Hund"), prefs, NOW + timedelta(hours=5))
    assert again.verdict.ok
    assert (ex.status, ex.retry_at, ex.attempts) == (german.DONE, None, 2)
    assert (word.box, word.right_count) == (2, 1)
    assert await session.scalar(select(func.count()).select_from(DeAnswer)) == 2


async def test_the_level_goes_up_after_twenty_answers_at_95_percent(session: AsyncSession, prefs: Prefs) -> None:
    results = [RIGHT] * 18 + [WRONG]
    for i, result in enumerate(results):
        ex = await _exercise(session, "pick_ru")
        answered = await german.record_answer(session, ex, Verdict(result, "x"), prefs, NOW + timedelta(minutes=i))
        assert answered.new_level is None
    ex = await _exercise(session, "pick_ru")
    answered = await german.record_answer(session, ex, Verdict(RIGHT, "x"), prefs, NOW + timedelta(minutes=30))
    assert answered.new_level == 2
    # answers of another level do not count
    other = await _exercise(session, "article")
    assert (await german.record_answer(session, other, Verdict(RIGHT, "x"), prefs, NOW)).new_level is None


async def test_defer_pending_and_pending_since(session: AsyncSession) -> None:
    old = await _exercise(session, sent_at=NOW - timedelta(minutes=10))
    new = await _exercise(session, sent_at=NOW - timedelta(minutes=1))
    assert await german.pending_since(session, NOW - timedelta(minutes=3)) is new
    assert await german.pending_since(session, NOW + timedelta(minutes=1)) is None
    assert await german.pending_since(session, None) is None
    assert await german.defer_pending(session, NOW) == 2
    await session.refresh(old)
    assert old.status == german.QUEUED and old.retry_at == NOW
    assert await german.queue_count(session, NOW) == german.QueueCount(2, 2)


async def test_by_message(session: AsyncSession) -> None:
    ex = await _exercise(session, message_id=77)
    assert await german.by_message(session, 77) is ex
    assert await german.by_message(session, 78) is None


def test_passed_slots(prefs: Prefs) -> None:
    prefs = prefs.model_copy(update={"de_times": [time(19, 0), time(9, 30), time(13, 0)]})
    assert german.passed_slots(prefs, NOW) == ["de:2026-12-03:0930"]
    evening = NOW.replace(hour=20)  # 21:00 Warsaw
    assert german.passed_slots(prefs, evening) == ["de:2026-12-03:0930", "de:2026-12-03:1300", "de:2026-12-03:1900"]


async def test_mark_passed_slots(session: AsyncSession, prefs: Prefs) -> None:
    await german.mark_passed_slots(session, prefs, NOW)
    assert not await try_once(session, "de:2026-12-03:0930")
    assert await try_once(session, "de:2026-12-03:1300")


async def test_stats(session: AsyncSession, prefs: Prefs) -> None:
    await german.seed(session)
    word = await session.scalar(select(DeWord).where(DeWord.de == "Hund"))
    assert word is not None
    word.box = 4
    for days_ago, result in [(0, RIGHT), (1, WRONG), (2, RIGHT), (4, RIGHT), (9, RIGHT)]:
        session.add(DeAnswer(level=1, result=result, created_at=NOW - timedelta(days=days_ago)))
    await _exercise(session, status=german.QUEUED, retry_at=NOW + timedelta(hours=1))
    await session.flush()
    s = await german.stats(session, prefs, NOW)
    assert s.words == len(bank.words())
    assert s.learned == 1
    assert 0 < s.new_left < s.words
    assert (s.week_right, s.week_total) == (3, 4)
    assert s.streak == 3
    assert s.answered_today == 1
    assert s.queue == german.QueueCount(1, 0)


def test_streak_may_end_yesterday() -> None:
    today = NOW.date()
    days = {today - timedelta(days=1), today - timedelta(days=2), today - timedelta(days=4)}
    assert german.streak(days, today) == 2
    assert german.streak(days | {today}, today) == 3
    assert german.streak(set(), today) == 0
