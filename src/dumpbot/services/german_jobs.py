"""Job handlers of the German exercises (docs/features/german.md §2.7):

- ``de_send`` ``{origin}``: the next exercise — from the queue (``origin="queue"``; ``"next"`` = the queue if it has a
  ready one, else a new one; an automatic one when more than ``QUEUE_FIRST`` wait) or a new one. Exercises still
  waiting for an answer go to the queue first (not answered before the next one).
- ``de_answer`` ``{text, message_id, exercise_id?, since?}``: a typed answer — to the exercise replied to, else to the
  latest one waiting that was sent after the German mode was switched on (``since``), else free practice.
- ``de_free`` ``{text, message_id}``: free practice — German is checked, Russian translated (the AI).
- ``de_vocab`` ``{}``: more vocabulary from the AI.

The AI is optional: without it (budget, outage) the exercises of levels 4–5 are replaced by vocabulary ones, and an
answer that only the AI could judge waits in the queue.
"""

from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from dumpbot import clock
from dumpbot.ai import german as ai_german
from dumpbot.ai.client import AIError
from dumpbot.bot import german_views as gv
from dumpbot.bot import sender
from dumpbot.db.models import DeExercise
from dumpbot.domain.german.check import Verdict
from dumpbot.domain.german.make import (
    AI_TYPES,
    build_grammar,
    build_sentence,
    fallback_type,
    judge,
    pick_type,
    word_types,
)
from dumpbot.services import german, usage
from dumpbot.services.settings_repo import save_prefs

if TYPE_CHECKING:
    from dumpbot.context import AppContext
    from dumpbot.domain.prefs import Prefs

log = logging.getLogger(__name__)

NO_AI_RETRY_MIN: Final = 60  # an answer the AI could not judge: the exercise is asked again after this


async def _prefs(ctx: AppContext) -> Prefs:
    async with ctx.sessionmaker() as session:
        prefs = await ctx.prefs(session)
        await session.commit()
    return prefs


async def _ai_ok(ctx: AppContext, prefs: Prefs, now: datetime) -> bool:
    """The AI may be paid for (the month's budget is not used up)."""
    try:
        return not (await usage.job_budget(ctx.autocommit, prefs, now)).exhausted
    except Exception as e:
        log.warning("budget not read: %s", type(e).__name__)
        return False


async def _say(ctx: AppContext, text: str, *, reply_to: int | None = None, markup: Any = None) -> int | None:
    try:
        return await sender.send(ctx, text, markup, reply_to=reply_to, purpose=sender.PURPOSE_DE_REPLY)
    except Exception as e:
        log.warning("german message not sent: %s", type(e).__name__)
        return None


# --- de_send ----------------------------------------------------------------------------------------------------


async def handle_send(ctx: AppContext, payload: dict[str, Any]) -> None:
    origin = str(payload.get("origin") or "demand")
    prefs = await _prefs(ctx)
    now = clock.utcnow()
    rnd = random.Random()
    ex: DeExercise | None = None
    async with ctx.sessionmaker() as session:
        await german.seed(session)
        await german.defer_pending(session, now)
        count = await german.queue_count(session, now)
        from_queue = origin in ("queue", "next") or (origin == "auto" and count.ready > german.QUEUE_FIRST)
        if from_queue:
            ex = await german.next_queued(session, now)
            if ex is not None:
                german.resend(ex, now)
        await session.commit()
    created = ex is None
    if ex is None and origin == "queue":
        text = gv.EMPTY_QUEUE if not count.total else gv.QUEUE_WAIT.format(n=count.total)
        await _say(ctx, text, markup=gv.free_markup())
        return
    if ex is None:
        ex = await _new_exercise(ctx, prefs, "auto" if origin == "auto" else "demand", now, rnd)
        if ex is None:
            await _say(ctx, gv.NO_WORDS)
            return
    text, markup = gv.exercise_view(ex, auto=origin == "auto")
    try:
        message_id = await sender.send(ctx, text, markup, purpose=sender.PURPOSE_DE_TASK)
    except Exception:
        # Not sent: a new exercise is dropped (the retry makes another one), one from the queue goes back to it.
        async with ctx.sessionmaker() as session:
            row = await session.get(DeExercise, ex.id)
            if row is not None and row.status == german.PENDING:
                if created and not row.attempts:
                    await session.delete(row)
                else:
                    row.status, row.retry_at = german.QUEUED, now
            await session.commit()
        raise
    try:  # sent: a database error here must not make the job send it again
        async with ctx.sessionmaker() as session:
            row = await session.get(DeExercise, ex.id)
            if row is not None:
                row.message_id, row.sent_at = message_id, clock.utcnow()
            await session.commit()
    except Exception as e:
        log.warning("german exercise %s: message id not stored: %s", ex.id, type(e).__name__)
    log.info("german exercise %s (%s, %s) sent", ex.id, ex.type, origin)


