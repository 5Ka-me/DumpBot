"""Quick capture from an iPhone Shortcut (docs/features/shortcut.md): ``POST /capture`` puts a text into the bot as if
the owner had typed it, without opening Telegram.

A Shortcut cannot sign requests like Telegram signs Mini App initData, so this route has its own secret:
``Authorization: Bearer <CAPTURE_TOKEN>`` (compared in constant time). With no token configured (or one shorter than
``MIN_TOKEN``) the route answers 404 as if it did not exist. It lives outside ``/api/`` (no initData check, no
``miniapp`` journal event) and answers in plain text, which a Shortcut can show as it is.

The body is the text: JSON ``{"text": "…"}``, a form field ``text``, or the raw body (any other content type). The
bot posts it into the chat as a silent "📲 …" message (``sender.PURPOSE_SHORTCUT``) and saves a raw message whose
message_id is that echo (``ingest.save_shortcut_text``), then queues its job like the capture router does: the card,
the reactions 👀/👌, a clarifying question or the answer to a "?" question come in the chat as replies to the echo,
and a reply to the echo edits what it saved. The mode is the text's own hashtag or the default (never the German
exercises), as in the Mini App.

Telegram unreachable -> 502 and nothing saved (the Shortcut shows the error: try again). The echo sent but the save
failed -> 500, and the echo gets "😢 Не сохранилось" so the chat does not show a note that went nowhere.
"""

from __future__ import annotations

import hmac
import json
import logging
from typing import TYPE_CHECKING, Final

from aiohttp import web

from dumpbot import clock
from dumpbot.bot import sender, views
from dumpbot.services import ingest
from dumpbot.web.http import ctx_of
from dumpbot.workers.jobs import describe_error

if TYPE_CHECKING:
    from dumpbot.context import AppContext

log = logging.getLogger(__name__)

PATH: Final = "/capture"
MIN_TOKEN: Final = 24  # characters; a shorter CAPTURE_TOKEN leaves the route off (guessable)
TEXT_MAX: Final = 4096  # characters, as a Telegram message / the Mini App inbox
ECHO: Final = "📲 "
ECHO_ROOM: Final = views.MAX_TEXT - 40  # UTF-16 units of the text in the echo (prefixes and "…" fit in the rest)
SCHEME: Final = "bearer"

SAVED: Final = "📥 Закинул в свалку"
ASKED: Final = "❓ Спросил — ответ придёт в чат"
EMPTY: Final = "Пустой текст — нечего сохранять"
TOO_LONG: Final = f"Не длиннее {TEXT_MAX} символов"
BAD_BODY: Final = 'Тело запроса — текст или JSON {"text": "…"}'
NUL: Final = "В тексте недопустимый символ (NUL)"
UNAUTHORIZED: Final = "Неверный токен"
NO_OWNER: Final = "Бот ещё не настроен (OWNER_ID)"
TELEGRAM_DOWN: Final = "😢 Telegram не ответил — попробуй ещё раз"
NOT_SAVED: Final = "😢 Не сохранилось — попробуй ещё раз"
ECHO_FAILED: Final = "😢 Не сохранилось"


