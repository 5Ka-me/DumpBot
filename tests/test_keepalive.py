"""Keep-alive self-ping (``dumpbot.keepalive``): GETs the URL against a local HTTP server (no outside requests) soon
after the start, then every interval, and sooner after a failure (backing off up to the interval); the first failure
of a streak is logged at WARNING, repeats at most once an hour, with the error type or HTTP status only, never the
URL's query; every outcome goes to ``report``; ``stop`` cancels the loop, even with a ping in flight."""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections.abc import AsyncIterator, Callable

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from dumpbot.keepalive import FIRST_PING_S, RETRY_S, KeepAlive, is_internal_host, url_host

SECRET = "s3cr3t-ping-key"
LOGGER = "dumpbot.keepalive"


class Target:
    """A local server that counts the pings; ``status`` and ``hold`` shape the answers."""

    def __init__(self) -> None:
        self.hits = 0
        self.status = 200
        self.hold = False  # True: answer only after ``release`` (a ping in flight)
        self.release = asyncio.Event()
        self.port = 0

    async def handle(self, request: web.Request) -> web.Response:
        self.hits += 1
        if self.hold:
            await self.release.wait()
        return web.Response(status=self.status, text="ok")

    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/healthz?key={SECRET}"


@pytest.fixture
async def target() -> AsyncIterator[Target]:
    t = Target()
    app = web.Application()
    app.router.add_get("/healthz", t.handle)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    t.port = server.port or 0
    try:
        yield t
    finally:
        t.release.set()
        await server.close()


@pytest.fixture
async def http() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def _until(condition: Callable[[], bool], limit_s: float = 5.0) -> None:
    deadline = time.monotonic() + limit_s
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.01)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING]


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://dump-bot.onrender.com/healthz?key=1", "dump-bot.onrender.com"),
        (" http://127.0.0.1:8080/healthz ", "127.0.0.1"),
        ("dump-bot.onrender.com/healthz", None),
        ("ftp://dump-bot.onrender.com/", None),
        ("https://", None),
        ("http://[::1", None),
        ("", None),
    ],
)
def test_url_host(url: str, host: str | None) -> None:
    assert url_host(url) == host


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "LOCALHOST",
        "localhost.",
        "dump.localhost",
        "127.0.0.1",
        "127.1.2.3",
        "0.0.0.0",
        "::1",
        "::",
        "10.0.0.5",
        "172.17.0.2",
        "192.168.1.20",
        "169.254.1.1",
        "100.101.102.103",  # CGNAT (Tailscale)
        "fd00::1",
        "fe80::1",
        "bot",  # a container or private-network service name
        "dump-bot",
    ],
)
def test_internal_hosts(host: str) -> None:
    """A ping to these never passes the hosting's public edge, so it does not keep a free service awake."""
    assert is_internal_host(host)


@pytest.mark.parametrize("host", ["dump-bot.onrender.com", "DUMP-BOT.onrender.com", "8.8.8.8", "2606:4700::1111"])
def test_public_hosts(host: str) -> None:
    assert not is_internal_host(host)


async def test_a_ping_that_answers(target: Target, http, caplog) -> None:
    keepalive = KeepAlive(target.url(), http, interval_s=600)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        assert await keepalive.ping() is True
        assert await keepalive.ping() is True
    assert target.hits == 2
    infos = [r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelno == logging.INFO]
    assert infos == ["keep-alive ping to 127.0.0.1 answered"]  # once; later answers are DEBUG
    assert SECRET not in caplog.text


async def test_failures_are_warned_at_the_start_of_a_streak_then_once_an_hour(target: Target, http, caplog) -> None:
    clock = Clock()
    keepalive = KeepAlive(target.url(), http, interval_s=270, monotonic=clock)
    target.status = 503
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        assert await keepalive.ping() is False
        clock.now += 45
        assert await keepalive.ping() is False  # within the hour: DEBUG only
        assert len(_warnings(caplog)) == 1
        clock.now += 3600
        assert await keepalive.ping() is False  # an hour after the first warning
        target.status = 200
        assert await keepalive.ping() is True
        assert keepalive.failures == 0
        clock.now += 60
        target.status = 503
        assert await keepalive.ping() is False  # a new streak: warned at once, whatever the hour says

    warnings = _warnings(caplog)
    assert len(warnings) == 3
    assert warnings[0] == (
        "keep-alive ping to 127.0.0.1 failed: HTTP 503 (1 in a row); next try in 45 s "
        "(repeats of this warning at most once an hour)"
    )
    assert warnings[1].startswith("keep-alive ping to 127.0.0.1 failed: HTTP 503 (3 in a row); next try in 180 s")
    assert warnings[2].startswith("keep-alive ping to 127.0.0.1 failed: HTTP 503 (1 in a row)")
    assert "keep-alive ping to 127.0.0.1 works again after 3 failed" in caplog.text
    assert SECRET not in caplog.text and "/healthz" not in caplog.text and str(target.port) not in caplog.text


