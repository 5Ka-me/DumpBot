"""German exercises in the chat (docs/features/german.md): ``/de``, the mode hashtags in the capture router, typed
answers and buttons, and the ``de_*`` job handlers (the AI replaced by local fakes)."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from aiogram.types import MessageOriginHiddenUser
from sqlalchemy import select

from dumpbot.ai import german as ai_german
from dumpbot.bot import german_views as gv
from dumpbot.bot.cbdata import DeCb
from dumpbot.bot.sender import PURPOSE_DE_TASK
from dumpbot.db.models import DeAnswer, DeExercise, OnceKey
from dumpbot.domain.german.check import Verdict
from dumpbot.domain.german.make import build_sentence
from dumpbot.domain.prefs import Prefs
from dumpbot.services import german, german_jobs, ingest
from dumpbot.services import modes as mode_svc
from dumpbot.services.settings_repo import load_prefs

T0 = datetime(2026, 10, 6, 8, 0, tzinfo=UTC)


async def _exercise(ctx, kind: str = "article", *, message_id: int | None = 900) -> DeExercise:
    data = {
        "prompt": "Какой артикль?",
        "show": "Haus",
        "options": ["der", "die", "das"],
        "correct": 2,
        "expected": ["das"],
        "lang": "art",
    }
    async with ctx.sessionmaker() as s:
        ex = german.new_exercise(kind, data, "demand")
        ex.message_id, ex.sent_at = message_id, ctx_now()
        s.add(ex)
        await s.commit()
    return ex


def ctx_now():
    from dumpbot import clock

    return clock.utcnow()


async def _sentence(ctx) -> DeExercise:
    """A level 4 translation into German, as the AI would have made it."""
    data = build_sentence("order", "Ich trinke Tee.", "Я пью чай.", random.Random(1))
    data.update(prompt="Переведи на немецкий", show="Я пью чай.")
    async with ctx.sessionmaker() as s:
        ex = german.new_exercise("sentence", data, "demand")
        ex.sent_at = ctx_now()
        s.add(ex)
        await s.commit()
    return ex


async def _get(ctx, ex_id: int) -> DeExercise:
    async with ctx.sessionmaker() as s:
        ex = await s.get(DeExercise, ex_id)
        assert ex is not None
        return ex


# --- /de ---------------------------------------------------------------------------------------------------------


async def test_first_de_enables_auto_exercises_and_shows_the_menu(feed, updates, tg, ctx, sessionmaker) -> None:
    await feed(updates.message("/de"))

    [text] = tg.texts
    assert text.startswith("🎉 Автозадания включены: 09:30, 13:00, 19:00")
    async with sessionmaker() as s:
        prefs = await load_prefs(s, ctx.owner_id)
        keys = set((await s.scalars(select(OnceKey.key))).all())
    assert prefs.de_enabled
    assert "de:2026-10-06:0930" in keys and "de:2026-10-06:1300" not in keys  # 10:00: the morning one is gone

    tg.clear()
    await feed(updates.message("/de"))
    [again] = tg.texts
    assert not again.startswith("🎉")


# --- modes in the capture router ---------------------------------------------------------------------------------


async def test_a_mode_hashtag_is_stored_with_the_message_and_sticks_for_five_minutes(
    feed, updates, seed, frozen
) -> None:
    await feed(updates.message("#св интересная мысль", date=frozen.now))
    await feed(updates.message("ещё одна", date=frozen.advance(minutes=4)))
    await feed(updates.message("позвонить маме", date=frozen.advance(minutes=6)))

    first, second, third = await seed.raws()
    assert first.raw_json[ingest.MODE_KEY] == {"mode": "dump", "explicit": True}
    assert second.raw_json[ingest.MODE_KEY] == {"mode": "dump", "explicit": True}
    assert third.raw_json[ingest.MODE_KEY] == {"mode": "reminder", "explicit": False}


async def test_a_question_is_outside_the_modes(feed, updates, seed) -> None:
    await feed(updates.message("#св мысль"))
    await feed(updates.message("? что у меня завтра"))

    _, question = await seed.raws()
    assert ingest.MODE_KEY not in (question.raw_json or {})
    assert question.force_query


async def test_hashtag_only_de_switches_the_mode_and_asks_for_an_exercise(feed, updates, seed, tg, ctx) -> None:
    await feed(updates.message("#de"))

    assert await seed.raws() == []
    [job] = await seed.jobs()
    assert (job.kind, job.payload) == ("de_send", {"origin": "demand"})
    assert await mode_svc.current(ctx, ctx_now()) == "de"
    assert tg.texts  # which mode is on


async def test_text_in_the_german_mode_is_an_answer_not_an_item(feed, updates, seed, ctx, frozen) -> None:
    await feed(updates.message("#de"))
    await feed(updates.message("Ich bin müde", date=frozen.advance(minutes=1)))

    assert await seed.raws() == []
    _, job = await seed.jobs()
    assert job.kind == "de_answer"
    assert job.payload["text"] == "Ich bin müde"
    assert "since" in job.payload and "exercise_id" not in job.payload


async def test_a_reply_to_an_exercise_answers_it(feed, updates, seed, ctx, tg) -> None:
    ex = await _exercise(ctx)
    await seed.bot_message(900, purpose=PURPOSE_DE_TASK)

    update = updates.message("das", reply_to=900)
    await feed(update)

    assert await seed.raws() == []
    [job] = await seed.jobs()
    assert (job.kind, job.payload["exercise_id"], job.payload["text"]) == ("de_answer", ex.id, "das")
    assert await mode_svc.current(ctx, ctx_now()) == "de"
    assert tg.reactions


# --- buttons -----------------------------------------------------------------------------------------------------


async def test_option_button_judges_at_once(feed, updates, ctx, tg) -> None:
    ex = await _exercise(ctx)

    await feed(updates.callback(DeCb(a="opt", id=ex.id, v=2), message_id=900))

    done = await _get(ctx, ex.id)
    assert (done.status, done.result) == (german.DONE, "right")
    [edit] = tg.edits
    assert "Haus" in edit.text and "✅ Верно!" in edit.text
    assert tg.toasts == ["✅"]

    tg.clear()
    await feed(updates.callback(DeCb(a="opt", id=ex.id, v=0), message_id=900))
    assert tg.toasts == [gv.ALREADY_DONE]


async def test_wrong_option_goes_to_the_queue(feed, updates, ctx, tg) -> None:
    ex = await _exercise(ctx)
    await feed(updates.callback(DeCb(a="opt", id=ex.id, v=0), message_id=900))

    row = await _get(ctx, ex.id)
    assert row.status == german.QUEUED
    assert row.retry_at == ctx_now() + german.RETRY_AFTER
    assert tg.toasts == ["❌"]


async def test_later_button_queues_the_exercise(feed, updates, ctx, tg) -> None:
    ex = await _exercise(ctx)
    await feed(updates.callback(DeCb(a="later", id=ex.id), message_id=900))

    assert (await _get(ctx, ex.id)).status == german.QUEUED
    assert "Отложено" in tg.edits[0].text


async def test_level_buttons(feed, updates, ctx, tg, sessionmaker) -> None:
    await feed(updates.callback(DeCb(a="up"), message_id=900))
    await feed(updates.callback(DeCb(a="up"), message_id=900))
    await feed(updates.callback(DeCb(a="down"), message_id=900))

    async with sessionmaker() as s:
        assert (await load_prefs(s, ctx.owner_id)).de_level == 2
    assert tg.toasts == ["Уровень 2", "Уровень 3", "Уровень 2"]


async def test_times_are_parsed() -> None:
    from dumpbot.bot.routers.german import parse_times

    assert [t.strftime("%H:%M") for t in parse_times("19 9:30, 13.15") or []] == ["09:30", "13:15", "19:00"]
    assert parse_times("-") == []
    assert parse_times("25") is None
    assert parse_times("утром") is None


# --- job handlers ------------------------------------------------------------------------------------------------


@pytest.fixture
def no_ai(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every AI call fails the test unless a test replaces it; the calls made are listed."""
    calls: list[str] = []

    def fail(name: str):
        async def call(*args: Any, **kwargs: Any) -> Any:
            calls.append(name)
            raise AssertionError(f"unexpected AI call {name}")

        return call

    for name in ("make_sentence", "make_grammar", "check_answer", "free_practice", "new_words"):
        monkeypatch.setattr(ai_german, name, fail(name))
    return calls


