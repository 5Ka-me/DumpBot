"""A fallback model chutes has dropped is replaced by itself (``ChutesClient.fallback``): the model list of
``GET /models`` tells which models exist and what they take, a configured fallback that is not listed (or answered
404) gets a usable stand-in (``LLM_FALLBACK_CANDIDATES`` first, then the cheapest), and no request goes to a model
known to be missing.

The fake list mirrors chutes in November 2026: ``Qwen/Qwen3-32B-TEE`` (the fallback configured here) is gone.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest

from dumpbot.ai.client import AIConfigError, AIModelNotFound, AIUnavailable, ChutesClient, Fallback
from dumpbot.ai.extract import ExtractInput, SplitInput, answer_query, extract, split_steps
from dumpbot.domain.prefs import Prefs

GEMMA = "google/gemma-4-31B-turbo-TEE"
QWEN = "Qwen/Qwen3-32B-TEE"  # LLM_FALLBACK_MODEL of these tests: gone from chutes
QWEN_VL = "Qwen/Qwen3.6-27B-TEE"  # VISION_FALLBACK_MODEL
QWEN38 = "Qwen/Qwen3.8-27B-TEE"
DEEPSEEK = "deepseek-ai/DeepSeek-V4-Flash-0731-TEE"
KIMI = "moonshotai/Kimi-K2.6-TEE"
GLM = "zai-org/GLM-5.3"  # announced: no prices, no features
NOW = datetime(2026, 11, 4, 12, 5, tzinfo=UTC)
WARSAW = Prefs(tz="Europe/Warsaw")
GOOD = {"intent": "save", "items": [{"kind": "purchase", "title": "Купить наушники"}]}
PICTURE = {"image": {"description": "Кот"}, "items": [{"kind": "meme", "title": "Кот"}]}
STEPS = {"steps": [{"title": "Собрать документы"}, {"title": "Записаться"}]}
UNAVAILABLE = "No instances available (yet) for chute_id=abc"
NOT_FOUND = '{"detail":"model not found"}'
HEDGE = 0.2
HANG = 30.0


def live(fake: Any, *extra: dict[str, Any], without: str | None = None) -> None:
    """The model list as chutes has it now (plus ``extra`` entries, less ``without``)."""
    entries = [
        fake.entry(GEMMA, (0.12, 0.37), image=True, features=("json_mode", "structured_outputs", "reasoning")),
        fake.entry(QWEN38, (0.039, 1.25), image=True),
        fake.entry(QWEN_VL, (0.25, 2.0), image=True, features=("json_mode",)),
        fake.entry(KIMI, (0.39, 1.8), image=True),
        fake.entry(DEEPSEEK, (0.44, 1.32)),
        fake.entry(GLM, None, features=()),
        *extra,
    ]
    fake.set_catalog(*[e for e in entries if e["id"] != without])


async def answer_404(fake: Any, client: ChutesClient, model: str) -> None:
    """``model`` answers 404 to a call of its own (it is known missing from then on)."""
    fake.chat_error(404, NOT_FOUND, model=model)
    with pytest.raises(AIModelNotFound):
        await client.chat(purpose="extract", model=model, messages=[{"role": "user", "content": "hi"}])


def make_input(**overrides: Any) -> ExtractInput:
    values: dict[str, Any] = {"text": "купить наушники", "source": "text", "now": NOW, "prefs": WARSAW}
    values.update(overrides)
    return ExtractInput(**values)


def picture() -> ExtractInput:
    return make_input(text="", source="photo", images=[(b"img", "image/jpeg")])


@pytest.fixture
async def hedged_client(make_settings) -> AsyncIterator[tuple[ChutesClient, Any]]:
    settings = make_settings(llm_hedge_after_s=HEDGE)
    client = ChutesClient(settings)
    try:
        yield client, settings
    finally:
        await client.close()


# --- which model stands in ---------------------------------------------------------------------------------------


async def test_a_fallback_chutes_no_longer_lists_gets_the_first_usable_candidate(fake, client, settings):
    live(fake)
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)
    fake.chat_json(GOOD, model=QWEN38)

    out = await extract(client, settings, make_input())

    assert fake.chat_models == [GEMMA, QWEN38]  # never the dropped model: no doomed 404 first
    assert (out.model, out.missing_fallback, out.fallback_stand_in) == (QWEN38, QWEN, QWEN38)


async def test_the_hedge_asks_the_stand_in(fake, hedged_client):
    client, settings = hedged_client
    live(fake)
    fake.chat_json(GOOD, model=GEMMA, delay=HANG)
    fake.chat_json(GOOD, model=QWEN38)

    started = time.monotonic()
    out = await extract(client, settings, make_input())

    assert out.model == QWEN38 and fake.chat_models == [GEMMA, QWEN38]
    assert HEDGE <= time.monotonic() - started < 2.0
    assert (out.missing_fallback, out.fallback_stand_in) == (QWEN, QWEN38)


async def test_a_listed_fallback_stays_even_without_the_features_a_stand_in_needs(fake, make_settings):
    live(fake)
    settings = make_settings(llm_fallback_model=QWEN_VL)  # listed, but no structured outputs
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        assert client.fallback() == Fallback(QWEN_VL)
        assert client.fallback(vision=True) == Fallback(QWEN_VL)
    finally:
        await client.close()


async def test_candidates_that_are_unlisted_unusable_missing_or_the_primary_are_skipped(fake, make_settings):
    live(fake)
    settings = make_settings(llm_fallback_candidates=[GEMMA, GLM, "gone/model", QWEN_VL, KIMI, DEEPSEEK])
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        assert client.fallback() == Fallback(KIMI, gone=QWEN)
        await answer_404(fake, client, KIMI)
        assert client.fallback() == Fallback(DEEPSEEK, gone=QWEN)
    finally:
        await client.close()


async def test_the_vision_stand_in_takes_pictures(fake, make_settings):
    live(fake, without=QWEN_VL)
    settings = make_settings(llm_fallback_candidates=[DEEPSEEK, QWEN38])
    client = ChutesClient(settings)
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)
    fake.chat_json(PICTURE, model=QWEN38)
    try:
        out = await extract(client, settings, picture())
        assert client.fallback() == Fallback(DEEPSEEK, gone=QWEN)  # text only is fine for text
    finally:
        await client.close()

    assert fake.chat_models == [GEMMA, QWEN38]  # DeepSeek takes no pictures
    assert fake.chat_requests[1]["messages"][1]["content"][1]["type"] == "image_url"
    assert (out.model, out.missing_fallback, out.fallback_stand_in) == (QWEN38, QWEN_VL, QWEN38)


async def test_the_cheapest_usable_model_when_no_candidate_fits(fake, make_settings):
    fake.set_catalog(
        fake.entry(GEMMA, (0.12, 0.37), image=True),  # the cheapest, but it is the primary
        fake.entry("tiny/no-schema", (0.01, 0.02), features=("json_mode",)),
        fake.entry(GLM, None, features=()),
        fake.entry(DEEPSEEK, (0.44, 1.32)),
        fake.entry("cheap/one", (0.2, 0.5)),
        fake.entry("cheap/vision", (0.3, 0.6), image=True),
    )
    settings = make_settings(llm_fallback_candidates=["gone/model"])
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        assert client.fallback() == Fallback("cheap/one", gone=QWEN)
        assert client.fallback(vision=True) == Fallback("cheap/vision", gone=QWEN_VL)
    finally:
        await client.close()


async def test_nothing_usable_leaves_the_primary_alone(fake, make_settings):
    fake.set_catalog(fake.entry(GEMMA, (0.12, 0.37), image=True), fake.entry(GLM, None, features=()))
    settings = make_settings(llm_cooldown_s=0)
    client = ChutesClient(settings)
    try:
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        with pytest.raises(AIUnavailable):
            await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA]

        fake.chat_requests.clear()
        fake.chat_json(GOOD, model=GEMMA)
        out = await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA]
        assert (out.model, out.missing_fallback, out.fallback_stand_in) == (GEMMA, QWEN, None)
    finally:
        await client.close()


async def test_an_unknown_model_list_keeps_the_configured_models(fake, make_settings):
    fake.set_models("boom", status=500)
    settings = make_settings(llm_cooldown_s=0)
    client = ChutesClient(settings)
    try:
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_json(GOOD, model=QWEN)
        out = await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA, QWEN]
        assert (out.model, out.missing_fallback, out.fallback_stand_in) == (QWEN, None, None)
        assert client.listed(QWEN) is None and client.fallback() == Fallback(QWEN)

        # It answers 404 now: with no list nothing is known to be usable, so the primary works alone.
        fake.chat_requests.clear()
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_error(404, NOT_FOUND, model=QWEN)
        with pytest.raises(AIUnavailable):
            await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA, QWEN]

        fake.chat_requests.clear()
        fake.chat_json(GOOD, model=GEMMA)
        out = await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA]
        assert (out.missing_fallback, out.fallback_stand_in) == (QWEN, None)
    finally:
        await client.close()


async def test_an_empty_model_list_is_no_list(fake, client):
    fake.set_catalog()
    await client.refresh_models()
    assert client.listed(QWEN) is None and client.fallback() == Fallback(QWEN)


# --- chutes drops the fallback in the middle of a message ---------------------------------------------------------


async def test_a_404_of_the_fallback_brings_its_stand_in_into_the_same_message(fake, make_settings):
    live(fake, fake.entry(QWEN, (0.104, 0.416)))  # still listed: chutes dropped it a minute ago
    settings = make_settings(llm_cooldown_s=0)
    client = ChutesClient(settings)
    try:
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_error(404, NOT_FOUND, model=QWEN)
        fake.chat_json(GOOD, model=QWEN38)
        out = await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA, QWEN, QWEN38]
        assert (out.model, out.missing_fallback, out.fallback_stand_in) == (QWEN38, QWEN, QWEN38)

        fake.chat_requests.clear()  # the next message goes to the stand-in directly
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_json(GOOD, model=QWEN38)
        out = await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA, QWEN38]
        assert out.model == QWEN38
    finally:
        await client.close()


async def test_the_stand_in_is_asked_once_at_most(fake, make_settings):
    live(fake, fake.entry(QWEN, (0.104, 0.416)))
    settings = make_settings(llm_cooldown_s=0)
    client = ChutesClient(settings)
    try:
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_error(404, NOT_FOUND, model=QWEN)
        fake.chat_error(404, NOT_FOUND, model=QWEN38)
        with pytest.raises(AIUnavailable):  # the primary's error: the queue tries again later
            await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA, QWEN, QWEN38]
        assert client.fallback() == Fallback(DEEPSEEK, gone=QWEN)  # the next candidate: QWEN_VL has no schema
    finally:
        await client.close()


async def test_no_stand_in_while_the_primary_answers(fake, hedged_client):
    client, settings = hedged_client
    live(fake, fake.entry(QWEN, (0.104, 0.416)))
    fake.chat_json(GOOD, model=GEMMA, delay=0.6)
    fake.chat_error(404, NOT_FOUND, model=QWEN)  # the parallel request at 0.2 s

    out = await extract(client, settings, make_input())

    assert out.model == GEMMA and fake.chat_models == [GEMMA, QWEN]
    assert (out.missing_fallback, out.fallback_stand_in) == (QWEN, QWEN38)  # ready for the next message


async def test_a_bad_key_brings_no_stand_in(fake, hedged_client):
    client, settings = hedged_client
    live(fake, fake.entry(QWEN, (0.104, 0.416)))
    fake.chat_error(402, "no balance", model=GEMMA, delay=0.4)
    fake.chat_error(404, NOT_FOUND, model=QWEN)

    with pytest.raises(AIConfigError, match="402"):
        await extract(client, settings, make_input())
    assert fake.chat_models == [GEMMA, QWEN]


async def test_a_paused_primary_hands_over_to_the_stand_in_after_all(fake, client, settings):
    live(fake, fake.entry(QWEN, (0.104, 0.416)))
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)
    fake.chat_json(GOOD, model=QWEN)
    assert (await extract(client, settings, make_input())).model == QWEN  # the primary is paused now

    fake.chat_requests.clear()
    fake.chat_error(404, NOT_FOUND, model=QWEN)  # the stand-in for the paused primary is dropped ...
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)  # ... the primary still fails ...
    fake.chat_json(GOOD, model=QWEN38)  # ... and the new stand-in answers
    out = await extract(client, settings, make_input())

    assert fake.chat_models == [QWEN, GEMMA, QWEN38]
    assert (out.model, out.missing_fallback, out.fallback_stand_in) == (QWEN38, QWEN, QWEN38)


# --- every path ----------------------------------------------------------------------------------------------------


async def test_no_request_ever_goes_to_a_model_known_missing(fake, hedged_client):
    client, settings = hedged_client
    live(fake)
    fake.chat_json(GOOD, model=GEMMA, delay=HANG)  # message 1: the hedge
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)  # message 2: the primary fails at once and is paused
    for _ in range(3):  # messages 1 and 2, then message 3 with the primary paused
        fake.chat_json(GOOD, model=QWEN38)
    fake.chat_ok("Завтра созвон.", model=QWEN38)
    fake.chat_json(STEPS, model=QWEN38)

    for _ in range(3):
        assert (await extract(client, settings, make_input())).model == QWEN38
    assert await answer_query(client, settings, "что завтра?", [{"title": "x"}], NOW, WARSAW) == "Завтра созвон."
    split = await split_steps(client, settings, SplitInput(task={"title": "Виза"}, now=NOW, prefs=WARSAW))

    assert split.model == QWEN38
    assert fake.chat_models == [GEMMA, QWEN38, GEMMA, QWEN38, QWEN38, QWEN38, QWEN38]
    assert QWEN not in fake.chat_models


async def test_the_fallback_is_logged_when_it_changes(fake, client, caplog):
    caplog.set_level(logging.INFO, logger="dumpbot.ai.client")
    live(fake, fake.entry(QWEN, (0.104, 0.416)))
    await client.refresh_models()
    for _ in range(3):
        assert client.fallback() == Fallback(QWEN)
    await answer_404(fake, client, QWEN)
    for _ in range(3):
        assert client.fallback() == Fallback(QWEN38, gone=QWEN)

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("fallback model")]
    assert lines == [
        f"fallback model for text: {QWEN}",
        f"fallback model {QWEN} for text is gone from chutes.ai, {QWEN38} stands in",
    ]
