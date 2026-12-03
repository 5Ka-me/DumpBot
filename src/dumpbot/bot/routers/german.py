"""German exercises in the chat (docs/features/german.md §2.7): ``/de``, the exercise buttons (``DeCb``) and the
typed answers the capture router hands over (``answer_text``, ``set_times``).

Buttons answer at once (no AI); typed answers, new exercises, free practice and new vocabulary are jobs
(``services.german_jobs``). Pressing ▶️ / 📚 / ➡️ or an option switches the German mode on (``services.modes``).
"""

from __future__ import annotations

import logging
import re
from datetime import time
from typing import TYPE_CHECKING, Final

from aiogram import F, Router
from aiogram.types import CallbackQuery, ForceReply, Message

from dumpbot import clock
from dumpbot.bot import german_views as gv
from dumpbot.bot import sender
from dumpbot.bot.cbdata import DE_ACTIONS, DeCb
from dumpbot.db.models import DeExercise
from dumpbot.domain.german.make import MAX_LEVEL, option_verdict
from dumpbot.domain.modes import DEFAULT_MODE
from dumpbot.services import german, modes
from dumpbot.services.german_jobs import finish_answer
from dumpbot.services.settings_repo import save_prefs
from dumpbot.workers import jobs

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from dumpbot.context import AppContext
    from dumpbot.domain.prefs import Prefs

log = logging.getLogger(__name__)

ENABLED: Final = "🎉 Автозадания включены: {times}. Отвечай reply на задание или кнопками."
_TIME_RE: Final = re.compile(r"(\d{1,2})(?:[:.](\d{2}))?")
MAX_TIMES: Final = 6


def make_router() -> Router:
    router = Router(name="german")
    router.callback_query.register(on_de, DeCb.filter(F.a.in_(DE_ACTIONS)))
    return router


async def enqueue_send(ctx: AppContext, origin: str, *, key: str | None = None) -> None:
    async with ctx.sessionmaker() as session:
        await jobs.enqueue(session, "de_send", {"origin": origin}, dedupe_key=key)
        await session.commit()
    ctx.jobs_wakeup.set()


# --- /de --------------------------------------------------------------------------------------------------------


async def cmd_de(message: Message, ctx: AppContext) -> None:
    now = clock.utcnow()
    note = None
    async with ctx.sessionmaker() as session:
        await german.seed(session)
        prefs = await ctx.prefs(session)
        if not prefs.de_enabled and await jobs.try_once(session, "de:first"):
            prefs = prefs.model_copy(update={"de_enabled": True})
            await save_prefs(session, ctx.owner_id, prefs)
            await german.mark_passed_slots(session, prefs, now)
            note = ENABLED.format(times=", ".join(t.strftime("%H:%M") for t in sorted(prefs.de_times)))
        stats = await german.stats(session, prefs, now)
        await session.commit()
    if note:
        ctx.forget_prefs()
        ctx.scheduler_wakeup.set()
    text, markup = gv.menu_view(prefs, stats)
    await sender.send(ctx, f"{note}\n\n{text}" if note else text, markup, purpose=sender.PURPOSE_DE_MENU)


async def _menu(ctx: AppContext, callback: CallbackQuery) -> None:
    now = clock.utcnow()
    async with ctx.sessionmaker() as session:
        prefs = await ctx.prefs(session)
        stats = await german.stats(session, prefs, now)
        await session.commit()
    text, markup = gv.menu_view(prefs, stats)
    if callback.message is not None:
        await sender.edit(ctx, callback.message.message_id, text, markup)


async def _change_prefs(ctx: AppContext, **values: object) -> Prefs:
    now = clock.utcnow()
    async with ctx.sessionmaker() as session:
        await german.locked_prefs(session, ctx.owner_id)
        old = await ctx.prefs(session)
        prefs = old.model_copy(update=values)
        await save_prefs(session, ctx.owner_id, prefs)
        if prefs.de_enabled and values.keys() & {"de_enabled", "de_times", "tz"}:
            await german.mark_passed_slots(session, prefs, now)  # a time already gone today is not sent now
        if prefs.de_level != old.de_level:
            await german.mark_level_changed(session, now)
        await session.commit()
    ctx.forget_prefs()
    ctx.scheduler_wakeup.set()
    return prefs


