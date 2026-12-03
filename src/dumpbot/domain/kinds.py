"""Item kinds (the fixed user-facing categories) and message source kinds."""

from __future__ import annotations

from typing import Final, Literal, get_args

# A reminder (anything to do, attend or buy — not told apart) or a kind of the dump (docs/features/german.md §1).
Kind = Literal["reminder", "idea", "note", "link", "meme", "quote", "other"]
KINDS: Final[tuple[str, ...]] = get_args(Kind)
REMINDER: Final = "reminder"

KIND_LABELS: Final[dict[str, str]] = {
    "reminder": "Напоминание",
    "idea": "Идея",
    "note": "Заметка",
    "link": "Ссылка",
    "meme": "Мем",
    "quote": "Цитата",
    "other": "Другое",
}

KIND_EMOJI: Final[dict[str, str]] = {
    "reminder": "📌",
    "idea": "💡",
    "note": "📝",
    "link": "🔗",
    "meme": "😂",
    "quote": "💬",
    "other": "📦",
}

# The kinds before migration 0009, now all "reminder": old buttons, an older Mini App, undo data, a model's answer.
LEGACY_KINDS: Final[frozenset[str]] = frozenset({"task", "event", "purchase"})

# Kinds that can be done / not done and get a default reminder when no time is given.
ACTIONABLE: Final[frozenset[str]] = frozenset({REMINDER})


def normalize_kind(kind: str) -> str:
    """A kind of today: "task" / "event" / "purchase" -> "reminder"; others as they are (checked by the caller)."""
    return REMINDER if kind in LEGACY_KINDS else kind


# Where the content of a message came from (affects prompt hints and confirmation logic).
SourceKind = Literal["text", "voice", "photo", "forward", "link", "other"]

# How the due time of an occurrence was obtained (decides lead times and quiet hours, see domain.timeresolve):
# period = a fuzzy week/month/season ("на этой неделе"), soon = "на днях", someday = no date at all ("когда-нибудь").
Precision = Literal["exact", "slot", "date", "default", "relative", "fallback", "period", "soon", "someday", "none"]

# Fuzzy time spans of an item (``Item.period_kind``, docs/features/iteration-2.md §A).
PeriodKind = Literal["week", "month", "season", "soon", "someday"]
# Calendar spans: shown in the period section of the morning digest while they contain the day.
CALENDAR_PERIODS: Final[frozenset[str]] = frozenset({"week", "month", "season"})
