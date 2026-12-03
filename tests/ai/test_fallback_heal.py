"""A fallback model chutes has dropped is replaced by itself (``ChutesClient.fallback``): the model list of
``GET /models`` tells which models exist and what they take, a configured fallback that is not listed (or answered
404) gets a usable stand-in (``LLM_FALLBACK_CANDIDATES`` first, then the cheapest; structured outputs first, JSON mode
next), and no request goes to a model known to be missing.

A 404 of a model the list still offers lasts until the next list (a chute being redeployed answers 404 for a while):
only a model the list no longer offers, or one that answers 404 again after a fresh list, is gone for sure, and only
then is the owner told (``ExtractOutput.missing_fallback``).

The fake list mirrors chutes in November 2026: ``Qwen/Qwen3-32B-TEE`` (the fallback configured here) is gone, and
only the primary and ``Qwen/Qwen3.8-27B-TEE`` advertise structured outputs.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from dumpbot import clock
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
GOOD = {"intent": "save", "items": [{"kind": "reminder", "title": "Купить наушники"}]}
PICTURE = {"image": {"description": "Кот"}, "items": [{"kind": "meme", "title": "Кот"}]}
STEPS = {"steps": [{"title": "Собрать документы"}, {"title": "Записаться"}]}
UNAVAILABLE = "No instances available (yet) for chute_id=abc"
NOT_FOUND = '{"detail":"model not found"}'
NO_CORD = "No matching cord found!"  # what a chute being redeployed answers
HEDGE = 0.2
HANG = 30.0
LATER = {"hours": 7}  # past the 6 h the model list is kept: the next call fetches it again


def live(fake: Any, *extra: dict[str, Any], without: str | None = None) -> None:
    """The model list as chutes has it now (plus ``extra`` entries, less ``without``)."""
    entries = [
        fake.entry(GEMMA, (0.12, 0.37), image=True, features=("json_mode", "structured_outputs", "reasoning")),
        fake.entry(QWEN38, (0.039, 1.25), image=True, features=("json_mode", "structured_outputs")),
        fake.entry(QWEN_VL, (0.25, 2.0), image=True, features=("json_mode",)),
        fake.entry(KIMI, (0.39, 1.8), image=True, features=("json_mode",)),
        fake.entry(DEEPSEEK, (0.44, 1.32), features=("json_mode",)),
        fake.entry(GLM, None, features=()),
        *extra,
    ]
    fake.set_catalog(*[e for e in entries if e["id"] != without])


async def answer_404(fake: Any, client: ChutesClient, model: str, body: str = NOT_FOUND) -> None:
    """``model`` answers 404 to a call of its own (it is known missing from then on)."""
    fake.chat_error(404, body, model=model)
    with pytest.raises(AIModelNotFound):
        await client.chat(purpose="extract", model=model, messages=[{"role": "user", "content": "hi"}])


def make_input(**overrides: Any) -> ExtractInput:
    values: dict[str, Any] = {"text": "купить наушники", "source": "text", "now": NOW, "prefs": WARSAW}
    values.update(overrides)
    return ExtractInput(**values)


def picture() -> ExtractInput:
    return make_input(text="", source="photo", images=[(b"img", "image/jpeg")])


def told(out: Any) -> tuple[str | None, str | None]:
    """What the processor tells the owner: (the dropped fallback, its stand-in)."""
    return out.missing_fallback, out.fallback_stand_in


class FrozenClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> FrozenClock:
    fc = FrozenClock(NOW)
    monkeypatch.setattr(clock, "utcnow", fc)
    return fc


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
    assert (out.model, *told(out)) == (QWEN38, QWEN, QWEN38)


async def test_the_hedge_asks_the_stand_in(fake, hedged_client):
    client, settings = hedged_client
    live(fake)
    fake.chat_json(GOOD, model=GEMMA, delay=HANG)
    fake.chat_json(GOOD, model=QWEN38)

    started = time.monotonic()
    out = await extract(client, settings, make_input())

    assert out.model == QWEN38 and fake.chat_models == [GEMMA, QWEN38]
    assert HEDGE <= time.monotonic() - started < 2.0
    assert told(out) == (QWEN, QWEN38)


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


async def test_candidates_that_are_unlisted_unpriced_missing_or_the_primary_are_skipped(fake, make_settings):
    live(fake)
    settings = make_settings(llm_fallback_candidates=[GEMMA, GLM, "gone/model", QWEN_VL, KIMI])
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        assert client.fallback() == Fallback(QWEN_VL, gone=QWEN, certain=True)
        await answer_404(fake, client, QWEN_VL)
        assert client.fallback() == Fallback(KIMI, gone=QWEN, certain=True)
    finally:
        await client.close()


async def test_candidates_with_structured_outputs_stand_in_first(fake, make_settings):
    live(fake)
    settings = make_settings(llm_fallback_candidates=[DEEPSEEK, QWEN_VL, QWEN38])
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        assert client.fallback() == Fallback(QWEN38, gone=QWEN, certain=True)  # named last, the schema as asked
        await answer_404(fake, client, QWEN38)
        assert client.fallback() == Fallback(DEEPSEEK, gone=QWEN, certain=True)  # JSON mode will do: the first named
    finally:
        await client.close()


async def test_losing_the_default_fallback_still_leaves_a_stand_in(fake, make_settings):
    # LLM_FALLBACK_MODEL=Qwen3.8 is the default and the only model besides the primary with structured outputs: when
    # chutes drops it too, a JSON-mode model of the default candidates stands in (the client steps down on HTTP 400).
    live(fake, without=QWEN38)
    settings = make_settings(llm_fallback_model=QWEN38, llm_cooldown_s=0)
    client = ChutesClient(settings)
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)
    fake.chat_json(GOOD, model=QWEN_VL)
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)
    fake.chat_json(PICTURE, model=QWEN_VL)
    try:
        out = await extract(client, settings, make_input())
        assert (out.model, *told(out)) == (QWEN_VL, QWEN38, QWEN_VL)
        out = await extract(client, settings, picture())  # the configured vision fallback is still there
        assert (out.model, *told(out)) == (QWEN_VL, None, None)
    finally:
        await client.close()
    assert fake.chat_models == [GEMMA, QWEN_VL, GEMMA, QWEN_VL]


async def test_the_vision_stand_in_takes_pictures(fake, make_settings):
    live(fake, without=QWEN_VL)
    settings = make_settings(llm_fallback_candidates=[DEEPSEEK, KIMI])
    client = ChutesClient(settings)
    fake.chat_error(503, UNAVAILABLE, model=GEMMA)
    fake.chat_json(PICTURE, model=KIMI)
    try:
        out = await extract(client, settings, picture())
        assert client.fallback() == Fallback(DEEPSEEK, gone=QWEN, certain=True)  # text only is fine for text
    finally:
        await client.close()

    assert fake.chat_models == [GEMMA, KIMI]  # DeepSeek takes no pictures
    assert fake.chat_requests[1]["messages"][1]["content"][1]["type"] == "image_url"
    assert (out.model, *told(out)) == (KIMI, QWEN_VL, KIMI)


async def test_the_cheapest_usable_model_when_no_candidate_fits_structured_outputs_first(fake, make_settings):
    fake.set_catalog(
        fake.entry(GEMMA, (0.12, 0.37), image=True),  # the cheapest with structured outputs, but it is the primary
        fake.entry("tiny/json", (0.01, 0.02), features=("json_mode",)),
        fake.entry("tiny/plain", (0.005, 0.01), features=()),
        fake.entry(GLM, None, features=()),
        fake.entry(DEEPSEEK, (0.44, 1.32)),
        fake.entry("cheap/one", (0.2, 0.5)),
        fake.entry("cheap/vision", (0.3, 0.6), image=True),
    )
    settings = make_settings(llm_fallback_candidates=["gone/model"])
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        assert client.fallback() == Fallback("cheap/one", gone=QWEN, certain=True)
        assert client.fallback(vision=True) == Fallback("cheap/vision", gone=QWEN_VL, certain=True)

        for model in ("cheap/one", "cheap/vision", DEEPSEEK):
            await answer_404(fake, client, model)
        assert client.fallback() == Fallback("tiny/json", gone=QWEN, certain=True)  # JSON mode before the cheaper
        assert client.fallback(vision=True) == Fallback(None, gone=QWEN_VL, certain=True)
        await answer_404(fake, client, "tiny/json")
        assert client.fallback() == Fallback("tiny/plain", gone=QWEN, certain=True)  # priced is enough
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
        assert (out.model, *told(out)) == (GEMMA, QWEN, None)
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
        assert (out.model, *told(out)) == (QWEN, None, None)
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
        assert client.fallback() == Fallback(None, gone=QWEN)
    finally:
        await client.close()


async def test_no_word_about_a_dropped_fallback_until_the_model_list_tells(fake, make_settings, frozen):
    # The first GET /models after a deploy fails and the old fallback answers 404: "nothing can stand in" would be
    # wrong (nothing is known yet) and contradicted ten minutes later.
    fake.set_models("boom", status=500)
    settings = make_settings(llm_cooldown_s=0)
    client = ChutesClient(settings)
    try:
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_error(404, NOT_FOUND, model=QWEN)
        with pytest.raises(AIUnavailable):
            await extract(client, settings, make_input())
        fake.chat_json(GOOD, model=GEMMA)
        out = await extract(client, settings, make_input())
        assert (out.model, *told(out)) == (GEMMA, None, None)

        live(fake)  # the list is back, without it
        frozen.advance(minutes=11)
        fake.chat_json(GOOD, model=GEMMA)
        out = await extract(client, settings, make_input())
        assert told(out) == (QWEN, QWEN38)  # one word, the right one
    finally:
        await client.close()


async def test_an_empty_model_list_is_no_list(fake, client):
    fake.set_catalog()
    await client.refresh_models()
    assert client.listed(QWEN) is None and client.fallback() == Fallback(QWEN)


# --- a 404 of a model chutes still lists ---------------------------------------------------------------------------


async def test_one_404_of_a_listed_fallback_lasts_until_the_next_model_list(fake, make_settings, frozen):
    live(fake)
    settings = make_settings(llm_fallback_model=QWEN38, llm_cooldown_s=0)
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        await answer_404(fake, client, QWEN38, NO_CORD)  # its chute is being redeployed
        assert client.fallback() == Fallback(QWEN_VL, gone=QWEN38)  # for now; not for sure

        fake.chat_requests.clear()
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_json(GOOD, model=QWEN_VL)
        out = await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA, QWEN_VL]
        assert (out.model, *told(out)) == (QWEN_VL, None, None)  # no word to the owner

        frozen.advance(**LATER)  # the next list still offers it: it is asked again
        fake.chat_requests.clear()
        fake.chat_error(503, UNAVAILABLE, model=GEMMA)
        fake.chat_json(GOOD, model=QWEN38)
        out = await extract(client, settings, make_input())
        assert fake.chat_models == [GEMMA, QWEN38]
        assert (out.model, *told(out)) == (QWEN38, None, None)
        assert client.fallback() == Fallback(QWEN38)
    finally:
        await client.close()


async def test_a_stand_in_that_answered_404_is_back_with_the_next_list(fake, make_settings, frozen):
    live(fake)
    client = ChutesClient(make_settings())
    try:
        await client.refresh_models()
        await answer_404(fake, client, QWEN38, NO_CORD)
        assert client.fallback() == Fallback(QWEN_VL, gone=QWEN, certain=True)
        frozen.advance(**LATER)
        await client.refresh_models()
        assert client.fallback() == Fallback(QWEN38, gone=QWEN, certain=True)
    finally:
        await client.close()


async def test_a_fallback_answering_404_again_after_a_fresh_list_is_gone_for_sure(fake, make_settings, frozen):
    live(fake, fake.entry(QWEN, (0.104, 0.416)))  # chutes still lists the model it dropped
    settings = make_settings(llm_cooldown_s=0)
    client = ChutesClient(settings)
    try:
        await client.refresh_models()
        await answer_404(fake, client, QWEN)
        assert client.fallback() == Fallback(QWEN38, gone=QWEN)

        for _ in range(2):  # every list fetch: one more try, then its stand-in in the same message
            frozen.advance(**LATER)
            fake.chat_requests.clear()
            for _ in range(2):
                fake.chat_error(503, UNAVAILABLE, model=GEMMA)
            fake.chat_error(404, NOT_FOUND, model=QWEN)
            fake.chat_json(GOOD, model=QWEN38)
            fake.chat_json(GOOD, model=QWEN38)
            first = await extract(client, settings, make_input())
            second = await extract(client, settings, make_input())
            assert fake.chat_models == [GEMMA, QWEN, QWEN38, GEMMA, QWEN38]
            assert (first.model, *told(first)) == (QWEN38, QWEN, QWEN38)  # now the owner hears of it
            assert told(second) == (QWEN, QWEN38)
            assert client.fallback() == Fallback(QWEN38, gone=QWEN, certain=True)
    finally:
        await client.close()


async def test_a_404_during_a_list_fetch_outlasts_that_list(fake, make_settings, frozen):
    live(fake)
    client = ChutesClient(make_settings(llm_fallback_model=QWEN38))
    try:
        await client.refresh_models()
        frozen.advance(**LATER)
        fake.set_models(fake.models_reply.body, delay=0.3)
        refresh = asyncio.create_task(client.refresh_models())
        await asyncio.sleep(0)  # the fetch is on its way
        await answer_404(fake, client, QWEN38)
        await refresh
        assert client.is_missing(QWEN38)  # the list was read before the 404: it says nothing about it
        assert client.fallback() == Fallback(QWEN_VL, gone=QWEN38)
    finally:
        await client.close()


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
        assert (out.model, *told(out)) == (QWEN38, None, None)  # one 404 of a listed model: maybe passing
        assert client.fallback() == Fallback(QWEN38, gone=QWEN)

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
        assert client.fallback() == Fallback(QWEN_VL, gone=QWEN)  # the next candidate
    finally:
        await client.close()


async def test_no_stand_in_while_the_primary_answers(fake, hedged_client):
    client, settings = hedged_client
    live(fake, fake.entry(QWEN, (0.104, 0.416)))
    fake.chat_json(GOOD, model=GEMMA, delay=0.6)
    fake.chat_error(404, NOT_FOUND, model=QWEN)  # the parallel request at 0.2 s

    out = await extract(client, settings, make_input())

    assert out.model == GEMMA and fake.chat_models == [GEMMA, QWEN]
    assert client.fallback() == Fallback(QWEN38, gone=QWEN)  # ready for the next message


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
    assert (out.model, *told(out)) == (QWEN38, None, None)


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


async def test_the_fallback_is_logged_when_it_changes(fake, client, caplog, frozen):
    caplog.set_level(logging.INFO, logger="dumpbot.ai.client")
    live(fake, fake.entry(QWEN, (0.104, 0.416)))
    await client.refresh_models()
    for _ in range(2):
        for _ in range(3):
            assert client.fallback() == Fallback(QWEN)
        await answer_404(fake, client, QWEN)
        for _ in range(3):
            assert client.fallback().model == QWEN38
        frozen.advance(**LATER)
        await client.refresh_models()

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("fallback model")]
    assert lines == [
        f"fallback model for text: {QWEN}",
        f"fallback model {QWEN} for text answered 404, {QWEN38} stands in until the next model list",
        f"fallback model for text: {QWEN}",
        f"fallback model {QWEN} for text is gone from chutes.ai, {QWEN38} stands in",
    ]
