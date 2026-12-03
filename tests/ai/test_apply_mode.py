"""The bot mode in the extraction (docs/features/german.md §1): the MODE line of the prompt and the kinds of new
items forced after the model answered."""

from __future__ import annotations

from datetime import UTC, datetime

from dumpbot.ai.extract import apply_mode
from dumpbot.ai.prompts import SYSTEM_PROMPT, build_user_text
from dumpbot.ai.schemas import Ask, EditPatch, ExtractedItem, Extraction, QuerySpec, StepSpec, When
from dumpbot.domain.prefs import Prefs

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
WHEN = When(text="завтра в 9", day="+1", time="09:00")


def _ext(*items: ExtractedItem, ask: Ask | None = None) -> Extraction:
    return Extraction(items=list(items), ask=ask)


def test_reminder_mode_turns_other_kinds_into_reminders() -> None:
    ext = _ext(
        ExtractedItem(kind="idea", title="Сделать бота"),
        ExtractedItem(kind="reminder", title="Врач", when=WHEN),
        ExtractedItem(kind="note", title="Молоко"),
    )
    out = apply_mode(ext, "reminder")
    assert [i.kind for i in out.items] == ["reminder", "reminder", "reminder"]
    assert out.items[1].when == WHEN


def test_legacy_kinds_from_the_model_are_reminders() -> None:
    # "task" / "event" / "purchase" (before migration 0009) still validate and become one kind
    for legacy in ("task", "event", "purchase"):
        assert ExtractedItem.model_validate({"kind": legacy, "title": "x"}).kind == "reminder"
    edit = EditPatch.model_validate({"target": "встреча", "kind": "event"})
    assert edit.kind == "reminder"
    query = QuerySpec.model_validate({"kinds": ["task", "event", "purchase", "idea"]})
    assert query.kinds == ["reminder", "idea"]


def test_dump_mode_keeps_no_time_and_turns_actions_into_notes() -> None:
    ask = Ask(item=0, q="Утром или вечером?", options=["09:00", "21:00"])
    ext = _ext(
        ExtractedItem(
            kind="reminder",
            title="Позвонить",
            when=WHEN,
            rrule="FREQ=DAILY",
            lead=[30],
            steps=[StepSpec(title="Найти номер", when=WHEN)],
        ),
        ExtractedItem(kind="link", title="Статья"),
        ask=ask,
    )
    out = apply_mode(ext, "dump")
    first, second = out.items
    assert (first.kind, first.when, first.rrule, first.lead) == ("note", None, None, None)
    assert first.steps[0].when is None
    assert second.kind == "link"
    assert out.ask is None


def test_questions_edits_and_no_mode_are_untouched() -> None:
    query = Extraction(intent="query")
    edit = Extraction(intent="edit", edit=EditPatch(target="встреча", kind="idea"))
    plain = _ext(ExtractedItem(kind="idea", title="Мысль"))
    assert apply_mode(query, "dump") is query
    assert apply_mode(edit, "reminder") is edit
    assert apply_mode(plain, None) is plain


def test_user_text_carries_the_mode_line() -> None:
    prefs = Prefs(tz="Europe/Warsaw")
    text = build_user_text(text="мысль", source="text", now=NOW, prefs=prefs, mode="dump")
    assert "\nMODE dump\n" in text
    assert "MODE" not in build_user_text(text="мысль", source="text", now=NOW, prefs=prefs)
    query = build_user_text(text="что завтра", source="text", now=NOW, prefs=prefs, force_query=True, mode="reminder")
    assert "MODE query" in query and "MODE reminder" not in query


def test_system_prompt_explains_the_modes() -> None:
    assert "MODE reminder / MODE dump" in SYSTEM_PROMPT
