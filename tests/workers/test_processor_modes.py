"""services.processor.message_mode (docs/features/german.md §1): which mode a stored message is extracted in."""

from __future__ import annotations

from typing import Any

import pytest

from dumpbot.db.models import RawMessage
from dumpbot.services import processor
from dumpbot.services.ingest import MODE_KEY


def _raw(mode: dict[str, Any] | None, *, text: str = "", forward: bool = False) -> RawMessage:
    return RawMessage(
        chat_id=1,
        message_id=1,
        content_type="text",
        text=text,
        raw_json={MODE_KEY: mode} if mode else {},
        forward_origin={"type": "user"} if forward else None,
    )


def _content(text: str, *, forward: bool = False, own_text: str | None = None) -> Any:
    origin = {"type": "user"} if forward else None
    return processor._Content(text=text, source="text", urls=[], forward_origin=origin, own_text=own_text)


@pytest.mark.parametrize(
    ("mode", "text", "forward", "expected"),
    [
        ({"mode": "dump", "explicit": True}, "позвонить завтра", False, "dump"),
        ({"mode": "reminder", "explicit": True}, "https://example.com", False, "reminder"),
        ({"mode": "dump", "explicit": False}, "мысль", False, "dump"),
        ({"mode": "reminder", "explicit": False}, "позвонить маме", False, "reminder"),
        ({"mode": "reminder", "explicit": False}, "https://example.com/a", False, None),
        ({"mode": "reminder", "explicit": False}, "", False, None),  # a picture without a caption
        ({"mode": "reminder", "explicit": False}, "Концерт 12 декабря", True, None),
        (None, "позвонить маме", False, None),  # saved before the modes
        ({"mode": "de", "explicit": True}, "Hund", False, None),
    ],
)
def test_message_mode(mode: dict[str, Any] | None, text: str, forward: bool, expected: str | None) -> None:
    assert processor.message_mode([_raw(mode)], _content(text, forward=forward)) == expected


def test_an_album_takes_the_mode_of_the_part_with_the_hashtag() -> None:
    plain = {"mode": "reminder", "explicit": False}
    tagged = {"mode": "dump", "explicit": True}
    assert processor.message_mode([_raw(plain), _raw(tagged)], _content("чек")) == "dump"


def test_text_read_from_a_picture_is_not_the_owners_words() -> None:
    plain = {"mode": "reminder", "explicit": False}
    content = _content("BIEDRONKA RAZEM 42,50", own_text="")  # a clarification pass: the OCR text in .text
    assert processor.message_mode([_raw(plain)], content) is None


def test_a_forwarded_post_keeps_its_hashtags() -> None:
    assert processor._own_text(_raw(None, text="Новость #de #свалка", forward=True)) == "Новость #de #свалка"
    assert processor._own_text(_raw(None, text="мысль #св")) == "мысль"
