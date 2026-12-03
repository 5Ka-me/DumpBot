"""services.processor, 2026-11 (docs/analysis/usage-2026-11.md §3.2, §3.4, §3.6): a reply that only moves, deletes or
closes the item is applied without the AI and answered with [↩️ Отменить]; a lone "через 5 минут" right after a
reminder snoozes it, with [↩️ Нет, это новая запись]; a time-only answer to "В 8 утра или вечера?" moves the asked
item instead of re-creating it."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select, update

from dumpbot.bot.cbdata import NewCb, UndoCb
from dumpbot.db.models import Item, Job, OnceKey, RawMessage, Reminder
from dumpbot.domain.prefs import Prefs
from dumpbot.domain.recurrence import localize
from dumpbot.services import processor, undo
from dumpbot.services.ingest import NEW_ITEM_KEY

CALL = {"kind": "reminder", "title": "Позвонить в банк", "when": {"day": "+1", "time": "15:00"}}


def buttons(call: dict) -> list[str]:
    markup = call.get("reply_markup")
    return [b.callback_data for row in markup.inline_keyboard for b in row] if markup is not None else []


async def _sent(sessionmaker, item_id: int, at: datetime) -> None:
    """The item's reminder went out at ``at`` (as the scheduler leaves it)."""
    async with sessionmaker() as session:
        rem = await session.scalar(
            select(Reminder).join(Reminder.occurrence).where(Reminder.occurrence.has(item_id=item_id))
        )
        await session.execute(
            update(Reminder).where(Reminder.id == rem.id).values(status="sent", sent_at=at, tg_message_id=900)
        )
        await session.commit()


# --- replies read without the AI ---------------------------------------------------------------------------------


async def test_a_reply_on_vecher_moves_the_item_without_ai(
    ctx, add_raw, fake_ai, bot, make_items, local, frozen, get, occurrences_of
) -> None:
    frozen.set(local(2026, 10, 6, 10, 0))
    [created] = await make_items(CALL, now=frozen.now)
    raw = await add_raw("На вечер!", reply_item_id=created.item.id, message_id=700)
    payload = {"raw_id": raw.id, "item_id": created.item.id}
    await processor.handle_edit(ctx, payload)

    assert fake_ai.inputs == []
    [occ] = await occurrences_of(created.item.id)
    # The evening slot of the item's own day (tomorrow): a time of day alone keeps a later date.
    assert occ.due_at == localize(local(2026, 10, 7, 12).date(), Prefs().slot_evening, Prefs().zone)
    [reply] = bot.sent
    assert reply["text"].startswith("🕒 Перенёс «Позвонить в банк» на")
    assert buttons(reply) == [UndoCb(raw=raw.id, item=created.item.id).pack()]
    assert bot.reactions == [(700, "👌")]
    assert (await get(RawMessage, raw.id)).status == "done"
    assert await get(OnceKey, f"edit:{raw.id}:{created.item.id}") is not None

    await processor.handle_edit(ctx, payload)  # redelivered: applied once
    assert len(bot.sent) == 1


async def test_a_quick_move_can_be_undone(
    ctx, add_raw, fake_ai, bot, make_items, local, frozen, occurrences_of
) -> None:
    frozen.set(local(2026, 10, 6, 10, 0))
    [created] = await make_items(CALL, now=frozen.now)
    [before] = await occurrences_of(created.item.id)
    raw = await add_raw("перенеси на 13:00", reply_item_id=created.item.id)
    await processor.handle_edit(ctx, {"raw_id": raw.id, "item_id": created.item.id})
    [moved] = await occurrences_of(created.item.id)
    assert moved.due_at == local(2026, 10, 7, 13, 0)  # the date of the item stays, only the time changes
    async with ctx.sessionmaker() as session:
        assert await undo.undo_edit(session, raw.id, created.item.id, frozen.now) == undo.UNDONE
        await session.commit()
    [back] = await occurrences_of(created.item.id)
    assert back.due_at == before.due_at