class _BadText(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _plain(status: int, text: str) -> web.Response:
    return web.Response(status=status, text=text, headers={"Cache-Control": "no-store"})


def token_of(ctx: AppContext) -> str | None:
    """The configured capture token, or None when the route is off."""
    token = ctx.settings.capture_token.get_secret_value().strip()
    return token if len(token) >= MIN_TOKEN else None


def authorized(header: str, token: str) -> bool:
    """``Bearer <token>`` (scheme in any case), compared in constant time. A non-ASCII value is simply wrong (aiohttp
    hands undecodable header bytes over as surrogates, which ``encode()`` would refuse)."""
    scheme, _, given = header.strip().partition(" ")
    given = given.strip()
    if scheme.lower() != SCHEME or not given.isascii():
        return False
    return hmac.compare_digest(given.encode(), token.encode())


async def read_text(request: web.Request) -> str:
    """The text of the body: JSON ``{"text"}``, a form field ``text``, or the body itself; stripped and checked."""
    try:
        if request.content_type == "application/json":
            data = json.loads(await request.text())
            text = data.get("text") if isinstance(data, dict) else None
        elif request.content_type in ("application/x-www-form-urlencoded", "multipart/form-data"):
            text = (await request.post()).get("text")
        else:
            text = await request.text()
    except (ValueError, LookupError):  # not JSON, undecodable (UnicodeDecodeError), an unknown charset
        raise _BadText(400, BAD_BODY) from None
    if not isinstance(text, str):
        raise _BadText(400, BAD_BODY)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate from a JSON "\ud83d" escape: Telegram and Postgres refuse it
        raise _BadText(400, BAD_BODY) from None
    text = text.strip()
    if not text:
        raise _BadText(400, EMPTY)
    if len(text) > TEXT_MAX:
        raise _BadText(400, TOO_LONG)
    if "\x00" in text:
        raise _BadText(400, NUL)
    return text


def echo_html(text: str, *, failed: bool = False) -> str:
    """The chat message standing in for the owner's: "📲 " + the text (line breaks kept), cut to fit Telegram;
    ``failed``: "😢 Не сохранилось" above it."""
    if views.tg_len(text) > ECHO_ROOM:
        units = text.encode("utf-16-le")[: (ECHO_ROOM - 1) * 2]
        text = units.decode("utf-16-le", errors="ignore").rstrip() + "…"
    return (f"{ECHO_FAILED}\n" if failed else "") + ECHO + views.esc(text)


async def post_capture(request: web.Request) -> web.Response:
    """``POST /capture`` -> 200 "📥 Закинул в свалку" (or "❓ …" for a question); 404 when off, 401 for a wrong token,
    400 for a bad text, 502 when Telegram is unreachable, 500 when saving failed."""
    ctx = ctx_of(request)
    token = token_of(ctx)
    if token is None:
        raise web.HTTPNotFound()
    if not authorized(request.headers.get("Authorization", ""), token):
        log.warning("capture request with a wrong or missing token")
        return _plain(401, UNAUTHORIZED)
    if ctx.owner_id == 0:
        return _plain(503, NO_OWNER)
    try:
        text = await read_text(request)
    except _BadText as e:
        return _plain(e.status, e.message)

    later: list[sender.Record] = []
    try:
        echo_id = await sender.send(ctx, echo_html(text), silent=True, purpose=sender.PURPOSE_SHORTCUT, later=later)
    except Exception as e:
        log.warning("capture: the echo was not sent (%s)", describe_error(e))
        return _plain(502, TELEGRAM_DOWN)

    try:
        async with ctx.sessionmaker() as session:
            raw = ingest.save_shortcut_text(session, ctx.chat_id, echo_id, text, clock.utcnow())
            await session.flush()
            await ingest.enqueue_processing(session, raw, clock.utcnow())
            await session.commit()
    except Exception as e:
        log.error("capture: message %s not saved (%s)", echo_id, describe_error(e))
        await _mark_failed(ctx, echo_id, text)
        return _plain(500, NOT_SAVED)

    # Right after the commit, before anything else is awaited (as the capture router): the job may start any moment, and
    # its own reaction must come after 👀.
    ctx.keep_fresh(raw)
    seen = sender.react_soon(ctx, echo_id, sender.REACT_SEEN)
    ctx.jobs_wakeup.set()
    await sender.record(ctx, sender.Record(echo_id, sender.PURPOSE_SHORTCUT, raw_message_id=raw.id))
    log.info("capture: saved shortcut message %s as raw %s", echo_id, raw.id)
    await seen
    return _plain(200, ASKED if raw.force_query else SAVED)


async def _mark_failed(ctx: AppContext, echo_id: int, text: str) -> None:
    """Best effort: "😢 Не сохранилось" under the echo of a text that was not saved."""
    try:
        await sender.edit(ctx, echo_id, echo_html(text, failed=True))
    except Exception as e:
        log.info("capture: echo %s not marked as failed (%s)", echo_id, type(e).__name__)
