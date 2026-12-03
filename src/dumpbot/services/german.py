"""German exercises in the database (docs/features/german.md §2): the vocabulary and its Leitner progress, exercises
and their queue, answers, statistics. Functions take a session and do not commit unless they say so."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Final

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from dumpbot.db.models import DeAnswer, DeExercise, DeWord, UserSettings
from dumpbot.domain import quiet, timeresolve
from dumpbot.domain.german import bank
from dumpbot.domain.german.check import Verdict
from dumpbot.domain.german.make import (
    LEARNED_BOX,
    LEVEL_WINDOW,
    TYPES,
    WORD_LEVEL_MAX,
    build_word,
    fits,
    leitner,
    level_up,
)
from dumpbot.domain.prefs import Prefs
from dumpbot.services import app_state
from dumpbot.workers.jobs import try_once

PENDING: Final = "pending"
QUEUED: Final = "queued"
DONE: Final = "done"
RETRY_AFTER: Final = timedelta(hours=4)  # a wrong answer: back from the queue after this
QUEUE_FIRST: Final = 10  # more than this many queued: automatic exercises come from the queue
FEW_NEW_WORDS: Final = 10  # fewer new words than this: offer "🔄 Обновить словарь"
POOL_SIZE: Final = 40  # words looked at for wrong options
DUE_SHARE: Final = 0.6  # of word exercises that repeat a word due again (when there is one)
LEVEL_AT_KEY: Final = "de:level_at"  # app_state: when the level was last changed (answers before it do not count)


async def seed(session: AsyncSession) -> int:
    """Put the built-in vocabulary into ``de_words`` (words already there are kept as they are). Returns the number
    of words added."""
    have = await session.scalar(select(func.count()).select_from(DeWord).where(DeWord.source == "bank"))
    words = bank.words()
    if have is not None and have >= len(words):
        return 0
    rows = [
        {
            "de": w.de,
            "article": w.article,
            "plural": w.plural,
            "ru": w.ru,
            "pos": w.pos,
            "level": w.level,
            "forms": list(w.forms) if w.forms else None,
            "source": "bank",
        }
        for w in words
    ]
    stmt = insert(DeWord).values(rows).on_conflict_do_nothing(constraint="uq_de_words_de_pos").returning(DeWord.id)
    return len((await session.execute(stmt)).scalars().all())


async def add_words(session: AsyncSession, words: list[dict[str, Any]], level: int) -> int:
    """Words from the AI (``source="ai"``); duplicates (same word and part of speech, any case) are skipped."""
    known = {(de.lower(), pos) for de, pos in (await session.execute(select(DeWord.de, DeWord.pos))).all()}
    rows = []
    for w in words:
        key = (w["de"].lower(), w["pos"])
        if key in known:
            continue
        known.add(key)
        forms = w.get("forms") or None
        rows.append(
            {
                "de": w["de"],
                "article": w.get("article") if w["pos"] == "noun" else None,
                "plural": w.get("plural") if w["pos"] == "noun" else None,
                "ru": w["ru"],
                "pos": w["pos"],
                "level": min(max(level, 1), WORD_LEVEL_MAX),
                "forms": forms if forms and len(forms) == len(bank.PERSONS) else None,
                "source": "ai",
            }
        )
    if not rows:
        return 0
    stmt = insert(DeWord).values(rows).on_conflict_do_nothing(constraint="uq_de_words_de_pos").returning(DeWord.id)
    return len((await session.execute(stmt)).scalars().all())


async def known_words(session: AsyncSession) -> list[str]:
    return list((await session.scalars(select(DeWord.de).order_by(DeWord.id))).all())


async def sample_words(session: AsyncSession, level: int, n: int = 25) -> list[str]:
    """Words the owner has seen (or basic ones), for the AI to build sentences from."""
    seen = (await session.scalars(select(DeWord.de).where(DeWord.box > 0).order_by(func.random()).limit(n))).all()
    if len(seen) >= n // 2:
        return list(seen)
    more = await session.scalars(
        select(DeWord.de).where(DeWord.level <= min(level, WORD_LEVEL_MAX)).order_by(func.random()).limit(n)
    )
    return list(dict.fromkeys([*seen, *more.all()]))[:n]


# --- choosing and making ----------------------------------------------------------------------------------------


def _kind_where(kind: str) -> list[Any]:
    """SQL side of ``make.fits``: the words of the right kind are looked at, not only the first ones of the list."""
    if kind == "article":
        return [DeWord.pos == "noun", DeWord.article.is_not(None)]
    if kind == "plural":
        return [DeWord.pos == "noun", DeWord.plural.is_not(None), DeWord.plural != ""]
    if kind == "conj":
        return [DeWord.pos == "verb", DeWord.forms.is_not(None)]
    if kind == "spell":
        return [DeWord.pos.in_(("noun", "verb", "adj", "adv"))]
    return []


async def choose_word(session: AsyncSession, kind: str, level: int, now: datetime, rnd: random.Random) -> DeWord | None:
    """A word for an exercise of type ``kind``: one due for repetition (``DUE_SHARE`` of the time when there is one),
    else a new one of the owner's level, else any seen word."""
    word_level = min(level, WORD_LEVEL_MAX)
    kind_where = _kind_where(kind)
    due = (
        await session.scalars(
            select(DeWord).where(DeWord.box > 0, DeWord.due_at <= now, *kind_where).order_by(DeWord.due_at).limit(30)
        )
    ).all()
    fresh = (
        await session.scalars(
            select(DeWord)
            .where(DeWord.box == 0, DeWord.level <= word_level, *kind_where)
            .order_by(DeWord.level, DeWord.id)
            .limit(60)
        )
    ).all()
    due_fit = [w for w in due if fits(kind, w)]
    fresh_fit = [w for w in fresh if fits(kind, w)]
    if due_fit and (not fresh_fit or rnd.random() < DUE_SHARE):
        return due_fit[0]
    if fresh_fit:
        return rnd.choice(fresh_fit[:10])  # the first new words, not always the very first
    seen_q = select(DeWord).where(DeWord.box > 0, *kind_where).order_by(func.random()).limit(30)
    seen = (await session.scalars(seen_q)).all()
    seen_fit = [w for w in seen if fits(kind, w)]
    return seen_fit[0] if seen_fit else None