async def test_na_chas_is_one_pm(ctx, add_raw, fake_ai, bot, make_items, local, frozen, occurrences_of) -> None:
    frozen.set(local(2026, 10, 6, 10, 0))
    [created] = await make_items(CALL, now=frozen.now)
    raw = await add_raw("Сегодня на час", reply_item_id=created.item.id)
    await processor.handle_edit(ctx, {"raw_id": raw.id, "item_id": created.item.id})
    assert fake_ai.inputs == []
    [occ] = await occurrences_of(created.item.id)
    assert occ.due_at == local(2026, 10, 6, 13, 0)


async def test_a_snooze_reply_to_a_reminder_moves_that_instance(
    ctx, add_raw, fake_ai, bot, make_items, local, frozen, occurrences_of
) -> None:
    daily = {"kind": "reminder", "title": "Таблетки", "rrule": "FREQ=DAILY", "when": {"time": "09:00"}}
    [created] = await make_items(daily, now=local(2026, 10, 6, 8, 0))
    frozen.set(local(2026, 10, 6, 9, 5))
    occ_id = created.occurrence.id
    raw = await add_raw("Отложи на пол часа", reply_item_id=created.item.id)
    await processor.handle_edit(ctx, {"raw_id": raw.id, "item_id": created.item.id, "occurrence_id": occ_id})
    assert fake_ai.inputs == []
    occs = {o.id: o for o in await occurrences_of(created.item.id)}
    assert occs[occ_id].due_at == local(2026, 10, 6, 9, 35)
    assert (await ctx_item(ctx, created.item.id)).rec_active is True  # the series goes on


async def ctx_item(ctx, item_id: int) -> Item:
    async with ctx.sessionmaker() as session:
        return await session.get(Item, item_id)


async def test_quick_delete_and_done(ctx, add_raw, fake_ai, bot, make_items, t0, get) -> None:
    first, second = await make_items(CALL, {"kind": "reminder", "title": "Купить хлеб"}, now=t0)
    raw = await add_raw("удали", reply_item_id=first.item.id)
    await processor.handle_edit(ctx, {"raw_id": raw.id, "item_id": first.item.id})
    raw2 = await add_raw("Сделано.", reply_item_id=second.item.id)
    await processor.handle_edit(ctx, {"raw_id": raw2.id, "item_id": second.item.id})

    assert fake_ai.inputs == []
    assert (await get(Item, first.item.id)).status == "deleted"
    assert (await get(Item, second.item.id)).status == "done"
    deleted, done = bot.texts
    assert deleted == "🗑 Удалил «Позвонить в банк»" and done.startswith("✅ Закрыл «Купить хлеб»")


async def test_a_reply_that_says_more_goes_to_the_ai(ctx, add_raw, fake_ai, bot, make_items, t0, get) -> None:
    [created] = await make_items(CALL, now=t0)
    raw = await add_raw("на вечер и назови «Позвонить Пете»", reply_item_id=created.item.id)
    fake_ai.push({"intent": "edit", "edit": {"title": "Позвонить Пете", "when": {"time": "evening"}}})
    await processor.handle_edit(ctx, {"raw_id": raw.id, "item_id": created.item.id})
    assert len(fake_ai.inputs) == 1
    assert (await get(Item, created.item.id)).title == "Позвонить Пете"


async def test_a_question_reply_goes_to_the_ai(ctx, add_raw, fake_ai, bot, make_items, t0) -> None:
    [created] = await make_items(CALL, now=t0)
    raw = await add_raw("на вечер", reply_item_id=created.item.id, force_query=True)
    fake_ai.push({"intent": "query", "query": {"range": "today"}})
    await processor.handle_edit(ctx, {"raw_id": raw.id, "item_id": created.item.id})
    assert len(fake_ai.inputs) == 1


# --- a lone "через 5 минут" after a reminder ----------------------------------------------------------------------


