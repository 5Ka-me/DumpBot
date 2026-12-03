"""reminder kind: tasks, events and purchases become one kind, "reminder"

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04 12:00:00+00:00

docs/features/german.md §1: the bot has three categories — reminders, the dump (idea / note / link / meme / quote /
other) and German; reminders are not told apart. Data only: ``items.kind`` 'task' / 'event' / 'purchase' ->
'reminder' (the column is String(16), no type change). The downgrade cannot know what each one was: every reminder
becomes a task.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE items SET kind = 'reminder' WHERE kind IN ('task', 'event', 'purchase')")


def downgrade() -> None:
    op.execute("UPDATE items SET kind = 'task' WHERE kind = 'reminder'")