async def word_exercise(
    session: AsyncSession, kind: str, level: int, now: datetime, rnd: random.Random
) -> tuple[dict[str, Any], DeWord] | None:
    word = await choose_word(session, kind, level, now, rnd)
    if word is None:
        return None
    pool = (
        await session.scalars(
            select(DeWord)
            .where(DeWord.pos == word.pos, DeWord.id != word.id, DeWord.level <= max(word.level, 1) + 1)
            .order_by(func.random())
            .limit(POOL_SIZE)
        )
    ).all()
    return build_word(kind, word, pool, rnd), word


def new_exercise(kind: str, data: dict[str, Any], origin: str, *, word_id: int | None = None) -> DeExercise:
    return DeExercise(type=kind, level=TYPES[kind], word_id=word_id, data=data, status=PENDING, origin=origin)


# --- the queue --------------------------------------------------------------------------------------------------


async def defer_pending(session: AsyncSession, now: datetime) -> int:
    """Exercises still waiting for an answer go to the queue (not answered before the next one)."""
    result = await session.execute(
        update(DeExercise).where(DeExercise.status == PENDING).values(status=QUEUED, retry_at=now)
    )
    return result.rowcount or 0


async def next_queued(session: AsyncSession, now: datetime) -> DeExercise | None:
    return await session.scalar(
        select(DeExercise)
        .where(DeExercise.status == QUEUED, DeExercise.retry_at <= now)
        .order_by(DeExercise.retry_at, DeExercise.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


@dataclass(frozen=True)
class QueueCount:
    total: int
    ready: int  # may be asked now


async def queue_count(session: AsyncSession, now: datetime) -> QueueCount:
    row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(DeExercise.retry_at <= now),
            ).where(DeExercise.status == QUEUED)
        )
    ).one()
    return QueueCount(int(row[0] or 0), int(row[1] or 0))


async def by_message(session: AsyncSession, message_id: int) -> DeExercise | None:
    """The exercise sent in ``message_id`` — also an earlier message of an exercise sent again from the queue
    (``data["messages"]``)."""
    return await session.scalar(
        select(DeExercise)
        .where(or_(DeExercise.message_id == message_id, DeExercise.data["messages"].contains([message_id])))
        .order_by(DeExercise.id.desc())
        .limit(1)
    )


def resend(ex: DeExercise, now: datetime) -> None:
    """``ex`` (from the queue) is being sent again: waiting for an answer, its last message kept in
    ``data["messages"]`` (a reply to it still finds the exercise)."""
    if ex.message_id is not None:
        data = dict(ex.data or {})
        data["messages"] = [*(data.get("messages") or []), ex.message_id][-10:]
        ex.data = data
    ex.status, ex.origin, ex.message_id, ex.sent_at, ex.answered_at = PENDING, "queue", None, now, None


async def pending_since(session: AsyncSession, since: datetime | None) -> DeExercise | None:
    """The latest exercise waiting for an answer that was sent after ``since`` (the mode was switched on)."""
    if since is None:
        return None
    return await session.scalar(
        select(DeExercise)
        .where(DeExercise.status == PENDING, DeExercise.sent_at >= since - timedelta(seconds=5))
        .order_by(DeExercise.sent_at.desc(), DeExercise.id.desc())
        .limit(1)
    )


# --- answers ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Answered:
    verdict: Verdict
    new_level: int | None  # the owner reached this level with this answer


