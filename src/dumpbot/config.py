"""Process configuration from environment / .env.

User-editable preferences (timezone, slot times, quiet hours, budget...) live in the DB
(see ``domain.prefs.Prefs``); env values here only seed their defaults.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from dumpbot.db.engine import normalize_url

# Render's free web service spins down after 15 minutes (900 s) without inbound HTTP requests: a keep-alive ping must
# come often enough that one lost ping still leaves room for the next one within that window (KEEPALIVE_MAX_S * 2 <
# 900; a failed ping is also retried sooner, ``keepalive.RETRY_S``). ``bot.app.keepalive_interval`` validates the
# interval against these limits (out of them: the nearest limit, with a warning); Settings accepts any value, so a bad
# interval never stops a bot that does not even use keep-alive.
KEEPALIVE_MIN_S = 60.0
KEEPALIVE_MAX_S = 420.0
KEEPALIVE_DEFAULT_S = 270.0

# Stand-ins for a fallback model chutes has dropped (``ai.client.ChutesClient.fallback``), most preferred first among
# models with the same JSON support (structured outputs, then JSON mode; in November 2026 only Qwen3.8 has the former).
DEFAULT_FALLBACK_CANDIDATES = (
    "Qwen/Qwen3.8-27B-TEE",
    "Qwen/Qwen3.6-27B-TEE",
    "deepseek-ai/DeepSeek-V4-Flash-0731-TEE",
    "moonshotai/Kimi-K2.6-TEE",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Telegram
    bot_token: SecretStr
    # 0 = not configured yet: the bot answers /start from anyone with their Telegram ID.
    owner_id: int = 0

    # Database (async SQLAlchemy URL, asyncpg driver). postgres:// and postgresql:// (as Supabase / Render hand them
    # out) are switched to the asyncpg driver; everything else in the URL stays as given.
    database_url: str = "postgresql+asyncpg://dump:dump@127.0.0.1:5432/dump"

    # chutes.ai (OpenAI-compatible chat API)
    chutes_api_key: SecretStr
    chutes_base_url: str = "https://llm.chutes.ai/v1"
    llm_model: str = "google/gemma-4-31B-turbo-TEE"  # text + image, structured outputs
    llm_fallback_model: str = "Qwen/Qwen3.8-27B-TEE"  # text + image, structured outputs
    vision_fallback_model: str = "Qwen/Qwen3.6-27B-TEE"  # text + image
    # A fallback model chutes no longer has (404, or not in GET /models) is replaced by the first of these that the
    # list shows usable (priced; images for VISION_FALLBACK_MODEL), structured outputs first, then JSON mode; else by
    # the cheapest usable model, in the same order. Comma-separated in the environment; empty = straight to the list.
    llm_fallback_candidates: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_FALLBACK_CANDIDATES)
    )
    llm_timeout_s: float = 60.0
    # docs/features/iteration-3.md §1. After a 429 / timeout / 5xx a model is skipped this long while its fallback
    # works (in process memory); 0 = never skipped.
    llm_cooldown_s: float = 600.0
    # No valid answer from the primary model this long -> the fallback model is asked in parallel and the first valid
    # answer wins; 0 = no parallel request (the fallback only after the primary fails).
    llm_hedge_after_s: float = 12.0
    llm_max_tokens: int = 1500
    # Used when the live price list (GET /models) is unavailable, USD per 1M tokens.
    llm_fallback_price_in: float = 1.0
    llm_fallback_price_out: float = 3.0

    # Speech-to-text (community Whisper chute on chutes.ai, JSON body with base64 audio)
    stt_url: str = "https://vonkaiser-audiodojo.chutes.ai/stt/whisper"
    stt_timeout_s: float = 60.0
    stt_max_duration_s: int = 300  # longer voice/audio is saved without a transcript (STT is billed per GPU second)
    stt_convert_wav: bool = False  # convert OGG/Opus -> 16 kHz mono WAV with ffmpeg before sending
    stt_usd_per_second: float = 0.0005  # billed per started second of GPU time (estimate)

    # Local Whisper service (whisper/, compose profile "whisper"), free; "" = off. Prefs.stt_mode picks the order.
    local_stt_url: str = ""  # e.g. http://whisper:9000
    local_stt_timeout_s: float = 120.0  # CPU transcription; the first request also loads (or downloads) the model

    # Telegram Mini App (docs/features/iteration-2.md §D): the bot's own web server with /api/* and the built
    # frontend, published by Tailscale Funnel (compose profile "miniapp"). Off by default.
    webapp_enabled: bool = False
    webapp_host: str = "0.0.0.0"
    webapp_port: int = 8080
    webapp_url: str = ""  # public HTTPS address for the menu button, e.g. https://dump.<tailnet>.ts.net
    webapp_static_dir: str = "/app/webapp"  # the frontend build (index.html + assets)
    # iPhone Shortcut / any HTTP client (docs/features/shortcut.md): ``POST /capture`` with ``Authorization: Bearer
    # <token>`` on the same web server (needs WEBAPP_ENABLED). "" or shorter than 24 characters = the endpoint is off.
    capture_token: SecretStr = SecretStr("")

    # Seeds for the per-user preferences row
    default_tz: str = "Europe/Warsaw"
    default_budget_usd: float = 5.0

    # Runtime
    log_level: str = "INFO"
    heartbeat_file: str = "/tmp/heartbeat"
    scheduler_interval_s: float = 30.0
    # A downtime at least this long gets its silent notice even when it affected nothing (workers.scheduler, step 5);
    # 0 = only when something was affected.
    downtime_notice_after_min: float = 30.0

    # Free hosting (README, "Бесплатный хостинг: Render + Supabase").
    # Apply Alembic migrations before starting (hosts without a separate migrate step, e.g. Render's free tier).
    # Docker Compose keeps it off: its one-shot "migrate" service does this.
    migrate_on_start: bool = False
    # GET this address every keepalive_interval_s from inside the process ("" = off), e.g.
    # https://<service>.onrender.com/healthz: the request comes back through the host's edge as inbound traffic, so a
    # free web service that sleeps without inbound requests stays awake (long polling is outbound only).
    keepalive_url: str = ""
    keepalive_interval_s: float = KEEPALIVE_DEFAULT_S  # empty = the default; limits: KEEPALIVE_MIN_S..KEEPALIVE_MAX_S

    @field_validator("database_url")
    @classmethod
    def _asyncpg_driver(cls, value: str) -> str:
        return normalize_url(value)

    @field_validator("llm_fallback_candidates", mode="before")
    @classmethod
    def _comma_separated(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("keepalive_interval_s", mode="before")
    @classmethod
    def _blank_interval_is_default(cls, value: object) -> object:
        return KEEPALIVE_DEFAULT_S if isinstance(value, str) and not value.strip() else value
