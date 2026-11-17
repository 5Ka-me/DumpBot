"""Settings: DATABASE_URL as hosts hand it out gets the asyncpg driver; the free-hosting switches (MIGRATE_ON_START,
KEEPALIVE_URL / KEEPALIVE_INTERVAL_S) and their limits; the fallback models and their stand-ins."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from dumpbot.config import KEEPALIVE_DEFAULT_S, KEEPALIVE_MAX_S, KEEPALIVE_MIN_S, Settings

RENDER_IDLE_S = 15 * 60  # Render's free web service spins down after 15 minutes without inbound requests
SUPABASE = "postgres.abcdefghijkl:p%40ss%25word@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DATABASE_URL",
        "MIGRATE_ON_START",
        "KEEPALIVE_URL",
        "KEEPALIVE_INTERVAL_S",
        "LLM_FALLBACK_MODEL",
        "VISION_FALLBACK_MODEL",
        "LLM_FALLBACK_CANDIDATES",
    ):
        monkeypatch.delenv(key, raising=False)


def make(**overrides: Any) -> Settings:
    return Settings(_env_file=None, bot_token="1:x", chutes_api_key="k", **overrides)  # type: ignore[call-arg]


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg2"])
def test_database_url_gets_the_asyncpg_driver(scheme: str) -> None:
    assert make(database_url=f"{scheme}://{SUPABASE}").database_url == f"postgresql+asyncpg://{SUPABASE}"


def test_database_url_from_the_environment_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"postgresql://{SUPABASE}")
    assert make().database_url == f"postgresql+asyncpg://{SUPABASE}"


def test_default_and_asyncpg_urls_are_kept() -> None:
    assert make().database_url == "postgresql+asyncpg://dump:dump@127.0.0.1:5432/dump"
    assert make(database_url=f"postgresql+asyncpg://{SUPABASE}").database_url == f"postgresql+asyncpg://{SUPABASE}"


def test_free_hosting_switches_are_off_by_default() -> None:
    settings = make()
    assert settings.migrate_on_start is False
    assert settings.keepalive_url == ""
    assert settings.keepalive_interval_s == 270


def test_free_hosting_switches_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIGRATE_ON_START", "true")
    monkeypatch.setenv("KEEPALIVE_URL", "https://dump-bot.onrender.com/healthz")
    monkeypatch.setenv("KEEPALIVE_INTERVAL_S", "300")
    settings = make()
    assert settings.migrate_on_start is True
    assert settings.keepalive_url == "https://dump-bot.onrender.com/healthz"
    assert settings.keepalive_interval_s == 300


def test_keepalive_limits_beat_the_idle_limit() -> None:
    assert KEEPALIVE_MIN_S <= KEEPALIVE_DEFAULT_S <= KEEPALIVE_MAX_S < RENDER_IDLE_S
    # one lost ping still leaves room for the next one before the host's idle limit
    assert 2 * KEEPALIVE_MAX_S < RENDER_IDLE_S
    assert KEEPALIVE_MAX_S <= 420 and 240 <= KEEPALIVE_DEFAULT_S <= 300


@pytest.mark.parametrize("value", [0, 59.9, 420.1, 840, RENDER_IDLE_S, 1800])
def test_an_interval_out_of_limits_never_stops_the_bot(value: float) -> None:
    """Settings takes any interval: ``bot.app.default_keepalive`` keeps it within limits, and only when keep-alive is
    on. A bad KEEPALIVE_INTERVAL_S must not stop a bot (exit code 2) that may not even use keep-alive."""
    assert make(keepalive_interval_s=value).keepalive_interval_s == value
    assert make(keepalive_interval_s=value, keepalive_url="https://dump-bot.onrender.com/healthz").keepalive_url


@pytest.mark.parametrize(("raw", "expected"), [("900", 900), ("1800", 1800), ("0", 0), ("", 270), ("  ", 270)])
def test_interval_from_the_environment(monkeypatch: pytest.MonkeyPatch, raw: str, expected: float) -> None:
    monkeypatch.setenv("KEEPALIVE_INTERVAL_S", raw)
    assert make().keepalive_interval_s == expected


def test_a_malformed_interval_is_still_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KEEPALIVE_INTERVAL_S", "10m")
    with pytest.raises(ValidationError) as caught:
        make()
    assert [err["loc"] for err in caught.value.errors()] == [("keepalive_interval_s",)]


def test_fallback_models_by_default() -> None:
    settings = make()
    assert settings.llm_fallback_model == "Qwen/Qwen3.8-27B-TEE"
    assert settings.vision_fallback_model == "Qwen/Qwen3.6-27B-TEE"
    assert settings.llm_fallback_candidates == [
        "Qwen/Qwen3.8-27B-TEE",
        "Qwen/Qwen3.6-27B-TEE",
        "deepseek-ai/DeepSeek-V4-Flash-0731-TEE",
        "moonshotai/Kimi-K2.6-TEE",
    ]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("moonshotai/Kimi-K2.6-TEE", ["moonshotai/Kimi-K2.6-TEE"]),
        (" a/one , b/two,,c/three ", ["a/one", "b/two", "c/three"]),
        ("", []),
    ],
)
def test_fallback_candidates_from_the_environment_are_comma_separated(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: list[str]
) -> None:
    monkeypatch.setenv("LLM_FALLBACK_CANDIDATES", raw)
    assert make().llm_fallback_candidates == expected