async def record_answer(
    session: AsyncSession, ex: DeExercise, verdict: Verdict, prefs: Prefs, now: datetime
) -> Answered:
    """Store the answer: the exercise is done (right / almost) or back in the queue for ``RETRY_AFTER`` (wrong); the
    word moves in its Leitner box; the level rule is checked."""
    ok = verdict.ok
    ex.attempts = (ex.attempts or 0) + 1
    ex.result = verdict.result
    ex.answered_at = now
    ex.status = DONE if ok else QUEUED
    ex.retry_at = None if ok else now + RETRY_AFTER
    session.add(DeAnswer(exercise_id=ex.id, level=ex.level, result=verdict.result, created_at=now))
    if ex.word_id is not None:
        word = await session.get(DeWord, ex.word_id, with_for_update=True)
        if word is not None:
            word.box, word.due_at = leitner(word.box, ok, now)
            word.last_at = now
            if ok:
                word.right_count += 1
            else:
                word.wrong_count += 1
    await session.flush()
    new_level = None
    if ex.level == prefs.de_level and prefs.de_level < max(TYPES.values()):
        window = select(DeAnswer.result).where(DeAnswer.level == prefs.de_level)
        level_at = await level_changed_at(session)
        if level_at is not None:
            window = window.where(DeAnswer.created_at > level_at)
        results = (
            await session.scalars(window.order_by(DeAnswer.created_at.desc(), DeAnswer.id.desc()).limit(LEVEL_WINDOW))
        ).all()
        if level_up(results):
            new_level = prefs.de_level + 1
    return Answered(verdict, new_level)


async def level_changed_at(session: AsyncSession) -> datetime | None:
    value = await app_state.get(session, LEVEL_AT_KEY)
    try:
        at = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return at if at is not None and at.tzinfo is not None else None


async def mark_level_changed(session: AsyncSession, now: datetime) -> None:
    """The level was changed (by hand or by the level rule): the next level-up counts only answers after ``now``."""
    await app_state.put(session, LEVEL_AT_KEY, now.isoformat())


async def locked_prefs(session: AsyncSession, owner_id: int) -> None:
    """Lock the owner's settings row till the end of the transaction: read-modify-write of the prefs (a level-up,
    a button in /de) does not lose a change made meanwhile."""
    await session.execute(select(UserSettings.owner_id).where(UserSettings.owner_id == owner_id).with_for_update())


# --- automatic exercises -----------------------------------------------------------------------------------------


def slot_key(day: str, at: time) -> str:
    """``once_keys`` marker of the automatic exercise of local day ``day`` at ``at`` (the scheduler)."""
    return f"de:{day}:{at.strftime('%H%M')}"


def passed_slots(prefs: Prefs, now: datetime, *, skip_quiet: bool = False) -> list[str]:
    """Markers of today's exercise times already gone, in time order (``skip_quiet``: without the times inside the
    quiet hours — no exercise is sent for them)."""
    tz = prefs.zone
    today = now.astimezone(tz).date()
    out = []
    for at in sorted(prefs.de_times):
        moment = timeresolve.localize(today, at, tz)
        if moment <= now and not (skip_quiet and quiet.in_quiet_hours(moment, prefs)):
            out.append(slot_key(today.isoformat(), at))
    return out


async def mark_passed_slots(session: AsyncSession, prefs: Prefs, now: datetime) -> None:
    """Today's times already gone count as sent: enabling the exercises in the evening does not send the morning one."""
    for key in passed_slots(prefs, now):
        await try_once(session, key)


# --- statistics -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stats:
    words: int
    learned: int  # box >= LEARNED_BOX
    new_left: int  # never asked, of the owner's level
    queue: QueueCount
    week_right: int
    week_total: int
    streak: int  # days in a row with at least one answer, up to today (or yesterday)
    answered_today: int


async def stats(session: AsyncSession, prefs: Prefs, now: datetime) -> Stats:
    word_level = min(prefs.de_level, WORD_LEVEL_MAX)
    words_row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(DeWord.box >= LEARNED_BOX),
                func.count().filter(DeWord.box == 0, DeWord.level <= word_level),
            ).select_from(DeWord)
        )
    ).one()
    week = (
        await session.execute(
            select(func.count(), func.count().filter(DeAnswer.result != "wrong")).where(
                DeAnswer.created_at >= now - timedelta(days=7)
            )
        )
    ).one()
    tz = prefs.zone
    days_q = select(DeAnswer.created_at).where(DeAnswer.created_at >= now - timedelta(days=400))
    days = {dt.astimezone(tz).date() for dt in (await session.scalars(days_q)).all()}
    today = now.astimezone(tz).date()
    today_count = await session.scalar(select(func.count()).where(DeAnswer.created_at >= _day_start(today, prefs)))
    return Stats(
        words=int(words_row[0] or 0),
        learned=int(words_row[1] or 0),
        new_left=int(words_row[2] or 0),
        queue=await queue_count(session, now),
        week_right=int(week[1] or 0),
        week_total=int(week[0] or 0),
        streak=streak(days, today),
        answered_today=int(today_count or 0),
    )


def streak(days: set[date], today: date) -> int:
    """Days in a row with answers, ending today or yesterday (today may still come)."""
    day = today if today in days else today - timedelta(days=1)
    count = 0
    while day in days:
        count += 1
        day -= timedelta(days=1)
    return count


def _day_start(day: date, prefs: Prefs) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=prefs.zone)
