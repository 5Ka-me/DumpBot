"""The events journal (docs/features/iteration-4.md §5): what the owner did and what the bot showed.

One ``events`` row per thing that happened (``db.models.Event``):

=================  ======================================  =========================================================
type               written by                              source / ids / data
=================  ======================================  =========================================================
``command``        ``bot.journal.CommandJournal``          data ``{"name": "today"}`` (the command only, no text)
``button``         ``bot.journal.ButtonJournal``           source = the purpose of the bot message the button is on
                                                           (``reminder`` / ``digest`` / ``list`` / ``card`` / …);
                                                           item / occurrence from the callback data;
                                                           data ``{"action": "o:done", "cb": "o:done:12"}``
``miniapp``        ``web.server.journal_middleware``       source ``miniapp``; item = ``/api/items/{id}``,
                                                           ``/api/steps/{id}``; data ``{"route": "POST
                                                           /api/items/{id}/done", "status": 200}``
``reminder_sent``  ``workers.scheduler``                   source ``reminder``; item, occurrence;
                                                           data ``{"reminder": id, "late_min": N, "held": bool}``
``digest_item``    ``workers.scheduler``                   source ``digest``; a line of a sent digest or weekly
                                                           review: item, occurrence; data ``{"digest": "morning",
                                                           "sec": "o"}`` (``"weekly"``; ``bot.views.SEC_*``)
``digest_sent``    ``workers.scheduler``                   source ``digest``; a sent digest or weekly review: data
                                                           ``{"digest": "morning", "silent": bool, "reason":
                                                           "repeats"}`` (``services.digest.Tone``; ``"weekly"`` for
                                                           the review, always audible)
``edit``           ``services.processor`` (text),          an item changed without a button of its own: by a text
                   ``bot.routers.callbacks`` /             edit (a reply to a card, an edit by description, the
                   ``web.api_lists`` (bulk move)           "🕒 Время" answer; source ``text``) or moved by «📅
                                                           Перенести невыполненное на завтра» (source ``digest`` /
                                                           ``miniapp``, one per occurrence); data ``{"move": bool}``
``stale_ask``      ``workers.scheduler``                   source ``stale``; the "«…» висит 15 дней. Что делаем?"
                                                           question (§4): item; data ``{"digests": N, "moves": M}``
=================  ======================================  =========================================================

``data`` holds codes and ids only, never message text. Writing is best effort and comes after the action it
describes (the reply, the toast, the sent reminder): ``record`` uses its own session, and any failure is logged by
type and swallowed — the journal never breaks or delays what it journals.

``"move": true`` in ``data`` marks a move of the item to another day (§4 counts them, ``services.stale``): the
buttons [📅 Завтра], [☀️ Утром], [➡️ След. неделя / месяц] and a day of the picker (``bot.journal.MOVE_ACTIONS``), the
Mini App's new time / snooze to tomorrow, a text edit that moved the item, the bulk move.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dumpbot import clock
from dumpbot.db.models import BotMessage, Event, Occurrence

__all__ = [
    "BUTTON",
    "COMMAND",
    "DIGEST_ITEM",
    "DIGEST_SENT",
    "EDIT",
    "MINIAPP",
    "MOVE",
    "NOOP",
    "REMINDER_SENT",
    "SRC_DIGEST",
    "SRC_MINIAPP",
    "SRC_REMINDER",
    "SRC_STALE",
    "SRC_TEXT",
    "STALE_ASK",
    "Entry",
    "edit_entry",
    "moved_entries",
    "record",
]

log = logging.getLogger(__name__)

COMMAND: Final = "command"
BUTTON: Final = "button"
MINIAPP: Final = "miniapp"
REMINDER_SENT: Final = "reminder_sent"
DIGEST_ITEM: Final = "digest_item"
DIGEST_SENT: Final = "digest_sent"
EDIT: Final = "edit"
STALE_ASK: Final = "stale_ask"

SRC_REMINDER: Final = "reminder"
SRC_DIGEST: Final = "digest"
SRC_MINIAPP: Final = "miniapp"
SRC_TEXT: Final = "text"
SRC_STALE: Final = "stale"

MOVE: Final = "move"  # data key: the event moved the item to another day
NOOP: Final = "noop"  # data key of a ``button`` event: the press changed nothing (``bot.journal``)

_SHORT: Final = 16  # events.type / events.source are String(16)


@dataclass(frozen=True)
class Entry:
    """One row to write. ``message``: ``(chat_id, message_id)`` of a bot message whose ``bot_messages.purpose``
    becomes the source (a button press: where the button was); an occurrence without an item gets the occurrence's
    item — both looked up by the insert itself."""

    type: str
    source: str | None = None
    item_id: int | None = None
    occurrence_id: int | None = None
    data: dict[str, Any] | None = None
    message: tuple[int, int] | None = None


def edit_entry(item_id: int, *, move: bool) -> Entry:
    """``edit`` of an item changed by a text message (a reply to its card, an edit by description, the "🕒 Время"
    answer); ``move``: its time changed."""
    return Entry(EDIT, source=SRC_TEXT, item_id=item_id, data={MOVE: move})


def moved_entries(occurrences: Sequence[Any], source: str) -> list[Entry]:
    """``edit`` per occurrence moved by «📅 Перенести невыполненное на завтра» (the digest's button, the Mini App)."""
    return [Entry(EDIT, source=source, item_id=o.item_id, occurrence_id=o.id, data={MOVE: True}) for o in occurrences]


async def record(sessionmaker: async_sessionmaker[AsyncSession], *entries: Entry) -> None:
    """Write ``entries`` in one transaction of its own. Never raises an ``Exception``: a failure (the table missing,
    the DB down) is only logged."""
    if not entries:
        return
    try:
        async with sessionmaker() as session:
            await _insert(session, entries)
            await session.commit()
    except Exception as e:
        log.warning("could not write %d journal event(s) (%s): %s", len(entries), entries[0].type, type(e).__name__)


async def _insert(session: AsyncSession, entries: Sequence[Entry]) -> None:
    """One statement for plain entries (a digest's lines); one per entry, in order, when values are looked up."""
    now = clock.utcnow()
    if not any(_looks_up(e) for e in entries):
        await session.execute(insert(Event), [_values(e, now) for e in entries])
        return
    for entry in entries:
        values = _values(entry, now)
        if entry.message is not None and entry.source is None:
            chat_id, message_id = entry.message
            values["source"] = (
                select(BotMessage.purpose)
                .where(BotMessage.chat_id == chat_id, BotMessage.message_id == message_id)
                .scalar_subquery()
            )
        if not entry.item_id and entry.occurrence_id:  # the item of the occurrence, so that it is found by item
            values["item_id"] = select(Occurrence.item_id).where(Occurrence.id == entry.occurrence_id).scalar_subquery()
        await session.execute(insert(Event).values(**values))


def _looks_up(entry: Entry) -> bool:
    """The row needs a value from another table: the purpose of the bot message, the item of the occurrence."""
    return (entry.message is not None and entry.source is None) or (not entry.item_id and bool(entry.occurrence_id))


def _values(entry: Entry, now: Any) -> dict[str, Any]:
    return {
        "created_at": now,
        "type": entry.type[:_SHORT],
        "source": entry.source[:_SHORT] if entry.source else None,
        "item_id": entry.item_id or None,
        "occurrence_id": entry.occurrence_id or None,
        "data": entry.data or None,
    }
