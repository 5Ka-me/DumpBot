"""End-to-end: chutes drops the fallback model (``LLM_FALLBACK_MODEL`` here is ``Qwen/Qwen3-32B-TEE``). The model
list (GET /v1/models) no longer has it, or it answers 404 in the middle of a message: a usable model from
``LLM_FALLBACK_CANDIDATES`` stands in, the dropped one is not asked again (while the list still has it: once per list
fetch), and the owner hears about it once, when it is gone for sure.
Harness: conftest.py (``e2e``); reference time Tue 2026-10-06 10:12 Europe/Warsaw.
"""

from __future__ import annotations

from typing import Any

import pytest

PRIMARY = "google/gemma-4-31B-turbo-TEE"
FALLBACK = "Qwen/Qwen3-32B-TEE"
STAND_IN = "Qwen/Qwen3.8-27B-TEE"
NOTICE = (
    "⚠️ Запасной модели <code>Qwen/Qwen3-32B-TEE</code> больше нет на chutes.ai — теперь подстраховывает "
    "<code>Qwen/Qwen3.8-27B-TEE</code>. Чтобы закрепить, поставь <code>LLM_FALLBACK_MODEL=Qwen/Qwen3.8-27B-TEE</code> "
    "в настройках Render (или .env)."
)


@pytest.fixture
def llm_settings() -> dict[str, Any]:
    return {"llm_hedge_after_s": 0.2}


def entry(model: str, price_in: float, price_out: float, *, structured: bool = True) -> dict[str, Any]:
    return {
        "id": model,
        "pricing": {"prompt": price_in, "completion": price_out},
        "input_modalities": ["text", "image"],
        "supported_features": ["json_mode", "structured_outputs"] if structured else ["json_mode"],
    }


def chutes_now(*extra: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        entry(PRIMARY, 0.12, 0.37),
        entry(STAND_IN, 0.039, 1.25),
        entry("Qwen/Qwen3.6-27B-TEE", 0.25, 2.0, structured=False),
        {"id": "zai-org/GLM-5.3", "pricing": None},
        *extra,
    ]


def task(title: str) -> dict[str, Any]:
    return {
        "intent": "save",
        "items": [{"kind": "reminder", "title": title, "when": {"text": "завтра в 11", "day": "+1"}}],
    }


def notices(e2e: Any) -> list[str]:
    return [c.text for c in e2e.tg.sent if "Запасной модели" in c.text]


async def test_a_fallback_chutes_no_longer_lists_is_replaced_and_reported_once(e2e: Any) -> None:
    e2e.ai.models = chutes_now()
    e2e.ai.slow[PRIMARY] = 30.0  # never answers in time: the parallel request decides
    for title in ("Позвонить в банк", "Оплатить интернет"):
        e2e.ai.script(title, task(title))
        message_id = e2e.tg.push_message(title)
        card = await e2e.card_for(message_id)
        await e2e.idle()
        assert card.text.startswith(f"📌 <b>{title}</b>")
        assert (await e2e.item(title)).ai_model == STAND_IN

    assert [r.model for r in e2e.ai.extraction_requests()] == [PRIMARY, STAND_IN, PRIMARY, STAND_IN]
    assert notices(e2e) == [NOTICE]


async def test_a_fallback_answering_404_hands_the_message_to_its_stand_in(e2e: Any) -> None:
    e2e.ai.models = chutes_now(entry(FALLBACK, 0.104, 0.416))  # still listed, but gone
    e2e.ai.gone.add(FALLBACK)
    e2e.ai.down.add(PRIMARY)
    for title in ("Позвонить в банк", "Оплатить интернет"):
        e2e.ai.script(title, task(title))
        message_id = e2e.tg.push_message(title)
        await e2e.card_for(message_id)
        await e2e.idle()
        assert (await e2e.item(title)).ai_model == STAND_IN

    # Message 1: the primary 503, the fallback 404, its stand-in answers. Message 2: the primary is paused, the
    # stand-in answers alone.
    assert [r.model for r in e2e.ai.extraction_requests()] == [PRIMARY, FALLBACK, STAND_IN, STAND_IN]
    assert notices(e2e) == []  # chutes still lists it: one 404 may pass (a chute being redeployed)

    # The next model list (6 h later) still lists it: it is asked once more, answers 404 again, and is gone for sure.
    e2e.clock.advance(hours=7)
    e2e.ai.script("Сдать отчёт", task("Сдать отчёт"))
    await e2e.card_for(e2e.tg.push_message("Сдать отчёт"))
    await e2e.idle()
    assert (await e2e.item("Сдать отчёт")).ai_model == STAND_IN
    # The primary is still paused: the fallback stands in for it, its 404 hands over to the primary, then the stand-in.
    assert [r.model for r in e2e.ai.extraction_requests()][4:] == [FALLBACK, PRIMARY, STAND_IN]
    assert notices(e2e) == [NOTICE]
