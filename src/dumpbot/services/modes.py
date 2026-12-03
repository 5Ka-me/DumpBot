"""The chat's mode (docs/features/german.md §1), kept in ``app_state`` (``MODE_KEY``) and in the process
(``AppContext.mode_state``): a restart of a free host does not lose it, and the capture router reads it without a
database wait after the first time."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Final

from dumpbot.domain.modes import DEFAULT_MODE, Mode, ModeState, switched
from dumpbot.services import app_state

if TYPE_CHECKING:
    from dumpbot.context import AppContext

log = logging.getLogger(__name__)

MODE_KEY: Final = "chat:mode"


async def load(ctx: AppContext) -> ModeState | None:
    """The stored state (from the process after the first read)."""
    if ctx.mode_loaded:
        return ctx.mode_state
    try:
        async with ctx.autocommit() as session:
            stored = ModeState.from_json(await app_state.get(session, MODE_KEY))
    except Exception as e:
        log.warning("chat mode not read: %s", type(e).__name__)
        return ctx.mode_state
    if not ctx.mode_loaded:  # updates run side by side: a switch made while this read waited wins over it
        ctx.mode_state = stored
        ctx.mode_loaded = True
    return ctx.mode_state


async def current(ctx: AppContext, now: datetime) -> Mode:
    state = await load(ctx)
    return state.current(now) if state is not None else DEFAULT_MODE


async def since(ctx: AppContext, now: datetime) -> datetime | None:
    """When the mode in effect was switched on (None for the default mode)."""
    state = await load(ctx)
    if state is None or not state.active(now):
        return None
    return state.since


async def _store(ctx: AppContext, state: ModeState) -> None:
    ctx.mode_state = state
    ctx.mode_loaded = True
    try:
        async with ctx.autocommit() as session:
            await app_state.put(session, MODE_KEY, state.to_json())
            await session.commit()
    except Exception as e:  # the process copy still works until a restart
        log.warning("chat mode not stored: %s", type(e).__name__)


async def switch(ctx: AppContext, mode: Mode, now: datetime) -> ModeState:
    """Switch to ``mode`` (the same mode still in effect keeps its ``since``)."""
    state = await load(ctx)
    if state is not None and state.current(now) == mode and mode != DEFAULT_MODE:
        new = state.touched(now)
    else:
        new = switched(mode, now)
    await _store(ctx, new)
    return new


async def touch(ctx: AppContext, now: datetime) -> None:
    """The owner did something in the mode in effect: its ``MODE_TTL`` starts again. Nothing for the default mode."""
    state = await load(ctx)
    if state is None or not state.active(now):
        return
    await _store(ctx, state.touched(now))


async def leave(ctx: AppContext, now: datetime) -> None:
    """Back to the default mode."""
    state = await load(ctx)
    if state is None or not state.active(now):
        return
    await _store(ctx, switched(DEFAULT_MODE, now))