async def _new_exercise(
    ctx: AppContext, prefs: Prefs, origin: str, now: datetime, rnd: random.Random
) -> DeExercise | None:
    kind = pick_type(prefs.de_level, rnd)
    data: dict[str, Any] | None = None
    word_id: int | None = None
    if kind in AI_TYPES:
        data = await _ai_exercise(ctx, prefs, kind, now, rnd)
        if data is None:
            kind = fallback_type(prefs.de_level, rnd)
    async with ctx.sessionmaker() as session:
        if data is None:
            kinds = [kind] + [k for k in word_types() if k != kind and german.TYPES[k] <= prefs.de_level]
            for candidate in kinds:
                made = await german.word_exercise(session, candidate, prefs.de_level, now, rnd)
                if made is not None:
                    kind, (data, word) = candidate, made
                    word_id = word.id
                    break
        if data is None:
            return None
        ex = german.new_exercise(kind, data, origin, word_id=word_id)
        ex.sent_at = now
        session.add(ex)
        await session.commit()
    return ex


async def _ai_exercise(
    ctx: AppContext, prefs: Prefs, kind: str, now: datetime, rnd: random.Random
) -> dict[str, Any] | None:
    if not await _ai_ok(ctx, prefs, now):
        return None
    try:
        if kind == "grammar":
            g = await ai_german.make_grammar(ctx.ai, ctx.settings, rnd)
            if not g.answers or "___" not in g.question:
                return None
            return build_grammar(g.question, g.hint, g.answers, g.explanation)
        async with ctx.autocommit() as session:
            words = await german.sample_words(session, prefs.de_level)
        pair = await ai_german.make_sentence(ctx.ai, ctx.settings, words, rnd)
        return build_sentence(kind, pair.de, pair.ru, rnd)
    except AIError as e:
        log.warning("german %s exercise not made by the AI: %s", kind, type(e).__name__)
        return None


# --- de_answer --------------------------------------------------------------------------------------------------


async def handle_answer(ctx: AppContext, payload: dict[str, Any]) -> None:
    text = str(payload.get("text") or "")
    message_id = int(payload["message_id"])
    prefs = await _prefs(ctx)
    now = clock.utcnow()
    async with ctx.autocommit() as session:
        if payload.get("exercise_id"):
            ex = await session.get(DeExercise, int(payload["exercise_id"]))
        else:
            ex = await german.pending_since(session, _time(payload.get("since")))
    if ex is None:
        await free_practice(ctx, text, message_id, prefs, now)
        return
    if ex.status == german.DONE or ex.answered_at is not None:
        await _say(ctx, gv.already(ex.status == german.DONE), reply_to=message_id, markup=gv.free_markup())
        return
    verdict, need_ai = judge(ex.data or {}, text)
    explanation: str | None = None
    if need_ai:
        checked = await _ai_check(ctx, prefs, ex, text, now)
        if checked is None:
            if not verdict.ok:  # only the AI could tell: ask again later, not counted
                await _requeue(ctx, ex.id, now)
                await _say(ctx, gv.NO_AI, reply_to=message_id, markup=gv.free_markup())
                return
        else:
            verdict, explanation = checked
    await finish_answer(ctx, ex.id, verdict, prefs, now, reply_to=message_id, explanation=explanation, answer=text)


async def _ai_check(
    ctx: AppContext, prefs: Prefs, ex: DeExercise, text: str, now: datetime
) -> tuple[Verdict, str | None] | None:
    if not await _ai_ok(ctx, prefs, now):
        return None
    try:
        out = await ai_german.check_answer(ctx.ai, ctx.settings, ex.data or {}, text)
    except AIError as e:
        log.warning("german answer not checked by the AI: %s", type(e).__name__)
        return None
    expected = (ex.data or {}).get("expected") or [""]
    shown = out.correct.strip() or str(expected[0])
    return Verdict(out.verdict, shown), out.explanation.strip() or None


