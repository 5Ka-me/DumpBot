"""Bot modes (docs/features/german.md §1): what a plain message of the owner is.

- ``reminder`` (the default): new items are tasks / events / purchases only;
- ``dump``: new items are ideas / notes / links / memes / quotes / other, without a time or reminders;
- ``de``: an answer to a German exercise or free practice; never saved as an item.

A mode hashtag anywhere in a message (whole word, any case) switches the mode; it is cut from the text before the AI
sees it. The mode stays while the owner keeps writing with gaps shorter than ``MODE_TTL``, then it is ``reminder``
again. Pure: no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Final, Literal, get_args

Mode = Literal["reminder", "dump", "de"]
MODES: Final[tuple[str, ...]] = get_args(Mode)
DEFAULT_MODE: Final[Mode] = "reminder"
MODE_TTL: Final = timedelta(minutes=5)

# Hashtag (lower case, without "#") -> mode.
MODE_TAGS: Final[dict[str, Mode]] = {
    "напоминание": "reminder",
    "напоминания": "reminder",
    "напомни": "reminder",
    "нап": "reminder",
    "свалка": "dump",
    "св": "dump",
    "de": "de",
    "нем": "de",
    "немецкий": "de",
    "deutsch": "de",
}

MODE_LABELS: Final[dict[str, str]] = {
    "reminder": "🔔 напоминания",
    "dump": "🗄 свалка",
    "de": "🇩🇪 немецкий",
}

# Item kinds each saving mode allows (``de`` saves nothing).
REMINDER_KINDS: Final[frozenset[str]] = frozenset({"reminder"})
DUMP_KINDS: Final[frozenset[str]] = frozenset({"idea", "note", "link", "meme", "quote", "other"})

# "#тег" as a whole word: at the start or after a space / an opening bracket or quote — not inside a word or an
# address ("a#b", a link's fragment "…/page#de"), not part of a longer tag.
_TAG_RE: Final = re.compile(r"(?<![^\s(\[{«\"'„“])#([\w]+)(?![\w#])", re.UNICODE)


@dataclass(frozen=True)
class Tagged:
    """A message text with its mode hashtags taken out."""

    mode: Mode | None  # the first mode hashtag, None without one
    text: str  # the text without mode hashtags (spaces tidied)

    @property
    def only_tag(self) -> bool:
        """The message was nothing but a mode hashtag."""
        return self.mode is not None and not self.text.strip()


def parse(text: str | None) -> Tagged:
    """The first mode hashtag of ``text`` and the text without any mode hashtag. Other hashtags stay."""
    if not text:
        return Tagged(None, text or "")
    found: Mode | None = None

    def cut(m: re.Match[str]) -> str:
        nonlocal found
        mode = MODE_TAGS.get(m.group(1).lower())
        if mode is None:
            return m.group(0)
        found = found or mode
        return ""

    stripped = _TAG_RE.sub(cut, text)
    if found is None:
        return Tagged(None, text)
    lines = [" ".join(line.split()) for line in stripped.splitlines()]
    return Tagged(found, "\n".join(lines).strip())


def strip_tags(text: str) -> str:
    """``text`` without mode hashtags (the processor's view of a message)."""
    return parse(text).text


@dataclass(frozen=True)
class ModeState:
    """The chat's mode: ``since`` = when it was switched on, ``at`` = the owner's last activity in it."""

    mode: Mode
    since: datetime
    at: datetime

    def current(self, now: datetime) -> Mode:
        """The mode in effect at ``now``: the default after ``MODE_TTL`` of silence."""
        if self.mode == DEFAULT_MODE or now - self.at > MODE_TTL:
            return DEFAULT_MODE
        return self.mode

    def active(self, now: datetime) -> bool:
        return self.current(now) != DEFAULT_MODE

    def touched(self, now: datetime) -> ModeState:
        return replace(self, at=max(self.at, now))

    def to_json(self) -> dict[str, Any]:
        return {"mode": self.mode, "since": self.since.isoformat(), "at": self.at.isoformat()}

    @classmethod
    def from_json(cls, value: Any) -> ModeState | None:
        if not isinstance(value, dict) or value.get("mode") not in MODES:
            return None
        try:
            since = datetime.fromisoformat(str(value["since"]))
            at = datetime.fromisoformat(str(value["at"]))
        except (KeyError, ValueError):
            return None
        if since.tzinfo is None or at.tzinfo is None:
            return None
        return cls(value["mode"], since, at)


def switched(mode: Mode, now: datetime) -> ModeState:
    return ModeState(mode, now, now)