async def test_a_lone_delay_after_a_reminder_snoozes_it(
    ctx, add_raw, fake_ai, bot, make_items, local, frozen, sessionmaker, get, items_of_raw, occurrences_of, jobs_all
) -> None:
    timed = {"kind": "reminder", "title": "Позвонить в банк", "when": {"time": "15:00"}}
    [created] = await make_items(timed, now=local(2026, 10, 6, 10, 0))
    await _sent(sessionmaker, created.item.id, local(2026, 10, 6, 15, 0))
    frozen.set(local(2026, 10, 6, 15, 7))
    raw = await add_raw("Это через 5 минут", message_id=710)
    await processor.handle_message(ctx, {"raw_id": raw.id})

    assert fake_ai.inputs == []
    assert await items_of_raw(raw.id) == []
    [occ] = await occurrences_of(created.item.id)
    assert occ.due_at == local(2026, 10, 6, 15, 12)
    [reply] = bot.sent
    assert reply["text"].startswith("⏰ Понял как «отложи напоминание»\n🕒 Перенёс «Позвонить в банк»")
    assert buttons(reply) == [NewCb(raw=raw.id, item=created.item.id).pack()]
    assert (await get(RawMessage, raw.id)).status == "done"

    # [↩️ Нет, это новая запись]: the snooze is undone and the message is processed again, as a new one.
    async with ctx.sessionmaker() as session:
        assert await processor.not_a_snooze(session, raw.id, created.item.id, frozen.now) == "queued"
        await session.commit()
    async with ctx.sessionmaker() as session:
        assert await processor.not_a_snooze(session, raw.id, created.item.id, frozen.now) == "already"
    [back] = await occurrences_of(created.item.id)
    assert back.due_at == local(2026, 10, 6, 15, 0)
    stored = await get(RawMessage, raw.id)
    assert stored.status == "new" and stored.raw_json[NEW_ITEM_KEY] is True
    jobs = [j for j in await jobs_all() if j.kind == "message"]
    assert [j.payload for j in jobs] == [{"raw_id": raw.id}]

    fake_ai.push({"items": [{"kind": "note", "title": "Это", "when": {"in_min": 5}}]})
    await processor.handle_message(ctx, {"raw_id": raw.id})
    assert len(fake_ai.inputs) == 1
    assert [i.title for i in await items_of_raw(raw.id)] == ["Это"]


async def test_a_lone_delay_long_after_the_reminder_is_a_new_item(
    ctx, add_raw, fake_ai, bot, make_items, local, frozen, sessionmaker, items_of_raw
) -> None:
    timed = {"kind": "reminder", "title": "Позвонить в банк", "when": {"time": "15:00"}}
    [created] = await make_items(timed, now=local(2026, 10, 6, 10, 0))
    await _sent(sessionmaker, created.item.id, local(2026, 10, 6, 15, 0))
    frozen.set(local(2026, 10, 6, 15, 0) + processor.SNOOZE_BY_TEXT + timedelta(minutes=1))
    raw = await add_raw("через 5 минут")
    fake_ai.push({"items": [{"kind": "reminder", "title": "Что-то", "when": {"in_min": 5}}]})
    await processor.handle_message(ctx, {"raw_id": raw.id})
    assert len(fake_ai.inputs) == 1 and len(await items_of_raw(raw.id)) == 1


async def test_a_delay_with_content_or_a_reply_is_not_a_snooze(
    ctx, add_raw, fake_ai, bot, make_items, local, frozen, sessionmaker, items_of_raw
) -> None:
    timed = {"kind": "reminder", "title": "Позвонить в банк", "when": {"time": "15:00"}}
    [created] = await make_items(timed, now=local(2026, 10, 6, 10, 0))
    await _sent(sessionmaker, created.item.id, local(2026, 10, 6, 15, 0))
    frozen.set(local(2026, 10, 6, 15, 3))
    raw = await add_raw("через 5 минут позвонить маме")
    fake_ai.push({"items": [{"kind": "reminder", "title": "Позвонить маме", "when": {"in_min": 5}}]})
    await processor.handle_message(ctx, {"raw_id": raw.id})
    assert [i.title for i in await items_of_raw(raw.id)] == ["Позвонить маме"]


async def test_no_recent_reminder_no_snooze(ctx, add_raw, fake_ai, bot, items_of_raw, db) -> None:
    raw = await add_raw("3 минуты")
    fake_ai.push({"items": [{"kind": "note", "title": "3 минуты"}]})
    await processor.handle_message(ctx, {"raw_id": raw.id})
    assert len(fake_ai.inputs) == 1
    assert await db(select(Job).where(Job.kind == "message")) == []


