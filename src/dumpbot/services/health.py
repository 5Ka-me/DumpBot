"""Process diagnostics kept in ``app_state``, for hosts whose logs are gone by the time anyone looks (Render's free
tier): when the process last started, why it last stopped and how the keep-alive ping fares.

- ``process:last_start`` ``{"at", "prev"}`` — written at startup (``bot.app.Lifecycle``); ``prev`` is the start of the
  process before, so that an exit stored before it is known to be stale (that process died without a note: SIGKILL,
  an OOM kill);
- ``process:last_exit`` ``{"at", "reason"}`` — at a graceful shutdown (SIGTERM / Ctrl+C: ``shutdown``) and right before
  each ``os._exit`` (``stall``: the watchdog saw a loop make no progress; ``crash``: a background task died);
- ``keepalive:last_ok`` ``{"at"}`` / ``keepalive:last_fail`` ``{"at", "error"}`` — after each keep-alive ping (the
  error is the exception type or the HTTP status, never the URL).

Best effort: every write has a short timeout and a failure is only logged, so diagnostics never break startup,
shutdown or the exit paths. ``/usage`` shows them (``load``, ``views.usage_text``); the downtime notice names the last
exit reason (``workers.scheduler``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dumpbot import clock
from dumpbot.db.models import AppState
from dumpbot.services import app_state

__all__ = [
    "EXIT_CRASH",
    "EXIT_SHUTDOWN",
    "EXIT_STALL",
    "KEEPALIVE_FAIL_KEY",
    "KEEPALIVE_OK_KEY",
    "PROCESS_EXIT_KEY",
    "PROCESS_START_KEY",
    "WRITE_TIMEOUT_S",
    "Health",
    "Recorder",
    "load",
]

log = logging.getLogger(__name__)

PROCESS_START_KEY: Final = "process:last_start"
PROCESS_EXIT_KEY: Final = "process:last_exit"
KEEPALIVE_OK_KEY: Final = "keepalive:last_ok"
KEEPALIVE_FAIL_KEY: Final = "keepalive:last_fail"
_KEYS: Final = (PROCESS_START_KEY, PROCESS_EXIT_KEY, KEEPALIVE_OK_KEY, KEEPALIVE_FAIL_KEY)

EXIT_SHUTDOWN: Final = "shutdown"  # SIGTERM / Ctrl+C: the host stopped (or put to sleep) the service, or a person did
EXIT_STALL: Final = "stall"  # the watchdog: a background loop made no progress
EXIT_CRASH: Final = "crash"  # a background task crashed or returned

WRITE_TIMEOUT_S: Final = 5.0


class Recorder:
    """Writes the diagnostics; each call returns whether the value was stored and never raises (cancellation
    passes through)."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        timeout_s: float = WRITE_TIMEOUT_S,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.timeout_s = timeout_s
        self._now = now  # None: clock.utcnow, looked up at each call (tests freeze it)

    async def put(self, key: str, value: dict[str, Any] | Callable[[Any], dict[str, Any]]) -> bool:
        """Store ``value`` under ``key``; a callable gets the stored value first and returns the new one."""
        try:
            async with asyncio.timeout(self.timeout_s):
                async with self._sessionmaker() as session:
                    new = value(await app_state.get(session, key)) if callable(value) else value
                    await app_state.put(session, key, new)
                    await session.commit()
        except Exception as e:  # incl. the timeout; only the type: a DB error text may quote stored data
            log.warning("%s not stored: %s", key, type(e).__name__)
            return False
        return True

    def _at(self) -> str:
        return (self._now or clock.utcnow)().isoformat()

    async def started(self) -> bool:
        at = self._at()

        def value(old: Any) -> dict[str, Any]:
            prev = parse_time(_dict(old).get("at"))
            return {"at": at} if prev is None else {"at": at, "prev": prev.isoformat()}

        return await self.put(PROCESS_START_KEY, value)

    async def exited(self, reason: str) -> bool:
        return await self.put(PROCESS_EXIT_KEY, {"at": self._at(), "reason": reason})

    async def keepalive(self, error: str | None) -> bool:
        """After a keep-alive ping: ``error`` None = it answered, else what went wrong."""
        if error is None:
            return await self.put(KEEPALIVE_OK_KEY, {"at": self._at()})
        return await self.put(KEEPALIVE_FAIL_KEY, {"at": self._at(), "error": error[:100]})


@dataclass(frozen=True)
class Health:
    """What ``load`` found (None: not stored)."""

    started_at: datetime | None = None
    prev_started_at: datetime | None = None  # the start of the process before this one
    exit_at: datetime | None = None
    exit_reason: str | None = None
    keepalive_ok_at: datetime | None = None
    keepalive_fail_at: datetime | None = None
    keepalive_error: str | None = None

    @property
    def empty(self) -> bool:
        return self.started_at is None and self.exit_at is None and not self.keepalive_known

    @property
    def keepalive_known(self) -> bool:
        return self.keepalive_ok_at is not None or self.keepalive_fail_at is not None

    @property
    def keepalive_failing(self) -> bool:
        """The last ping failed (no success after the last failure)."""
        fail = self.keepalive_fail_at
        return fail is not None and (self.keepalive_ok_at is None or self.keepalive_ok_at < fail)

    @property
    def exit_stale(self) -> bool:
        """The process before this one stopped without a note (killed): the stored exit, if any, is older than its
        start (it belongs to a process before that)."""
        prev = self.prev_started_at
        return prev is not None and (self.exit_at is None or self.exit_at < prev)


async def load(session: AsyncSession) -> Health:
    """The stored diagnostics (one query); anything malformed counts as not stored."""
    rows = dict((await session.execute(select(AppState.key, AppState.value).where(AppState.key.in_(_KEYS)))).all())
    start, stop = _dict(rows.get(PROCESS_START_KEY)), _dict(rows.get(PROCESS_EXIT_KEY))
    ok, fail = _dict(rows.get(KEEPALIVE_OK_KEY)), _dict(rows.get(KEEPALIVE_FAIL_KEY))
    return Health(
        started_at=parse_time(start.get("at")),
        prev_started_at=parse_time(start.get("prev")),
        exit_at=parse_time(stop.get("at")),
        exit_reason=_text(stop.get("reason")),
        keepalive_ok_at=parse_time(ok.get("at")),
        keepalive_fail_at=parse_time(fail.get("at")),
        keepalive_error=_text(fail.get("error")),
    )


async def last_exit(session: AsyncSession) -> tuple[datetime, str] | None:
    """The stored last exit (time, reason), None when there is none."""
    value = _dict(await app_state.get(session, PROCESS_EXIT_KEY))
    at, reason = parse_time(value.get("at")), _text(value.get("reason"))
    return (at, reason) if at is not None and reason is not None else None


def parse_time(value: Any) -> datetime | None:
    """A stored ISO time as aware UTC; None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
