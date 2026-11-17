"""services.health: the process diagnostics in ``app_state`` (last start, last exit and its reason, keep-alive outcomes)
are written best effort — a failing or hanging DB is only logged — and read back in one query."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from dumpbot.services import app_state, health

T = datetime(2026, 11, 16, 20, 0, tzinfo=UTC)


async def test_written_and_read_back(sessionmaker, session) -> None:
    times = iter([T, T + timedelta(minutes=1), T + timedelta(minutes=2), T + timedelta(minutes=3)])
    recorder = health.Recorder(sessionmaker, now=lambda: next(times))
    assert await recorder.started()
    assert await recorder.keepalive(None)
    assert await recorder.keepalive("ClientConnectorError")
    assert await recorder.exited(health.EXIT_SHUTDOWN)

    state = await health.load(session)
    assert state == health.Health(
        started_at=T,
        keepalive_ok_at=T + timedelta(minutes=1),
        keepalive_fail_at=T + timedelta(minutes=2),
        keepalive_error="ClientConnectorError",
        exit_at=T + timedelta(minutes=3),
        exit_reason="shutdown",
    )
    assert state.keepalive_failing and not state.empty
    assert await health.last_exit(session) == (T + timedelta(minutes=3), "shutdown")
    assert await app_state.get(session, health.PROCESS_START_KEY) == {"at": T.isoformat()}


async def test_a_start_keeps_the_start_before_it(sessionmaker, session) -> None:
    """An exit stored before the previous start belongs to an older process: the previous one was killed."""
    times = iter([T, T + timedelta(hours=1), T + timedelta(days=2)])
    recorder = health.Recorder(sessionmaker, now=lambda: next(times))
    assert await recorder.started()
    assert await recorder.exited(health.EXIT_SHUTDOWN)  # graceful: the next start knows why
    assert await recorder.started()
    state = await health.load(session)
    assert (state.started_at, state.prev_started_at) == (T + timedelta(days=2), T)
    assert not state.exit_stale

    times = iter([T + timedelta(days=3)])
    assert await recorder.started()  # the process before died without a note (SIGKILL / OOM)
    state = await health.load(session)
    assert state.prev_started_at == T + timedelta(days=2)
    assert state.exit_at == T + timedelta(hours=1) and state.exit_stale


async def test_nothing_or_garbage_stored(session) -> None:
    assert (await health.load(session)).empty
    assert await health.last_exit(session) is None
    await app_state.put(session, health.PROCESS_EXIT_KEY, {"at": "yesterday", "reason": 5})
    await app_state.put(session, health.KEEPALIVE_OK_KEY, "2026-11-16")
    await session.flush()
    assert (await health.load(session)).empty
    assert await health.last_exit(session) is None


async def test_a_failing_db_is_only_logged(caplog) -> None:
    def broken() -> Any:
        raise ConnectionRefusedError("db down: password=secret")

    recorder = health.Recorder(broken)  # type: ignore[arg-type]
    with caplog.at_level(logging.WARNING, logger="dumpbot.services.health"):
        assert await recorder.exited(health.EXIT_CRASH) is False
    assert "process:last_exit not stored: ConnectionRefusedError" in caplog.text
    assert "secret" not in caplog.text


async def test_a_hanging_db_gives_up_after_the_timeout() -> None:
    class Hanging:
        async def __aenter__(self) -> Any:
            await asyncio.Event().wait()

        async def __aexit__(self, *exc: object) -> None:
            return None

    recorder = health.Recorder(lambda: Hanging(), timeout_s=0.05)  # type: ignore[arg-type,return-value]
    assert await asyncio.wait_for(recorder.started(), timeout=2) is False
