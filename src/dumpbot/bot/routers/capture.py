"""Catch-all: every other owner message is saved as a raw message and queued for AI processing.

Fast and AI-free: save (idempotent per chat/message id) + enqueue in one transaction -> react 👀 -> wake the job
worker. A leading "?" forces query mode (the text is stored as is; the processor strips the "?"). A reply goes by
what it answers (``reply_target``):
- a bot message linked to an item (card, reminder, "🎤 Не разобрал" after a voice reply) -> an edit of that item
  (job "edit"); a reminder's (and that "Не разобрал"'s) instance goes with it: "готово" to the 18:00 reminder of
  "в 9:00 и 18:00" is about the 18:00 one;
- the owner's own message (or the bot's "📲 …" echo of a Shortcut text, which stands in for it) -> an edit of the item
  saved from it; several items -> "Какую запись изменить?";
- the clarifying question 🤔 (text) -> its answer (job "clarify", like an option button);
- "Какую запись изменить?" with a number -> that item (job "edit", like its button);
- the /search prompt (text) -> the search; the /ask prompt -> the question (query mode);
- a German exercise (text) -> its answer; a verdict / free practice answer -> a message of the German mode; the
  times prompt -> the times (docs/features/german.md §2).
Any other message goes by the bot mode (``route_mode``, docs/features/german.md §1): a mode hashtag switches it, the
German mode hands text to the exercises, "reminder" / "dump" are stored with the message for the processor.
An answer that no longer applies (the question was answered with a button) is saved like any message. Edited
messages are not handled at all (editing the source message in Telegram does not change the item).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from aiogram import F, Router
from aiogram.enums import ChatType, ContentType
from aiogram.types import Message

from dumpbot import clock
from dumpbot.bot import sender, views
from dumpbot.bot.routers import commands, german
from dumpbot.domain import modes
from dumpbot.services import ingest, query
from dumpbot.services import modes as mode_svc
from dumpbot.workers import jobs

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from dumpbot.context import AppContext
    from dumpbot.db.models import RawMessage
    from dumpbot.dto import Row

log = logging.getLogger(__name__)

# Bot messages about one instance of their item: a reply to them is about that instance (the reminder of the 18:00 of
# a series, not this morning's), not just the item.
INSTANCE_PURPOSES: Final = frozenset({"reminder", sender.PURPOSE_UNHEARD})

# Content worth saving; service messages (pins, auto-delete timer changes…) are ignored. "unknown" (a type newer
# than this aiogram) is kept: better an "other" item than a lost message.
CONTENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        ContentType.TEXT,
        ContentType.PHOTO,
        ContentType.DOCUMENT,
        ContentType.VOICE,
        ContentType.AUDIO,
        ContentType.VIDEO,
        ContentType.VIDEO_NOTE,
        ContentType.ANIMATION,
        ContentType.STICKER,
        ContentType.LOCATION,
        ContentType.VENUE,
        ContentType.CONTACT,
        ContentType.POLL,
        ContentType.DICE,
        ContentType.STORY,
        ContentType.LIVE_PHOTO,
        ContentType.PAID_MEDIA,
        ContentType.CHECKLIST,
        ContentType.RICH_MESSAGE,
        ContentType.GAME,
        ContentType.UNKNOWN,
    }
)


@dataclass(frozen=True)
class Reply:
    """What a reply answers; the default (nothing) means a plain new message."""

    item_id: int | None = None  # edit this item (job "edit")
    occurrence_id: int | None = None  # ... this instance of it (a reply to its reminder)
    candidates: tuple[Row, ...] = ()  # the owner's own message gave several items: ask which one
    clarify_raw: int | None = None  # answer to the clarifying question about this raw message
    pick: tuple[int, int] | None = None  # (raw id of the edit, item id) picked from the candidates by number
    search: bool = False  # the /search prompt: the text is the search
    question: bool = False  # the /ask prompt: the message is a question
    de_exercise: int | None = None  # a German exercise: the text is its answer (docs/features/german.md §2.6)
    de_mode: bool = False  # a verdict / free practice answer: a message of the German mode
    de_times: bool = False  # the prompt for the times of the German exercises


def make_router() -> Router:
    router = Router(name="capture")
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.message.register(capture, F.content_type.in_(CONTENT_TYPES))
    return router


def is_force_query(message: Message) -> bool:
    return (message.text or message.caption or "").lstrip().startswith("?")


async def capture(message: Message, ctx: AppContext) -> None:
    async with ctx.sessionmaker() as session:
        reply = await reply_target(session, ctx, message)
        await session.commit()
    if await _german_reply(ctx, message, reply):
        return
    if reply.search:
        await commands.send_search(ctx, (message.text or "").strip())
        return
    if reply.clarify_raw is not None or reply.pick is not None:
        if await _answer(ctx, message, reply):
            return
    elif len(reply.candidates) > 1:
        await _ask_which(ctx, message, reply.candidates)
        return
    mode: dict[str, object] | None = None
    if reply.item_id is None and not reply.question and not reply.candidates:
        handled, mode = await route_mode(ctx, message)
        if handled:
            return
    await save(
        ctx,
        message,
        force_query=reply.question,
        reply_item_id=reply.item_id,
        reply_occurrence_id=reply.occurrence_id,
        mode=mode,
    )


async def _german_reply(ctx: AppContext, message: Message, reply: Reply) -> bool:
    """A reply to a German exercise / verdict / the times prompt (docs/features/german.md §2): handled here when it
    has text; anything else is a message of its own."""
    text = (message.text or "").strip()
    if not text or is_force_query(message):
        return False
    if reply.de_times:
        await german.set_times(ctx, message)
        return True
    if reply.de_exercise is None and not reply.de_mode:
        return False
    now = message_time(message)
    await mode_svc.switch(ctx, "de", now)
    answer = modes.strip_tags(text) or text
    if reply.de_exercise is not None:
        await german.answer_text(ctx, message, answer, exercise_id=reply.de_exercise)
    else:
        await german.answer_text(ctx, message, answer, since=await mode_svc.since(ctx, now))
    return True


async def route_mode(ctx: AppContext, message: Message) -> tuple[bool, dict[str, object] | None]:
    """The bot mode of a plain message (docs/features/german.md §1): a mode hashtag switches it, else the mode still on
    applies (its 5 minutes start again). German text goes to the exercises (handled: True); a voice note or a
    picture in the German mode leaves it. Returns (handled, the mode to store with the message)."""
    if is_force_query(message):  # a "?" question: outside the modes
        return False, None
    now = message_time(message)
    forwarded = message.forward_origin is not None
    text = message.text or message.caption or ""
    # Hashtags of a forwarded post are its author's, not a mode the owner chose.
    tagged = modes.Tagged(None, text) if forwarded else modes.parse(text)
    if tagged.mode is not None:
        await mode_svc.switch(ctx, tagged.mode, now)
        if tagged.only_tag and message.content_type == ContentType.TEXT:
            await german.switch_only(ctx, message, tagged.mode)
            return True, None
        mode, explicit = tagged.mode, True
    else:
        mode = await mode_svc.current(ctx, now)
        explicit = mode != modes.DEFAULT_MODE
        if explicit:
            await mode_svc.touch(ctx, now)
    if mode == "de":
        if message.content_type == ContentType.TEXT and tagged.text.strip() and not forwarded:
            await german.answer_text(ctx, message, tagged.text.strip(), since=await mode_svc.since(ctx, now))
            return True, None
        await mode_svc.leave(ctx, now)
        mode, explicit = modes.DEFAULT_MODE, False
    return False, {"mode": mode, "explicit": explicit}


def message_time(message: Message) -> datetime:
    """When the owner sent the message: the mode's 5 minutes run between the owner's messages, also for updates
    delivered late (after a downtime the pending ones arrive together)."""
    at = message.date
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return min(at, clock.utcnow())


async def save(
    ctx: AppContext,
    message: Message,
    *,
    force_query: bool = False,
    reply_item_id: int | None = None,
    reply_occurrence_id: int | None = None,
    mode: dict[str, object] | None = None,
) -> None:
    """Save the message (``?`` at the start forces query mode too), queue its job, react 👀, wake the worker.
    ``mode``: the bot mode it came in (``route_mode``)."""
    async with ctx.sessionmaker() as session:
        raw, created = await ingest.save_incoming(
            session,
            message,
            force_query=force_query or is_force_query(message),
            reply_item_id=reply_item_id,
            mode=mode,
        )
        if created:
            await ingest.enqueue_processing(session, raw, clock.utcnow(), occurrence_id=reply_occurrence_id)
        await session.commit()
    if not created:  # a redelivered update: it was queued (and reacted to) the first time
        log.info("message %s was already saved", message.message_id)
        return
    if not raw.media_group_id:  # its job ("message", or "edit" for a reply to a card) takes it as it is
        ctx.keep_fresh(raw)
    # The worker starts while the reaction is on its way; the job's own reaction waits for this one (a slow 👀 must
    # not replace its final 👌).
    seen = sender.react_soon(ctx, message.message_id, sender.REACT_SEEN)
    ctx.jobs_wakeup.set()
    await seen


async def reply_target(session: AsyncSession, ctx: AppContext, message: Message) -> Reply:
    """What the message replies to: an item (cards and reminders are recorded with their item; the owner's own
    message by the items saved from it), or a bot message waiting for an answer (``bot_messages.purpose``)."""
    replied = message.reply_to_message
    if replied is None:
        return Reply()
    if replied.from_user is not None and not replied.from_user.is_bot:
        rows = await query.items_of_raw(session, await ingest.message_raw_ids(session, ctx.chat_id, replied.message_id))
        if len(rows) == 1:
            return Reply(item_id=rows[0].item_id)
        return Reply(candidates=tuple(rows))
    row = await sender.lookup(session, ctx.chat_id, replied.message_id)
    if row is None:
        return Reply()
    if row.purpose == sender.PURPOSE_SHORTCUT and row.raw_message_id is not None:
        # The "📲 …" echo of a Shortcut text stands in for the owner's own message: a reply edits what it saved.
        rows = await query.items_of_raw(session, [row.raw_message_id])
        if len(rows) == 1:
            return Reply(item_id=rows[0].item_id)
        return Reply(candidates=tuple(rows))
    if row.purpose == sender.PURPOSE_DE_TASK:
        exercise_id = await german.exercise_of(session, replied.message_id)
        return Reply(de_exercise=exercise_id, de_mode=exercise_id is None)
    if row.purpose == sender.PURPOSE_DE_REPLY:
        return Reply(de_mode=True)
    if row.purpose == sender.PURPOSE_DE_TIMES:
        return Reply(de_times=True)
    if row.item_id is not None:
        occurrence_id = row.occurrence_id if row.purpose in INSTANCE_PURPOSES else None
        return Reply(item_id=row.item_id, occurrence_id=occurrence_id)
    if row.purpose == sender.PURPOSE_QUESTION:
        return Reply(question=True)
    text = (message.text or "").strip()
    if not text or is_force_query(message):  # a photo, a "?" question: a message of its own
        return Reply()
    if row.purpose == sender.PURPOSE_SEARCH:
        return Reply(search=True)
    if row.raw_message_id is None:
        return Reply()
    if row.purpose == sender.PURPOSE_ASK and await ingest.was_asked(session, row.raw_message_id):
        return Reply(clarify_raw=row.raw_message_id)
    if row.purpose == sender.PURPOSE_PICK:
        item_id = await ingest.picked_item(session, row.raw_message_id, text)
        if item_id is not None:
            return Reply(pick=(row.raw_message_id, item_id))
    return Reply()


async def _answer(ctx: AppContext, message: Message, reply: Reply) -> bool:
    """A typed answer to the bot's question or candidate list: queue the job its button would queue (same dedupe
    key: one answer wins), keep the reply as a done raw message, mark the answer on the question and react 👌.
    False when the question was answered already: the message is then saved as a new one."""
    text = (message.text or "").strip()
    if reply.clarify_raw is not None:
        raw_id = reply.clarify_raw
        kind, payload, key = "clarify", {"raw_id": raw_id, "option": text}, f"clarify:{raw_id}"
    elif reply.pick is not None:
        raw_id, item_id = reply.pick
        # The same key as PickCb's (not "edit:{raw_id}", which belongs to a reply-to-card job of that raw).
        kind, payload, key = "edit", {"raw_id": raw_id, "item_id": item_id}, f"pick:{raw_id}:{item_id}"
    else:
        return False
    async with ctx.sessionmaker() as session:
        if await jobs.enqueue(session, kind, payload, dedupe_key=key) is None:
            return False  # rolled back with the session
        raw, created = await ingest.save_incoming(session, message)
        if created:
            _done(raw)
        await session.commit()
    if created:
        replied = message.reply_to_message
        if replied is not None and (replied.text or replied.caption):
            await sender.edit(ctx, replied.message_id, views.fit(f"{replied.html_text}\n\n✅ {views.q(text)}"))
        await sender.react(ctx, message.message_id, sender.REACT_SAVED)
        ctx.jobs_wakeup.set()
    return True


async def _ask_which(ctx: AppContext, message: Message, rows: tuple[Row, ...]) -> None:
    """A reply to the owner's own message that gave several items: "Какую запись изменить?" for this reply (its
    buttons and a number reply queue job "edit" of this raw message with the chosen item)."""
    ids = [r.item_id for r in rows[: views.CANDIDATES_MAX]]
    async with ctx.sessionmaker() as session:
        prefs = await ctx.prefs(session)
        raw, created = await ingest.save_incoming(session, message)
        if created:
            raw.raw_json = {**(raw.raw_json or {}), ingest.CANDIDATES_KEY: ids}
            _done(raw)
        await session.commit()
    if not created:  # a redelivered update: asked the first time
        return
    text, markup = views.edit_candidates(rows, raw.id, prefs, clock.utcnow())
    await sender.send(
        ctx, text, markup, reply_to=message.message_id, purpose=sender.PURPOSE_PICK, raw_message_id=raw.id
    )
    await sender.react(ctx, message.message_id, sender.REACT_ASK)


def _done(raw: RawMessage) -> None:
    raw.status = "done"
    raw.processed_at = clock.utcnow()
