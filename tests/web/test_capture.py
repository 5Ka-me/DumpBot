"""``POST /capture`` — quick capture from an iPhone Shortcut (docs/features/shortcut.md): the token, the body forms, the
"📲 …" echo in the chat that stands in for the owner's message, the raw message and its job, the card replying to the
echo, and the failures (Telegram down, a bad text)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dumpbot.context import AppContext
from dumpbot.db.models import BotMessage, Job, RawMessage
from dumpbot.domain import modes
from dumpbot.services.ingest import MODE_KEY, SHORTCUT_SOURCE
from dumpbot.web import capture
from dumpbot.web.server import build_web_app

SECRET = "s3cret-capture-token-0123456789"
MILK = {"intent": "save", "items": [{"kind": "reminder", "title": "Купить молоко"}]}


@pytest.fixture
def make_client(
    sessionmaker: async_sessionmaker[AsyncSession], bot: Any, frozen: Any, static_dir: Path, settings_factory: Any
) -> Any:
    async def _make(**settings: Any) -> tuple[TestClient, AppContext]:
        ctx = AppContext(settings=settings_factory(**settings), sessionmaker=sessionmaker, bot=bot, ai=None, stt=None)  # type: ignore[arg-type]
        client = TestClient(TestServer(build_web_app(ctx, static_dir=static_dir), host="127.0.0.1"))
        await client.start_server()
        return client, ctx

    return _make


@pytest.fixture
async def cap(make_client: Any) -> AsyncIterator[tuple[TestClient, AppContext]]:
    client, ctx = await make_client(capture_token=SECRET)
    try:
        yield client, ctx
    finally:
        await client.close()


async def _post(client: TestClient, *, token: str | None = SECRET, **kwargs: Any) -> tuple[int, str]:
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    async with client.post(capture.PATH, headers=headers, **kwargs) as response:
        return response.status, await response.text()


async def test_off_without_a_token(make_client: Any, bot: Any) -> None:
    for token in ("", "too-short"):
        client, _ = await make_client(capture_token=token)
        try:
            status, _ = await _post(client, token=token or "x", json={"text": "молоко"})
            assert status == 404
        finally:
            await client.close()
    assert bot.calls == []


@pytest.mark.parametrize("token", [None, "wrong-token-wrong-token-wrong", SECRET + "x", ""])
async def test_wrong_token(cap: Any, bot: Any, db: Any, token: str | None) -> None:
    client, _ = cap
    status, text = await _post(client, token=token, json={"text": "молоко"})
    assert (status, text) == (401, capture.UNAUTHORIZED)
    assert bot.calls == []
    assert await db(select(RawMessage)) == []


async def test_other_scheme_is_rejected(cap: Any, bot: Any) -> None:
    client, _ = cap
    async with client.post(capture.PATH, headers={"Authorization": f"tma {SECRET}"}, json={"text": "x"}) as response:
        assert response.status == 401
    assert bot.calls == []


async def test_json_text_goes_through_the_chat(cap: Any, bot: Any, db: Any, fake_ai: Any, run_jobs: Any) -> None:
    client, ctx = cap
    ctx.jobs_wakeup.clear()
    status, text = await _post(client, json={"text": "  купить <молоко> https://shop.example/milk  "})
    assert (status, text) == (200, capture.SAVED)

    [echo] = bot.calls_of("send_message")
    assert echo["text"] == "📲 купить &lt;молоко&gt; https://shop.example/milk"
    assert echo["disable_notification"] is True and echo["reply_parameters"] is None
    [raw] = await db(select(RawMessage))
    echo_id = bot.next_id
    assert raw.source == SHORTCUT_SOURCE and raw.message_id == echo_id and raw.chat_id == ctx.chat_id
    assert raw.text == "купить <молоко> https://shop.example/milk" and raw.content_type == "text"
    assert raw.urls == ["https://shop.example/milk"] and raw.force_query is False and raw.status == "new"
    assert raw.raw_json == {MODE_KEY: {"mode": modes.DEFAULT_MODE, "explicit": False}}
    [job] = await db(select(Job))
    assert job.kind == "message" and job.payload == {"raw_id": raw.id}
    [row] = await db(select(BotMessage))
    assert (row.message_id, row.purpose, row.raw_message_id) == (echo_id, "shortcut", raw.id)
    assert bot.calls_of("set_message_reaction")[0]["message_id"] == echo_id
    assert ctx.jobs_wakeup.is_set()

    fake_ai.push(MILK)
    await run_jobs()
    card = bot.calls_of("send_message")[1]
    assert "Купить молоко" in card["text"]
    assert card["reply_parameters"].message_id == echo_id
    [raw] = await db(select(RawMessage))
    assert raw.status == "done"


async def test_plain_and_form_bodies(cap: Any, db: Any) -> None:
    client, _ = cap
    async with client.post(
        capture.PATH,
        headers={"Authorization": f"bearer {SECRET}", "Content-Type": "text/plain; charset=utf-8"},
        data="позвонить маме\nвечером".encode(),
    ) as response:
        assert response.status == 200
    form = FormData()
    form.add_field("text", "купить хлеб")
    status, _ = await _post(client, data=form)
    assert status == 200
    status, _ = await _post(client, data={"text": "вынести мусор"})
    assert status == 200
    texts = [r.text for r in await db(select(RawMessage).order_by(RawMessage.id))]
    assert texts == ["позвонить маме\nвечером", "купить хлеб", "вынести мусор"]


async def test_question(cap: Any, db: Any) -> None:
    client, _ = cap
    status, text = await _post(client, json={"text": "?что у меня завтра"})
    assert (status, text) == (200, capture.ASKED)
    [raw] = await db(select(RawMessage))
    assert raw.force_query is True


async def test_mode_hashtag_but_never_german(cap: Any, db: Any) -> None:
    client, _ = cap
    await _post(client, json={"text": "#свалка купить хлеб"})
    await _post(client, json={"text": "#de ich habe Hunger"})
    found = [r.raw_json[MODE_KEY] for r in await db(select(RawMessage).order_by(RawMessage.id))]
    assert found[1] == {"mode": modes.DEFAULT_MODE, "explicit": False}
    assert found[0] == {"mode": "dump", "explicit": True}


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"json": {"text": "   "}}, capture.EMPTY),
        ({"json": {"text": "x" * (capture.TEXT_MAX + 1)}}, capture.TOO_LONG),
        ({"json": {"text": "a\x00b"}}, capture.NUL),
        ({"json": {"note": "молоко"}}, capture.BAD_BODY),
        ({"json": ["молоко"]}, capture.BAD_BODY),
        ({"data": b"{not json", "headers": {"Content-Type": "application/json"}}, capture.BAD_BODY),
        ({"data": b""}, capture.EMPTY),
    ],
)
async def test_bad_text(cap: Any, bot: Any, db: Any, kwargs: dict[str, Any], message: str) -> None:
    client, _ = cap
    headers = {"Authorization": f"Bearer {SECRET}", **kwargs.pop("headers", {})}
    async with client.post(capture.PATH, headers=headers, **kwargs) as response:
        assert (response.status, await response.text()) == (400, message)
    assert bot.calls == []
    assert await db(select(RawMessage)) == []


async def test_telegram_down(cap: Any, bot: Any, db: Any) -> None:
    client, _ = cap
    bot.fail("send_message", RuntimeError("network"))
    status, text = await _post(client, json={"text": "молоко"})
    assert (status, text) == (502, capture.TELEGRAM_DOWN)
    assert await db(select(RawMessage)) == []
    assert await db(select(Job)) == []


async def test_not_saved_marks_the_echo(cap: Any, bot: Any, db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = cap

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(capture.ingest, "save_shortcut_text", broken)
    status, text = await _post(client, json={"text": "молоко"})
    assert (status, text) == (500, capture.NOT_SAVED)
    [edit] = bot.calls_of("edit_message_text")
    assert edit["message_id"] == bot.next_id
    assert edit["text"] == f"{capture.ECHO_FAILED}\n📲 молоко"
    assert await db(select(RawMessage)) == []


async def test_no_owner(make_client: Any, bot: Any) -> None:
    client, _ = await make_client(capture_token=SECRET, owner_id=0)
    try:
        status, text = await _post(client, json={"text": "молоко"})
        assert (status, text) == (503, capture.NO_OWNER)
    finally:
        await client.close()
    assert bot.calls == []


def test_echo_fits_telegram() -> None:
    assert capture.echo_html("a & b\nc") == "📲 a &amp; b\nc"
    long = "😀" * 3000  # 6000 UTF-16 units
    echo = capture.echo_html(long, failed=True)
    plain = echo.replace("&amp;", "&")
    assert len(plain.encode("utf-16-le")) // 2 <= 4096
    assert echo.startswith(f"{capture.ECHO_FAILED}\n📲 😀") and echo.endswith("…")


def test_authorized() -> None:
    assert capture.authorized(f"Bearer {SECRET}", SECRET)
    assert capture.authorized(f"  BEARER   {SECRET}  ", SECRET)
    assert not capture.authorized(SECRET, SECRET)
    assert not capture.authorized(f"Bearer {SECRET[:-1]}", SECRET)
    assert not capture.authorized("Bearer пароль", SECRET)
    assert not capture.authorized("Bearer \udcff\udcfe", SECRET)  # undecodable header bytes, as aiohttp passes them


async def test_more_bad_bodies(cap: Any, bot: Any) -> None:
    client, _ = cap
    auth = {"Authorization": f"Bearer {SECRET}"}
    cases = [
        ({"Content-Type": "text/plain; charset=utf-8"}, b"\xff\xfe"),
        ({"Content-Type": "text/plain; charset=no-such-charset"}, b"x"),
        ({"Content-Type": "application/x-www-form-urlencoded; charset=no-such-charset"}, b"text=x"),
        ({"Content-Type": "application/json"}, b'{"text": "a\\ud83d"}'),
    ]
    for headers, body in cases:
        async with client.post(capture.PATH, headers={**auth, **headers}, data=body) as response:
            assert (response.status, await response.text()) == (400, capture.BAD_BODY), headers
    assert bot.calls == []