async def _requeue(ctx: AppContext, exercise_id: int, now: datetime) -> None:
    async with ctx.sessionmaker() as session:
        row = await session.get(DeExercise, exercise_id, with_for_update=True)
        if row is not None and row.status != german.DONE:
            row.status, row.retry_at = german.QUEUED, now + timedelta(minutes=NO_AI_RETRY_MIN)
        await session.commit()


async def finish_answer(
    ctx: AppContext,
    exercise_id: int,
    verdict: Verdict,
    prefs: Prefs,
    now: datetime,
    *,
    reply_to: int | None,
    explanation: str | None = None,
    answer: str | None = None,
) -> german.QueueCount | None:
    """Record the answer and reply with the verdict (``reply_to`` None: the caller shows it). Returns the queue count
    after it, None when the exercise had been answered meanwhile."""
    async with ctx.sessionmaker() as session:
        ex = await session.get(DeExercise, exercise_id, with_for_update=True)
        if ex is None or ex.status == german.DONE or ex.answered_at is not None:  # answered meanwhile
            await session.commit()
            if reply_to is not None:
                await _say(ctx, gv.already(ex is None or ex.status == german.DONE), reply_to=reply_to)
            return None
        await german.locked_prefs(session, ctx.owner_id)
        prefs = await ctx.prefs(session)  # the current level (a button in /de or another answer may have changed it)
        answered = await german.record_answer(session, ex, verdict, prefs, now)
        if answered.new_level is not None:
            prefs = prefs.model_copy(update={"de_level": answered.new_level})
            await save_prefs(session, ctx.owner_id, prefs)
            await german.mark_level_changed(session, now)
        queue = await german.queue_count(session, now)
        await session.commit()
    if answered.new_level is not None:
        ctx.forget_prefs()
    if reply_to is not None:
        text = gv.verdict_text(verdict, ex, explanation=explanation, answer=answer)
        await _say(ctx, text, reply_to=reply_to, markup=gv.next_markup(ex.id, queue))
    if answered.new_level is not None:
        await _say(ctx, gv.level_up_text(answered.new_level))
    return queue


# --- free practice, vocabulary -----------------------------------------------------------------------------------


async def handle_free(ctx: AppContext, payload: dict[str, Any]) -> None:
    prefs = await _prefs(ctx)
    await free_practice(ctx, str(payload.get("text") or ""), int(payload["message_id"]), prefs, clock.utcnow())


async def free_practice(ctx: AppContext, text: str, message_id: int, prefs: Prefs, now: datetime) -> None:
    if not text.strip():
        return
    if not await _ai_ok(ctx, prefs, now):
        await _say(ctx, gv.BUDGET_OUT, reply_to=message_id, markup=gv.free_markup())
        return
    try:
        out = await ai_german.free_practice(ctx.ai, ctx.settings, text)
    except AIError as e:
        log.warning("german free practice failed: %s", type(e).__name__)
        await _say(ctx, gv.NO_AI_FREE, reply_to=message_id, markup=gv.free_markup())
        return
    reply = gv.free_text(out.lang, out.ok, out.german, out.russian, out.explanation)
    await _say(ctx, reply, reply_to=message_id, markup=gv.free_markup())


async def handle_vocab(ctx: AppContext, payload: dict[str, Any]) -> None:
    prefs = await _prefs(ctx)
    now = clock.utcnow()
    if not await _ai_ok(ctx, prefs, now):
        await _say(ctx, gv.BUDGET_OUT)
        return
    async with ctx.autocommit() as session:
        known = await german.known_words(session)
    try:
        words = await ai_german.new_words(ctx.ai, ctx.settings, known, prefs.de_level)
    except AIError as e:
        log.warning("german vocabulary not made: %s", type(e).__name__)
        await _say(ctx, gv.NO_AI_FREE)
        return
    async with ctx.sessionmaker() as session:
        added = await german.add_words(session, [w.model_dump() for w in words], prefs.de_level)
        await session.commit()
    log.info("german vocabulary: %d new word(s)", added)
    await _say(ctx, gv.vocab_added(added))


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


HANDLERS: Final = {
    "de_send": handle_send,
    "de_answer": handle_answer,
    "de_free": handle_free,
    "de_vocab": handle_vocab,
}