# --- a time-only answer to the AM/PM question -----------------------------------------------------------------------


async def test_a_time_answer_moves_the_asked_item(
    ctx, add_raw, fake_ai, bot, items_of_raw, local, frozen, get, occurrences_of
) -> None:
    frozen.set(local(2026, 10, 6, 10, 0))
    raw = await add_raw("завтра в 8 позвонить маме", message_id=720)
    fake_ai.push(
        {
            "items": [{"kind": "reminder", "title": "Позвонить маме", "when": {"day": "+1", "time": "20:00"}}],
            "ask": {"item": 0, "q": "В 8 утра или вечера?", "options": ["08:00", "20:00"]},
        }
    )
    await processor.handle_message(ctx, {"raw_id": raw.id})
    [first] = await items_of_raw(raw.id)
    assert (await get(RawMessage, raw.id)).raw_json[processor.ASK_KEY][processor.ASKED_ITEM] == first.id

    frozen.set(local(2026, 10, 6, 10, 1))
    await processor.handle_clarify(ctx, {"raw_id": raw.id, "option": 0})
    assert len(fake_ai.inputs) == 1  # no second AI call
    assert [i.id for i in await items_of_raw(raw.id, include_deleted=True)] == [first.id]  # no deleted duplicate
    [occ] = await occurrences_of(first.id)
    assert occ.due_at == local(2026, 10, 7, 8, 0)
    assert "Позвонить маме" in bot.texts[-1]
    assert bot.reactions[-1] == (720, "👌")
    assert await get(OnceKey, f"clarify-done:{raw.id}") is not None

    await processor.handle_clarify(ctx, {"raw_id": raw.id, "option": 0})  # a re-run changes nothing
    assert len(bot.sent) == 2


async def test_an_answer_that_is_not_a_time_reads_the_message_again(
    ctx, add_raw, fake_ai, bot, items_of_raw, get
) -> None:
    raw = await add_raw("в пятницу или субботу купить шины")
    fake_ai.push(
        {
            "items": [{"kind": "reminder", "title": "Купить шины", "when": {"day": "FR"}}],
            "ask": {"item": 0, "q": "Когда?", "options": ["в пятницу", "в субботу"]},
        }
    )
    await processor.handle_message(ctx, {"raw_id": raw.id})
    [first] = await items_of_raw(raw.id)
    fake_ai.push({"items": [{"kind": "reminder", "title": "Купить шины", "when": {"day": "SA"}}]})
    await processor.handle_clarify(ctx, {"raw_id": raw.id, "option": 1})
    assert len(fake_ai.inputs) == 2
    [second] = await items_of_raw(raw.id)
    assert second.id != first.id


async def test_a_duration_answer_is_no_time_and_reads_the_message_again(
    ctx, add_raw, fake_ai, bot, items_of_raw, local, frozen
) -> None:
    """ "За сколько напомнить?" [1 час] [30 минут]: "1 час" parses as 01:00, but this is no AM/PM question."""
    frozen.set(local(2026, 10, 6, 10, 0))
    raw = await add_raw("завтра в 18 встреча, напомни заранее")
    fake_ai.push(
        {
            "items": [{"kind": "reminder", "title": "Встреча", "when": {"day": "+1", "time": "18:00"}}],
            "ask": {"item": 0, "q": "За сколько напомнить?", "options": ["1 час", "30 минут"]},
        }
    )
    await processor.handle_message(ctx, {"raw_id": raw.id})
    [first] = await items_of_raw(raw.id)
    fake_ai.push(
        {"items": [{"kind": "reminder", "title": "Встреча", "when": {"day": "+1", "time": "18:00"}, "lead": [60]}]}
    )
    await processor.handle_clarify(ctx, {"raw_id": raw.id, "option": 0})
    assert len(fake_ai.inputs) == 2  # read again by the AI, not moved to 01:00
    [second] = await items_of_raw(raw.id)
    assert second.id != first.id and second.when_spec.get("time") == "18:00"