async def test_send_makes_a_word_exercise_and_queues_the_unanswered_one(ctx, tg, no_ai) -> None:
    old = await _exercise(ctx, message_id=800)

    await german_jobs.handle_send(ctx, {"origin": "demand"})

    assert (await _get(ctx, old.id)).status == german.QUEUED
    async with ctx.sessionmaker() as s:
        new = await s.scalar(select(DeExercise).where(DeExercise.id != old.id))
    assert new is not None and new.status == german.PENDING and new.message_id is not None
    assert new.word_id is not None and german.TYPES[new.type] == 1
    assert len(tg.sent) == 1
    assert no_ai == []


async def test_send_from_the_queue_and_an_empty_queue(ctx, tg, no_ai, frozen) -> None:
    await german_jobs.handle_send(ctx, {"origin": "queue"})
    assert tg.texts == [gv.EMPTY_QUEUE]

    ex = await _exercise(ctx, message_id=800)
    async with ctx.sessionmaker() as s:
        row = await s.get(DeExercise, ex.id)
        row.status, row.retry_at = german.QUEUED, ctx_now() - timedelta(minutes=1)
        await s.commit()
    tg.clear()
    await german_jobs.handle_send(ctx, {"origin": "queue"})

    row = await _get(ctx, ex.id)
    assert (row.status, row.origin) == (german.PENDING, "queue")
    assert row.message_id != 800
    assert len(tg.sent) == 1