# --- buttons ----------------------------------------------------------------------------------------------------


async def on_de(callback: CallbackQuery, callback_data: DeCb, ctx: AppContext) -> None:
    a = callback_data.a
    now = clock.utcnow()
    message_id = callback.message.message_id if callback.message is not None else None
    if a in ("go", "q"):
        await modes.switch(ctx, "de", now)
        await enqueue_send(ctx, "demand" if a == "go" else "queue", key=f"de-cb:{callback.id}")
        await callback.answer()
        return
    if a == "more":
        await modes.switch(ctx, "de", now)
        async with ctx.autocommit() as session:
            prev = await session.get(DeExercise, callback_data.id)
        origin = "next" if prev is not None and prev.origin == "queue" else "demand"
        await enqueue_send(ctx, origin, key=f"de-cb:{callback.id}")
        await _drop_buttons(ctx, callback)
        await callback.answer()
        return
    if a == "opt":
        await _option(ctx, callback, callback_data, now)
        return
    if a == "later":
        await _later(ctx, callback, callback_data.id, now)
        return
    if a == "stop":
        await modes.leave(ctx, now)
        await _drop_buttons(ctx, callback)
        await callback.answer(gv.STOPPED)
        return
    if a == "auto":
        async with ctx.autocommit() as session:
            enabled = (await ctx.prefs(session)).de_enabled
        prefs = await _change_prefs(ctx, de_enabled=not enabled)
        await _menu(ctx, callback)
        if enabled:
            await callback.answer("🔕 Автозадания выключены")
        elif not prefs.de_times:
            await callback.answer("🔔 Включены, но время не задано — нажми 🕒 Время", show_alert=True)
        else:
            await callback.answer("🔔 Автозадания включены")
        return
    if a in ("up", "down"):
        async with ctx.autocommit() as session:
            level = (await ctx.prefs(session)).de_level
        level = min(level + 1, MAX_LEVEL) if a == "up" else max(level - 1, 1)
        await _change_prefs(ctx, de_level=level)
        await _menu(ctx, callback)
        await callback.answer(f"Уровень {level}")
        return
    if a == "vocab":
        async with ctx.sessionmaker() as session:
            await jobs.enqueue(session, "de_vocab", {}, dedupe_key=f"de-cb:{callback.id}")
            await session.commit()
        ctx.jobs_wakeup.set()
        await callback.answer(gv.VOCAB_STARTED)
        return
    if a == "time":
        await sender.send(
            ctx,
            gv.TIMES_PROMPT,
            ForceReply(input_field_placeholder="9:30 13 19"),
            purpose=sender.PURPOSE_DE_TIMES,
        )
        await callback.answer()
        return
    if a == "menu" and message_id is not None:
        await _menu(ctx, callback)
    await callback.answer()


async def _option(ctx: AppContext, callback: CallbackQuery, data: DeCb, now: datetime) -> None:
    async with ctx.autocommit() as session:
        ex = await session.get(DeExercise, data.id)
        prefs = await ctx.prefs(session)
    if ex is None:
        await callback.answer("Задание не найдено")
        return
    if ex.status == german.DONE or ex.answered_at is not None:
        await callback.answer(gv.already(ex.status == german.DONE))
        return
    await modes.switch(ctx, "de", now)
    verdict = option_verdict(ex.data or {}, data.v)
    queue = await finish_answer(ctx, ex.id, verdict, prefs, now, reply_to=None)
    if queue is None:
        await callback.answer(gv.ALREADY_DONE)
        return
    async with ctx.autocommit() as session:
        fresh = await session.get(DeExercise, ex.id)
    text, markup = gv.answered_view(fresh or ex, verdict, queue)
    if callback.message is not None:
        await sender.edit(ctx, callback.message.message_id, text, markup)
    await callback.answer("✅" if verdict.ok else "❌")


