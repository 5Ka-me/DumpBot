"""german: the vocabulary, exercises and answers of the German exercises

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-03 12:00:00+00:00

docs/features/german.md §2.1. Written by hand, checked with ``alembic check`` against the models. Only CREATE TABLE /
CREATE INDEX (Supabase-safe, nothing existing changes):
- de_words (the vocabulary with the owner's Leitner progress; unique (de, pos)), ix_de_words_box_due;
- de_exercises (exercises sent: status pending / queued / done, retry_at), ix_de_exercises_status_retry,
  ix_de_exercises_message, ix_de_exercises_answered;
- de_answers (every answer: level, result), ix_de_answers_created.
The built-in vocabulary is seeded by the bot on the first /de, not here.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "de_words",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("de", sa.Text(), nullable=False),
        sa.Column("article", sa.String(length=3), nullable=True),
        sa.Column("plural", sa.Text(), nullable=True),
        sa.Column("ru", sa.Text(), nullable=False),
        sa.Column("pos", sa.String(length=8), nullable=False),
        sa.Column("level", sa.Integer(), server_default="1", nullable=False),
        sa.Column("forms", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source", sa.String(length=8), server_default="bank", nullable=False),
        sa.Column("box", sa.Integer(), server_default="0", nullable=False),
        sa.Column("due_at", TZ, nullable=True),
        sa.Column("right_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("wrong_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_at", TZ, nullable=True),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_de_words")),
        sa.UniqueConstraint("de", "pos", name="uq_de_words_de_pos"),
    )
    op.create_index("ix_de_words_box_due", "de_words", ["box", "due_at"], unique=False)
    op.create_table(
        "de_exercises",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("word_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "data", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("status", sa.String(length=8), server_default="pending", nullable=False),
        sa.Column("origin", sa.String(length=8), server_default="demand", nullable=False),
        sa.Column("result", sa.String(length=8), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("sent_at", TZ, nullable=True),
        sa.Column("answered_at", TZ, nullable=True),
        sa.Column("retry_at", TZ, nullable=True),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["word_id"], ["de_words.id"], name=op.f("fk_de_exercises_word_id_de_words"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_de_exercises")),
    )
    op.create_index("ix_de_exercises_status_retry", "de_exercises", ["status", "retry_at"], unique=False)
    op.create_index("ix_de_exercises_message", "de_exercises", ["message_id"], unique=False)
    op.create_index("ix_de_exercises_answered", "de_exercises", ["answered_at"], unique=False)
    op.create_table(
        "de_answers",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("exercise_id", sa.BigInteger(), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("result", sa.String(length=8), nullable=False),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["exercise_id"],
            ["de_exercises.id"],
            name=op.f("fk_de_answers_exercise_id_de_exercises"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_de_answers")),
    )
    op.create_index("ix_de_answers_created", "de_answers", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_de_answers_created", table_name="de_answers")
    op.drop_table("de_answers")
    op.drop_index("ix_de_exercises_answered", table_name="de_exercises")
    op.drop_index("ix_de_exercises_message", table_name="de_exercises")
    op.drop_index("ix_de_exercises_status_retry", table_name="de_exercises")
    op.drop_table("de_exercises")
    op.drop_index("ix_de_words_box_due", table_name="de_words")
    op.drop_table("de_words")