async def test_typed_answer_to_an_exercise(ctx, tg, no_ai) -> None:
    ex = await _exercise(ctx)

    await german_jobs.handle_answer(ctx, {"text": "das", "message_id": 555, "exercise_id": ex.id})

    assert (await _get(ctx, ex.id)).status == german.DONE
    [sent] = tg.sent
    assert sent.reply_parameters is not None and sent.reply_parameters.message_id == 555
    async with ctx.sessionmaker() as s:
        assert len((await s.scalars(select(DeAnswer))).all()) == 1


async def test_answer_only_the_ai_could_judge_waits_when_the_ai_is_down(ctx, tg, no_ai, monkeypatch) -> None:
    from dumpbot.ai.client import AIError

    async def down(*args: Any, **kwargs: Any) -> Any:
        raise AIError("down")

    monkeypatch.setattr(ai_german, "check_answer", down)
    ex = await _sentence(ctx)

    await german_jobs.handle_answer(ctx, {"text": "Ich trinke den Tee", "message_id": 556, "exercise_id": ex.id})

    row = await _get(ctx, ex.id)
    assert row.status == german.QUEUED and row.result is None
    assert tg.texts == [gv.NO_AI]


async def test_ai_judges_a_free_sentence(ctx, tg, no_ai, monkeypatch) -> None:
    async def check(*args: Any, **kwargs: Any) -> ai_german.CheckOut:
        return ai_german.CheckOut(verdict="almost", correct="Ich trinke Tee.", explanation="Артикль здесь не нужен.")

    monkeypatch.setattr(ai_german, "check_answer", check)
    ex = await _sentence(ctx)

    await german_jobs.handle_answer(ctx, {"text": "Ich trinke den Tee", "message_id": 557, "exercise_id": ex.id})

    row = await _get(ctx, ex.id)
    assert (row.status, row.result) == (german.DONE, "almost")
    assert "Артикль здесь не нужен" in tg.texts[0]


async def test_no_exercise_waiting_is_free_practice(ctx, tg, no_ai, monkeypatch) -> None:
    async def free(*args: Any, **kwargs: Any) -> ai_german.FreeOut:
        return ai_german.FreeOut(lang="de", ok=False, german="Ich bin müde.", russian="Я устал.", explanation="ü")

    monkeypatch.setattr(ai_german, "free_practice", free)

    await german_jobs.handle_answer(ctx, {"text": "Ich bin mude", "message_id": 558, "since": ctx_now().isoformat()})

    [text] = tg.texts
    assert "Ich bin müde." in text


async def test_vocabulary_from_the_ai(ctx, tg, no_ai, monkeypatch) -> None:
    async def words(*args: Any, **kwargs: Any) -> list[ai_german.VocabWord]:
        return [
            ai_german.VocabWord(de="Gurke", article="die", plural="Gurken", ru="огурец", pos="noun"),
            ai_german.VocabWord(de="Hund", article="der", plural="Hunde", ru="собака", pos="noun"),
        ]

    monkeypatch.setattr(ai_german, "new_words", words)
    async with ctx.sessionmaker() as s:
        await german.seed(s)
        await s.commit()

    await german_jobs.handle_vocab(ctx, {})

    assert tg.texts == [gv.vocab_added(1)]


# --- review fixes --------------------------------------------------------------------------------------------------


def _forward(updates, text: str):
    origin = MessageOriginHiddenUser(type="hidden_user", date=T0, sender_user_name="Канал")
    return updates.message(text, forward_origin=origin)