def test_after_a_failure_the_next_ping_comes_sooner(http) -> None:
    keepalive = KeepAlive("https://dump-bot.onrender.com/healthz", http, interval_s=270)
    delays = []
    for failures in range(6):
        keepalive.failures = failures
        delays.append(keepalive.next_delay())
    assert delays == [270, RETRY_S, 2 * RETRY_S, 4 * RETRY_S, 270, 270]  # back off, never beyond the interval
    assert RETRY_S < 60 and FIRST_PING_S <= 30
    short = KeepAlive("https://dump-bot.onrender.com/healthz", http, interval_s=20)
    assert (short.first_ping_s, short.retry_s) == (FIRST_PING_S, 20)


async def test_every_outcome_is_reported(target: Target, http) -> None:
    outcomes: list[str | None] = []

    async def report(error: str | None) -> None:
        outcomes.append(error)
        if error is not None:
            raise RuntimeError("the DB is down")  # a failing report never breaks the ping

    keepalive = KeepAlive(target.url(), http, interval_s=60, report=report)
    assert await keepalive.ping() is True
    target.status = 503
    assert await keepalive.ping() is False
    assert outcomes == [None, "HTTP 503"]


async def test_network_errors_name_the_exception_type_only(http, caplog) -> None:
    with socket.socket() as probe:  # a port nobody listens on
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    keepalive = KeepAlive(f"http://127.0.0.1:{port}/healthz?key={SECRET}", http, interval_s=60)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert await keepalive.ping() is False
    [warning] = _warnings(caplog)
    assert warning.startswith("keep-alive ping to 127.0.0.1 failed: ClientConnectorError (1 in a row);")
    assert SECRET not in caplog.text and str(port) not in caplog.text


async def test_a_timeout_is_a_failure(target: Target, http, caplog) -> None:
    target.hold = True
    keepalive = KeepAlive(target.url(), http, interval_s=60, timeout_s=0.05)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert await keepalive.ping() is False
    [warning] = _warnings(caplog)
    assert "failed: " in warning and "Timeout" in warning


async def test_the_loop_pings_every_interval_until_stopped(target: Target, http) -> None:
    keepalive = KeepAlive(target.url(), http, interval_s=0.02)
    keepalive.start()
    keepalive.start()  # already running: no second loop
    assert keepalive.running
    await _until(lambda: target.hits >= 3)

    await keepalive.stop()
    assert not keepalive.running
    hits = target.hits
    await asyncio.sleep(0.1)
    assert target.hits == hits
    await keepalive.stop()  # twice is fine


async def test_the_first_ping_comes_soon_after_the_start(target: Target, http, caplog) -> None:
    keepalive = KeepAlive(target.url(), http, interval_s=60)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        keepalive.start()
        await asyncio.sleep(0.1)
        await keepalive.stop()
    assert target.hits == 0  # not at once: the web server may not be up yet
    assert f"keep-alive is on: GET 127.0.0.1 every 60 s (first in {FIRST_PING_S:.0f} s)" in caplog.text
    assert SECRET not in caplog.text

    soon = KeepAlive(target.url(), http, interval_s=60, first_ping_s=0.01)
    soon.start()
    await _until(lambda: target.hits == 1)  # long before the interval
    await asyncio.sleep(0.05)
    await soon.stop()
    assert target.hits == 1


async def test_a_failed_ping_is_retried_soon_and_the_interval_resumes(target: Target, http) -> None:
    target.status = 503
    keepalive = KeepAlive(target.url(), http, interval_s=60, first_ping_s=0.01, retry_s=0.01)
    keepalive.start()
    await _until(lambda: target.hits >= 3)  # 0.01, then 0.02, 0.04 s apart: far sooner than the interval
    target.status = 200
    await _until(lambda: keepalive.failures == 0)
    hits = target.hits
    await asyncio.sleep(0.1)
    await keepalive.stop()
    assert target.hits == hits  # answered: the next ping waits for the whole interval


async def test_stop_abandons_a_ping_in_flight(target: Target, http, caplog) -> None:
    target.hold = True
    keepalive = KeepAlive(target.url(), http, interval_s=0.01)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        keepalive.start()
        await _until(lambda: target.hits == 1)
        await asyncio.wait_for(keepalive.stop(), timeout=2)
    assert not keepalive.running
    assert _warnings(caplog) == []  # cancellation is not a failure
