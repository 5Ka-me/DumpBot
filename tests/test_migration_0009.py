"""Migration 0009 (docs/features/german.md §1: one "reminder" kind for tasks, events and purchases) on a scratch
database.

Runs ``alembic upgrade`` for real against a database of its own (``<test db>_mig0009``, created and dropped here) on
the test Postgres of ``TEST_DATABASE_URL``; skipped without it.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def scratch_url() -> Iterator[str]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    parsed = make_url(url)
    if parsed.host == "localhost":
        parsed = parsed.set(host="127.0.0.1")
    name = f"{parsed.database}_mig0009"
    admin = parsed.render_as_string(hide_password=False)
    asyncio.run(_admin(admin, f'DROP DATABASE IF EXISTS "{name}"', f'CREATE DATABASE "{name}"'))
    try:
        yield parsed.set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_admin(admin, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


async def _admin(url: str, *statements: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            for statement in statements:
                await conn.execute(text(statement))
    finally:
        await engine.dispose()


def _alembic(url: str) -> Config:
    """No alembic.ini: its logging setup would reconfigure the test run's loggers."""
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


async def _run(url: str, *statements: str) -> list[Any]:
    """Run the statements in one transaction; the rows of the last one."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            rows: list[Any] = []
            for statement in statements:
                result = await conn.execute(text(statement))
                rows = list(result.all()) if result.returns_rows else []
            return rows
    finally:
        await engine.dispose()


def _kinds(url: str) -> list[tuple[int, str, str]]:
    return asyncio.run(_run(url, "SELECT id, kind, title FROM items ORDER BY id"))


def test_upgrade_makes_tasks_events_and_purchases_reminders_and_downgrades_to_tasks(scratch_url: str) -> None:
    cfg = _alembic(scratch_url)
    command.upgrade(cfg, "0008")
    asyncio.run(
        _run(
            scratch_url,
            "INSERT INTO items (id, kind, title) VALUES "
            "(1, 'task', 'Позвонить маме'), (2, 'event', 'Врач'), (3, 'purchase', 'Купить молоко'), "
            "(4, 'idea', 'Бот для немецкого')",
        )
    )

    command.upgrade(cfg, "0009")
    assert _kinds(scratch_url) == [
        (1, "reminder", "Позвонить маме"),
        (2, "reminder", "Врач"),
        (3, "reminder", "Купить молоко"),
        (4, "idea", "Бот для немецкого"),  # the dump is untouched
    ]
    command.upgrade(cfg, "head")
    command.check(cfg)  # the schema is the models'

    command.downgrade(cfg, "0008")
    assert _kinds(scratch_url) == [  # what each one was is lost: every reminder becomes a task
        (1, "task", "Позвонить маме"),
        (2, "task", "Врач"),
        (3, "task", "Купить молоко"),
        (4, "idea", "Бот для немецкого"),
    ]
    command.upgrade(cfg, "head")
    assert [kind for _, kind, _ in _kinds(scratch_url)] == ["reminder", "reminder", "reminder", "idea"]
