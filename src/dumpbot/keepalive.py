"""Keep-alive self-ping for free hosts that put a service to sleep without inbound traffic (README, "Бесплатный хостинг:
Render + Supabase").

Render's free web service spins down after 15 minutes without inbound HTTP requests. Long polling only makes outbound
requests, so the bot would fall asleep (no answers, no reminders) until someone opens the Mini App. With
``KEEPALIVE_URL`` (e.g. ``https://<service>.onrender.com/healthz``) ``KeepAlive`` GETs that address every
``KEEPALIVE_INTERVAL_S``: the request leaves the container and comes back through the host's edge, which counts as
inbound traffic.

The first ping comes ``FIRST_PING_S`` after the start (the web server is up by then), not after a full interval: a
restarted instance must not sit out the host's idle limit. A failed ping is tried again soon (``RETRY_S``, doubling
up to the interval) rather than a whole interval later, so that one lost request does not let the service fall
asleep (docs/analysis/crash-2026-11.md). The first failure of a streak is logged at WARNING, later ones at most once an
hour (the rest at DEBUG), and the recovery at INFO; always with the exception type or the HTTP status only (never the
URL: its query may hold a secret). ``report`` (``services.health.Recorder.keepalive``) gets every outcome for the
diagnostics in ``app_state``.

Best effort: it is not one of the watched background loops: it neither reports to ``ctx.watchdog`` nor can make it
stop the process. ``bot.app.Lifecycle`` starts it right after the Mini App's web server and stops it at shutdown; it
uses the app's shared aiohttp session.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Final
from urllib.parse import urlsplit

import aiohttp

__all__ = [
    "FIRST_PING_S",
    "REQUEST_TIMEOUT_S",
    "RETRY_S",
    "WARN_EVERY_S",
    "KeepAlive",
    "Report",
    "is_internal_host",
    "url_host",
]

log = logging.getLogger(__name__)

REQUEST_TIMEOUT_S: Final = 30.0  # well below the shortest interval (60 s)
WARN_EVERY_S: Final = 3600.0
FIRST_PING_S: Final = 15.0  # after the start: the web server is up by then
RETRY_S: Final = 45.0  # after a failed ping; doubles with each failure in a row, up to the interval

# Gets each ping's outcome: None = it answered, else the error type / "HTTP 503". Must not raise.
Report = Callable[[str | None], Awaitable[object]]


def url_host(url: str) -> str | None:
    """The host of an ``http(s)://`` URL; None for anything else."""
    with contextlib.suppress(ValueError):
        parts = urlsplit(url.strip())
        if parts.scheme.lower() in ("http", "https") and parts.hostname:
            return parts.hostname
    return None


def is_internal_host(host: str) -> bool:
    """True for a host that a request reaches without passing the hosting's public edge, so the ping would not count
    as inbound traffic: ``localhost`` (and ``*.localhost``), a name without dots (a container or a private-network
    service, e.g. ``bot``) and an IP address that is not global (loopback, private, link-local, ``0.0.0.0``, CGNAT)."""
    name = host.strip().rstrip(".").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return not ipaddress.ip_address(name).is_global
    except ValueError:
        return "." not in name


class KeepAlive:
    """GET ``url`` in a background task (``start`` / ``stop``): ``first_ping_s`` after the start, then every
    ``interval_s`` seconds; after a failure ``retry_s``, doubling with each failure in a row, up to ``interval_s``."""

    def __init__(
        self,
        url: str,
        http: aiohttp.ClientSession,
        *,
        interval_s: float,
        first_ping_s: float = FIRST_PING_S,
        retry_s: float = RETRY_S,
        timeout_s: float = REQUEST_TIMEOUT_S,
        warn_every_s: float = WARN_EVERY_S,
        report: Report | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = url.strip()
        self.host = url_host(self.url) or "?"
        self.interval_s = interval_s
        self.first_ping_s = min(first_ping_s, interval_s)
        self.retry_s = min(retry_s, interval_s)
        self._http = http
        self._timeout = aiohttp.ClientTimeout(total=timeout_s)
        self._warn_every_s = warn_every_s
        self._report = report
        self._now = monotonic
        self._task: asyncio.Task[None] | None = None
        self._last_warning: float | None = None
        self.failures = 0  # failed pings in a row
        self._answered = False

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Start pinging (the first ping after ``first_ping_s``); a second call while running does nothing."""
        if self.running:
            return
        log.info(
            "keep-alive is on: GET %s every %.0f s (first in %.0f s)", self.host, self.interval_s, self.first_ping_s
        )
        self._task = asyncio.create_task(self.run(), name="dumpbot-keepalive")

    async def stop(self) -> None:
        """Cancel the loop and wait for it (a ping in flight is abandoned)."""
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        await asyncio.wait([task])
        if not task.cancelled() and (exc := task.exception()) is not None:
            log.warning("keep-alive ended with %s", type(exc).__name__)

    async def run(self) -> None:
        """Ping until cancelled; a failure never ends the loop, it only brings the next ping closer."""
        await asyncio.sleep(self.first_ping_s)
        while True:
            await self.ping()
            await asyncio.sleep(self.next_delay())

    def next_delay(self) -> float:
        """Seconds to the next ping: the interval, or after ``failures`` failed pings in a row ``retry_s`` doubled
        for each one but the first, up to the interval."""
        if self.failures == 0:
            return self.interval_s
        return min(self.retry_s * 2 ** min(self.failures - 1, 16), self.interval_s)

    async def ping(self) -> bool:
        """One GET; True when the answer is below 400. Errors are logged (rate-limited), never raised."""
        try:
            async with self._http.get(self.url, timeout=self._timeout) as response:
                status = response.status
        except Exception as e:  # network errors and timeouts; cancellation passes through
            error: str | None = type(e).__name__
        else:
            error = f"HTTP {status}" if status >= 400 else None
        if error is None:
            self._succeeded()
        else:
            self._failed(error)
        if self._report is not None:
            try:
                await self._report(error)
            except Exception as e:
                log.debug("keep-alive outcome not reported: %s", type(e).__name__)
        return error is None

    def _failed(self, what: str) -> None:
        self.failures += 1
        now = self._now()
        first = self.failures == 1
        if not first and self._last_warning is not None and now - self._last_warning < self._warn_every_s:
            log.debug("keep-alive ping to %s failed again (%d in a row): %s", self.host, self.failures, what)
            return
        self._last_warning = now
        log.warning(
            "keep-alive ping to %s failed: %s (%d in a row); next try in %.0f s (repeats of this warning at most "
            "once an hour)",
            self.host,
            what,
            self.failures,
            self.next_delay(),
        )

    def _succeeded(self) -> None:
        if self.failures:
            log.info("keep-alive ping to %s works again after %d failed", self.host, self.failures)
        elif not self._answered:
            log.info("keep-alive ping to %s answered", self.host)
        else:
            log.debug("keep-alive ping to %s answered", self.host)
        self.failures = 0
        self._answered = True