async def test_late_updates_keep_the_time_they_were_sent(feed, updates, seed, frozen) -> None:
    """After a downtime both arrive at once: 20 minutes apart when sent, so the dump mode is over for the second."""
    sent = frozen.now
    frozen.advance(minutes=30)
    await feed(updates.message("#св идея", date=sent))
    await feed(updates.message("позвонить врачу завтра в 9", date=sent + timedelta(minutes=20)))

    _, second = await seed.raws()
    assert second.raw_json[ingest.MODE_KEY] == {"mode": "reminder", "explicit": False}


async def test_a_forwarded_posts_hashtags_are_not_a_mode(feed, updates, seed, ctx) -> None:
    await feed(_forward(updates, "Урок немецкого #deutsch #свалка"))

    [raw] = await seed.raws()
    assert raw.raw_json[ingest.MODE_KEY] == {"mode": "reminder", "explicit": False}
    assert await mode_svc.current(ctx, ctx_now()) == "reminder"
    assert [j.kind for j in await seed.jobs()] == ["message"]


async def test_a_forward_in_the_german_mode_is_saved(feed, updates, seed, ctx) -> None:
    await feed(updates.message("#de"))
    await feed(_forward(updates, "Интересная статья"))

    [raw] = await seed.raws()
    assert raw.text == "Интересная статья"
    assert await mode_svc.current(ctx, ctx_now()) == "reminder"


async def test_later_on_an_answered_exercise(feed, updates, ctx, tg) -> None:
    ex = await _exercise(ctx)
    await feed(updates.callback(DeCb(a="opt", id=ex.id, v=2), message_id=900))
    tg.clear()

    await feed(updates.callback(DeCb(a="later", id=ex.id), message_id=900))

    assert tg.toasts == [gv.ALREADY_DONE]
    assert (await _get(ctx, ex.id)).status == german.DONE


async def test_a_wrong_answer_is_not_taken_twice(feed, updates, ctx, tg, frozen) -> None:
    ex = await _exercise(ctx)
    frozen.advance(seconds=5)
    await feed(updates.callback(DeCb(a="opt", id=ex.id, v=0), message_id=900))
    await feed(updates.callback(DeCb(a="opt", id=ex.id, v=2), message_id=900))

    assert tg.toasts == ["❌", gv.ALREADY_TAKEN]
    async with ctx.sessionmaker() as s:
        assert len((await s.scalars(select(DeAnswer))).all()) == 1


async def test_no_times_word_any_case() -> None:
    from dumpbot.bot.routers.german import parse_times

    assert parse_times("Нет") == [] and parse_times("нет.") == []


async def test_a_new_exercise_that_could_not_be_sent_is_dropped(ctx, tg, no_ai) -> None:
    from aiogram.exceptions import TelegramNetworkError
    from aiogram.methods import SendMessage

    tg.fail(SendMessage, TelegramNetworkError(method=None, message="down"))  # type: ignore[arg-type]
    with pytest.raises(TelegramNetworkError):
        await german_jobs.handle_send(ctx, {"origin": "demand"})

    async with ctx.sessionmaker() as s:
        assert (await s.scalars(select(DeExercise))).all() == []


async def test_a_reply_to_an_earlier_message_of_a_resent_exercise(ctx, tg, no_ai, frozen) -> None:
    ex = await _exercise(ctx, message_id=800)
    async with ctx.sessionmaker() as s:
        row = await s.get(DeExercise, ex.id)
        row.status, row.retry_at, row.answered_at = german.QUEUED, ctx_now(), ctx_now()
        await s.commit()
    frozen.advance(minutes=1)

    await german_jobs.handle_send(ctx, {"origin": "queue"})

    async with ctx.sessionmaker() as s:
        assert (await german.by_message(s, 800)).id == ex.id
        resent = await s.get(DeExercise, ex.id)
        assert resent.message_id != 800 and resent.answered_at is None
        assert (await german.by_message(s, resent.message_id)).id == ex.id


async def test_a_manual_level_change_restarts_the_level_window(feed, updates, ctx, sessionmaker, frozen) -> None:
    async with sessionmaker() as s:
        for i in range(20):
            s.add(DeAnswer(level=1, result="right", created_at=ctx_now() - timedelta(hours=1, minutes=i)))
        await s.commit()
    await feed(updates.callback(DeCb(a="up"), message_id=900))
    await feed(updates.callback(DeCb(a="down"), message_id=900))
    frozen.advance(minutes=1)
    ex = await _exercise(ctx, "pick_ru")

    await german_jobs.finish_answer(ctx, ex.id, Verdict("right", "x"), Prefs(), ctx_now(), reply_to=None)

    async with sessionmaker() as s:
        assert (await load_prefs(s, ctx.owner_id)).de_level == 1  # the old 20 answers do not lift it again