async def _later(ctx: AppContext, callback: CallbackQuery, exercise_id: int, now: datetime) -> None:
    async with ctx.sessionmaker() as session:
        ex = await session.get(DeExercise, exercise_id, with_for_update=True)
        pending = ex is not None and ex.status == german.PENDING and ex.answered_at is None
        if pending:
            ex.status, ex.retry_at = german.QUEUED, now
        await session.commit()
    if ex is None or not pending:
        await _drop_buttons(ctx, callback)
        if ex is None:
            await callback.answer("Задание не найдено")
        elif ex.status == german.DONE:
            await callback.answer(gv.ALREADY_DONE)
        else:
            await callback.answer("Уже в очереди")
        return
    if callback.message is not None:
        text = "\n".join(gv.question_lines(ex))
        await sender.edit(ctx, callback.message.message_id, f"{text}\n\n⏭ Отложено в очередь.", None)
    await callback.answer("⏭ В очереди")


async def _drop_buttons(ctx: AppContext, callback: CallbackQuery) -> None:
    message = callback.message
    if message is None:
        return
    try:
        await ctx.bot.edit_message_reply_markup(chat_id=ctx.chat_id, message_id=message.message_id, reply_markup=None)
    except Exception as e:  # cosmetic
        log.info("buttons not removed: %s", type(e).__name__)


# --- typed text from the capture router ------------------------------------------------------------------------


async def answer_text(
    ctx: AppContext, message: Message, text: str, *, exercise_id: int | None = None, since: datetime | None = None
) -> None:
    """A typed message of the German mode: the answer to ``exercise_id`` (a reply to it) or to the latest exercise
    sent after ``since``, else free practice (job ``de_answer``)."""
    payload: dict[str, object] = {"text": text, "message_id": message.message_id}
    if exercise_id is not None:
        payload["exercise_id"] = exercise_id
    if since is not None:
        payload["since"] = since.isoformat()
    async with ctx.sessionmaker() as session:
        await jobs.enqueue(session, "de_answer", payload, dedupe_key=f"de-msg:{message.message_id}")
        await session.commit()
    ctx.jobs_wakeup.set()
    await sender.react(ctx, message.message_id, sender.REACT_SEEN)


async def exercise_of(session: AsyncSession, message_id: int) -> int | None:
    ex = await german.by_message(session, message_id)
    return ex.id if ex is not None else None


def parse_times(text: str) -> list[time] | None:
    """ "9:30 13 19" -> [09:30, 13:00, 19:00]; "-" or nothing -> []; None when something is not a time."""
    text = text.strip()
    if text.lower().strip(" .!") in ("", "-", "—", "нет"):
        return []
    out: list[time] = []
    for token in re.split(r"[\s,;]+", text):
        if not token:
            continue
        m = _TIME_RE.fullmatch(token)
        if m is None:
            return None
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if hour > 23 or minute > 59:
            return None
        at = time(hour, minute)
        if at not in out:
            out.append(at)
    return sorted(out)[:MAX_TIMES]


async def set_times(ctx: AppContext, message: Message) -> None:
    times = parse_times(message.text or "")
    if times is None:
        await sender.send(
            ctx, "🤷 Не понял время. Пример: <code>9:30 13 19</code>", reply_to=message.message_id, purpose="notice"
        )
        return
    prefs = await _change_prefs(ctx, de_times=times)
    await sender.send(ctx, gv.times_saved(prefs), reply_to=message.message_id, purpose="notice")


async def switch_only(ctx: AppContext, message: Message, mode: str) -> None:
    """A message that was nothing but a mode hashtag: say which mode is on (``#de`` also sends an exercise)."""
    text = gv.mode_text(mode)
    if text:
        await sender.send(ctx, text, reply_to=message.message_id, purpose="notice")
    if mode == "de":
        await enqueue_send(ctx, "demand", key=f"de-msg:{message.message_id}")
    elif mode == DEFAULT_MODE:
        await sender.react(ctx, message.message_id, sender.REACT_SAVED)
