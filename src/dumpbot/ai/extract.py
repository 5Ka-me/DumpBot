"""Message -> ``Extraction`` (structured output) and short answers to questions about saved data.

Fallback ladder of ``extract`` (architecture §4.7):
primary model -> on invalid output one retry with the validation error -> fallback model (one attempt).
Output cut at ``max_tokens`` (``finish_reason == "length"``) is first asked again once with ``LONG_MAX_TOKENS``.
``AIUnavailable`` or ``AIModelNotFound`` (404) from the primary skips straight to the fallback; if that is unavailable
too -> ``AIUnavailable``. A 404 from the fallback never turns a paid primary answer into a config error: the primary's
``AIUnavailable`` is raised if there was one, ``AIModelNotFound`` only when both models are missing, else
``AIBadResponse``. Images route to vision-capable models (``llm_model`` / ``vision_fallback_model``).

The fallback model is the one of the moment (``ChutesClient.fallback``, after ``refresh_models``): the configured
model while chutes has it, else a usable stand-in, else none (the primary alone). A model known to answer 404 is not
asked as the fallback until a fresh model list offers it again. When the fallback answers 404 in the middle of a
message and the primary has nothing usable either, the new stand-in (if any) is asked once in its place (``_settle``);
``ExtractOutput.missing_fallback`` / ``fallback_stand_in`` let the processor tell the owner once the fallback is gone
for sure (``Fallback.certain``).

Fast switch to the fallback (docs/features/iteration-3.md §1), for ``extract``, ``split_steps`` and ``answer_query``:
- a primary model on pause (``ChutesClient.cooldown_left``: a 408 / 429 / 5xx / timeout, or ``LOST_HEDGES_TO_PAUSE``
  parallel races in a row lost without an answer, within ``llm_cooldown_s``) is skipped while the fallback is neither
  paused nor missing (404): the fallback stands in for it alone, with the primary's repair retry (nothing usable ->
  ``AIUnavailable`` with ``retry_after`` = the rest of the pause). A 404 from the fallback there sends the message to
  the paused primary at once (and to the fallback's stand-in after it, if the primary fails too);
- no valid result from the primary within ``llm_hedge_after_s`` -> the fallback is asked in parallel (its own pause
  does not stop that, only a ``Retry-After`` it sent: ``ChutesClient.retry_after_left``); the first valid result
  wins, the other call is cancelled (``HEDGE_LOST``, recorded in ``ai_usage``; a primary that lost counts towards
  its pause: ``ChutesClient.note_lost_hedge``). Without a valid result from either, the errors resolve exactly as in
  the sequential ladder.

``split_steps`` (docs/features/iteration-2.md §C2) breaks one task into checklist steps by the same ladder.

After validation the code drops an AM/PM question about a time the message already pins ("в 17" is never 05:00,
"утром … часов в 8" is 08:00, a bare "в 4" is 16:00 as the prompt reads it): ``_drop_pointless_ask``.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import logging
import re
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any, NoReturn

from pydantic import BaseModel, ValidationError

from dumpbot.ai import prompts
from dumpbot.ai.client import (
    HEDGE_LOST,
    AIBadResponse,
    AIConfigError,
    AIError,
    AIModelNotFound,
    AIUnavailable,
    ChutesClient,
    parse_json_object,
)
from dumpbot.ai.schemas import (
    MAX_STEPS,
    EditPatch,
    ExtractedItem,
    Extraction,
    QuerySpec,
    SplitResult,
    StepSpec,
    When,
    extraction_json_schema,
    split_json_schema,
)
from dumpbot.config import Settings
from dumpbot.domain.kinds import SourceKind
from dumpbot.domain.modes import DUMP_KINDS, REMINDER_KINDS
from dumpbot.domain.prefs import Prefs

__all__ = [
    "PROMPT_VERSION",
    "ExtractInput",
    "ExtractOutput",
    "SplitInput",
    "SplitOutput",
    "answer_query",
    "ask_option_time",
    "extract",
    "is_am_pm_question",
    "split_steps",
]

log = logging.getLogger(__name__)

PROMPT_VERSION = prompts.PROMPT_VERSION
MAX_IMAGES = 4
MAX_ANSWER_ROWS = 50
MAX_ANSWER_TOKENS = 600
# One more try when the JSON was cut at max_tokens (a long OCR text): only generated tokens are billed.
LONG_MAX_TOKENS = 4096
_MD_RE = re.compile(r"\*\*|__|```[a-zA-Z0-9_-]*")


@dataclass
class ExtractInput:
    text: str  # text / caption / transcript (may be empty for a picture)
    source: SourceKind
    now: datetime  # aware; when the message was sent
    prefs: Prefs
    images: list[tuple[bytes, str]] = field(default_factory=list)  # (data, mime)
    forward_from: str | None = None  # "канал «Хабр»"
    link_titles: dict[str, str] = field(default_factory=dict)
    force_query: bool = False  # the message started with "?"
    reply_item: dict | None = None  # snapshot of the item whose card was replied to -> intent=edit
    clarification: str | None = None  # the chosen option of a previous Ask
    # Earlier items with similar words, {id, kind, title, date} (the "RELATED CANDIDATES" line, §C1).
    related: list[dict[str, Any]] = field(default_factory=list)
    # The bot mode (docs/features/german.md §1): "reminder" / "dump" limit the kinds of new items; None = any kind.
    mode: str | None = None


@dataclass
class ExtractOutput:
    extraction: Extraction
    model: str
    prompt_version: str
    missing_model: str | None = None  # the primary model answered 404: ``model`` is the fallback
    # The configured fallback model is gone from chutes for good (``Fallback.certain``: not offered by GET /models, or
    # 404 again after a fresh list still offered it; ``ChutesClient.fallback``) ...
    missing_fallback: str | None = None
    fallback_stand_in: str | None = None  # ... and this model stands in for it (None: nothing can)


@dataclass
class SplitInput:
    task: dict[str, Any]  # the item as the prompt sees it (``items.item_snapshot`` without its id)
    now: datetime  # aware; for CAL and the steps' times
    prefs: Prefs
    note: str | None = None  # the owner's words ("разбей на шаги", "на 3 шага, начни с документов")


@dataclass
class SplitOutput:
    steps: list[StepSpec]
    model: str
    prompt_version: str
    missing_model: str | None = None


@functools.cache
def _schema() -> dict[str, Any]:
    return extraction_json_schema()


@functools.cache
def _split_schema() -> dict[str, Any]:
    return split_json_schema()


async def extract(client: ChutesClient, settings: Settings, inp: ExtractInput) -> ExtractOutput:
    """Run the fallback ladder and apply the ``force_query`` / ``reply_item`` overrides to the result."""
    vision = bool(inp.images)
    ext, model, missing = await _ladder(
        client,
        settings,
        _messages(inp),
        purpose="vision" if vision else "extract",
        vision=vision,
        out_cls=Extraction,
        schema=_schema(),
        schema_name="extraction",
    )
    out = _output(ext, inp, model, missing_model=missing)
    fallback = client.fallback(vision=vision)
    if fallback.gone is not None and fallback.certain:  # one 404, or no model list yet: maybe back with the next list
        out.missing_fallback, out.fallback_stand_in = fallback.gone, fallback.model
    return out


async def split_steps(client: ChutesClient, settings: Settings, inp: SplitInput) -> SplitOutput:
    """The "split" call (🪄 Разбить на шаги, "разбей на шаги"): the steps of one task, by the same fallback ladder
    as ``extract`` (text models, ``ai_usage.purpose = "split"``). An empty list means "nothing sensible to split"."""
    messages = [
        {"role": "system", "content": prompts.SPLIT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": prompts.build_split_text(task=inp.task, now=inp.now, prefs=inp.prefs, note=inp.note),
        },
    ]
    result, model, missing = await _ladder(
        client,
        settings,
        messages,
        purpose="split",
        vision=False,
        out_cls=SplitResult,
        schema=_split_schema(),
        schema_name="steps",
    )
    steps = [s for s in result.steps if s.title.strip()][:MAX_STEPS]
    log.info("split with %s: %d step(s)", model, len(steps))
    return SplitOutput(steps=steps, model=model, prompt_version=PROMPT_VERSION, missing_model=missing)


async def structured[M: BaseModel](
    client: ChutesClient,
    settings: Settings,
    messages: list[dict],
    *,
    purpose: str,
    out_cls: type[M],
    schema_name: str,
    temperature: float = 0.0,
) -> tuple[M, str]:
    """One structured text call by the same fallback ladder as ``extract`` (the German exercises,
    docs/features/german.md): the validated result and the model that gave it."""
    result, model, _ = await _ladder(
        client,
        settings,
        messages,
        purpose=purpose,
        vision=False,
        out_cls=out_cls,
        schema=out_cls.model_json_schema(),
        schema_name=schema_name,
        temperature=temperature,
    )
    return result, model


async def _ladder[M: BaseModel](
    client: ChutesClient,
    settings: Settings,
    messages: list[dict],
    *,
    purpose: str,
    vision: bool,
    out_cls: type[M],
    schema: dict[str, Any],
    schema_name: str,
    temperature: float = 0.0,
) -> tuple[M, str, str | None]:
    """Primary model (one repair retry) -> fallback model; returns (result, model, missing primary model or None).

    ``AIUnavailable`` or ``AIModelNotFound`` (404) of the primary skips to the fallback. A 404 of the fallback never
    turns a paid primary answer into a config error: the primary's ``AIUnavailable`` is raised if there was one,
    ``AIModelNotFound`` only when both models are missing, else ``AIBadResponse``. A paused primary is skipped, a slow
    one gets the fallback in parallel (``_with_fallback``).

    The repair retry belongs to the model that answers for the message: the primary, or the fallback standing in
    alone for a paused primary (``lead``); the fallback after or beside a primary attempt gets none.
    """

    def run(model: str, lead: bool) -> Coroutine[Any, Any, M | None]:
        return _attempt(
            client,
            settings,
            model,
            messages,
            purpose,
            retries=1 if lead else 0,
            out_cls=out_cls,
            schema=schema,
            schema_name=schema_name,
            temperature=temperature,
        )

    return await _with_fallback(client, settings, run, vision=vision, what=schema_name)


@dataclass
class _Outcome[T]:
    """How one model's attempt ended: a valid result, an ``AIError``, or neither (unusable output, or cancelled)."""

    value: T | None = None
    error: AIError | None = None


async def _outcome[T](attempt: Coroutine[Any, Any, T | None]) -> _Outcome[T]:
    try:
        return _Outcome(value=await attempt)
    except AIError as e:
        return _Outcome(error=e)


async def _with_fallback[T](
    client: ChutesClient,
    settings: Settings,
    run: Callable[[str, bool], Coroutine[Any, Any, T | None]],
    *,
    vision: bool,
    what: str,
) -> tuple[T, str, str | None]:
    """``run(model, lead)`` with ``settings.llm_model``, then with the fallback model of the moment
    (``client.fallback(vision=...)``: never one known missing; none -> the primary alone); returns (result, model,
    missing primary model or None). ``run`` gives a valid result or None (unusable output) and raises ``AIError``;
    ``lead`` is true for the model that answers for the message (it gets the repair retry).

    A paused primary (``client.cooldown_left``) is skipped while the fallback is neither paused nor missing (404):
    the fallback answers alone, and a 404 from it sends the message to the primary after all. Without a result from
    the primary after ``llm_hedge_after_s`` the fallback runs in parallel (not while a ``Retry-After`` of its own
    asks to wait; its pause alone does not stop it: when the primary fails it is asked anyway): the first valid
    result wins and the other call is cancelled (a primary that lost counts towards its pause); errors are resolved
    by ``_settle`` as if the calls had run one after another. A bad key / no balance from the primary before the hedge
    is raised without asking the fallback.
    """
    primary = settings.llm_model
    await client.refresh_models()
    fallback = client.fallback(vision=vision).model
    if fallback is None:
        return _pick(await _outcome(run(primary, True)), None, primary, "", what)
    paused = client.cooldown_left(primary)
    if paused and not client.cooldown_left(fallback):
        log.info("primary model %s is paused for %d s more, asking %s", primary, paused, fallback)
        stand_in = await _outcome(run(fallback, True))
        if not isinstance(stand_in.error, AIModelNotFound):
            skipped: _Outcome[T] = _Outcome(error=AIUnavailable(f"{primary} is paused", retry_after=paused))
            return _pick(skipped, stand_in, primary, fallback, what)
        # Waiting out the pause would hold every message for minutes while the primary may already work again.
        log.error("fallback model %s not found (%s), asking the paused %s", fallback, stand_in.error, primary)
        first = await _outcome(run(primary, True))
        return await _settle(client, run, first, stand_in, primary, fallback, vision=vision, what=what)

    hedge_after = 0.0 if client.retry_after_left(fallback) else settings.llm_hedge_after_s
    first_task = asyncio.create_task(_outcome(run(primary, True)))
    second_task: asyncio.Task[_Outcome[T]] | None = None
    try:
        if hedge_after > 0:
            await asyncio.wait({first_task}, timeout=hedge_after)
        if hedge_after > 0 and not first_task.done():
            log.warning("no valid answer from %s in %g s, asking %s in parallel", primary, hedge_after, fallback)
            second_task = asyncio.create_task(_outcome(run(fallback, False)))
            first, second = await _race(first_task, second_task)
            if first_task.cancelled():  # the fallback won while the primary still had nothing
                client.note_lost_hedge(primary)
        else:
            first = await first_task
            if first.value is not None or _owner_error(first.error):
                return _pick(first, None, primary, fallback, what)
            if isinstance(first.error, AIModelNotFound):
                log.error("primary model %s not found (%s), trying %s", primary, first.error, fallback)
            elif first.error is not None:
                log.warning("primary model %s unavailable (%s), trying %s", primary, first.error, fallback)
            second = await _outcome(run(fallback, False))
    finally:
        await _stop(first_task, second_task)  # only does something when cancelled or on a bug
    return await _settle(client, run, first, second, primary, fallback, vision=vision, what=what)


async def _settle[T](
    client: ChutesClient,
    run: Callable[[str, bool], Coroutine[Any, Any, T | None]],
    first: _Outcome[T],
    second: _Outcome[T],
    primary: str,
    fallback: str,
    *,
    vision: bool,
    what: str,
) -> tuple[T, str, str | None]:
    """``_pick`` of the primary's and the fallback's outcomes. When the fallback answered 404 (chutes dropped it in
    the middle of the message) and the primary has nothing usable either (and no bad key / no balance), the
    fallback's stand-in (``client.fallback``: the 404 has just marked it missing) is asked once in its place."""
    if isinstance(second.error, AIModelNotFound) and first.value is None and not _owner_error(first.error):
        stand_in = client.fallback(vision=vision).model
        if stand_in is not None and stand_in != fallback:
            log.error("fallback model %s not found (%s), trying %s", fallback, second.error, stand_in)
            return _pick(first, await _outcome(run(stand_in, False)), primary, stand_in, what)
    return _pick(first, second, primary, fallback, what)


async def _race[T](
    first: asyncio.Task[_Outcome[T]], second: asyncio.Task[_Outcome[T]]
) -> tuple[_Outcome[T], _Outcome[T]]:
    """The outcomes of both attempts. As soon as one has a valid result the other is cancelled (``HEDGE_LOST``; its
    call is recorded as cancelled before this returns) and counts as unusable."""
    outcomes: dict[asyncio.Task[_Outcome[T]], _Outcome[T]] = {}
    pending = {first, second}
    while pending and not any(o.value is not None for o in outcomes.values()):
        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for task in (first, second):
            if task in done:
                outcomes[task] = task.result()
    if pending:
        await _stop(*pending, reason=HEDGE_LOST)
    return outcomes.get(first, _Outcome()), outcomes.get(second, _Outcome())


async def _stop(*tasks: asyncio.Task[Any] | None, reason: str | None = None) -> None:
    """Cancel the unfinished tasks and wait for all of them: nothing keeps running (or holds an HTTP response) after
    the caller returns, and no exception goes unretrieved."""
    started = [t for t in tasks if t is not None]
    for task in started:
        if not task.done():
            task.cancel(reason)
    await asyncio.gather(*started, return_exceptions=True)


def _owner_error(error: AIError | None) -> bool:
    """A bad key / no balance (401 / 402 / 403): no other model helps, the owner has to act."""
    return isinstance(error, AIConfigError) and not isinstance(error, AIModelNotFound)


def _pick[T](
    first: _Outcome[T], second: _Outcome[T] | None, primary: str, fallback: str, what: str
) -> tuple[T, str, str | None]:
    """(result, model, missing primary or None) of the valid outcome, the primary's first; else raise the error of
    the sequential ladder. ``second`` is None when the fallback was not asked."""
    if first.value is not None:
        return first.value, primary, None
    if second is not None and second.value is not None:
        return second.value, fallback, primary if isinstance(first.error, AIModelNotFound) else None
    _fail(first.error, second, fallback, what)


def _fail(error: AIError | None, second: _Outcome[Any] | None, fallback: str, what: str) -> NoReturn:
    """Neither model gave a valid result: the primary's ``error`` (None = unusable output) and the fallback's outcome
    decide what is raised."""
    if error is not None and (second is None or _owner_error(error)):
        raise error
    if second is None:
        raise AIBadResponse(f"no valid {what} from the primary model")
    if isinstance(second.error, AIModelNotFound):
        log.error("fallback model %s not found (%s)", fallback, second.error)
        if error is not None:
            # unavailable: the primary may come back, let the queue retry; missing: the owner has to fix both IDs
            raise error from second.error
        # The primary answered (and was paid for) with unusable output: a retry would pay for the same again.
        raise AIBadResponse(f"no valid {what} from the primary model, the fallback model is missing") from second.error
    if second.error is not None:
        raise second.error
    if isinstance(error, AIUnavailable):
        raise error  # the primary may come back: let the queue retry
    raise AIBadResponse(f"no valid {what} from the primary and fallback models")


async def _attempt[M: BaseModel](
    client: ChutesClient,
    settings: Settings,
    model: str,
    messages: list[dict],
    purpose: str,
    *,
    retries: int,
    out_cls: type[M],
    schema: dict[str, Any],
    schema_name: str,
    temperature: float = 0.0,
) -> M | None:
    """Call ``model`` and validate; on invalid output retry up to ``retries`` times. None = unusable output.

    Output cut at ``max_tokens`` is not "invalid": the same request is sent once more with ``LONG_MAX_TOKENS``
    (not counted as a retry), since asking to fix the JSON would be cut at the same place.
    """
    current = messages
    max_tokens = settings.llm_max_tokens
    attempt = 0
    while True:
        try:
            res = await client.chat(
                purpose=purpose,
                model=model,
                messages=current,
                json_schema=schema,
                schema_name=schema_name,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except AIBadResponse as e:
            log.warning("model %s gave an unusable response: %s", model, e)
            return None
        try:
            return out_cls.model_validate(parse_json_object(res.content))
        except (ValueError, TypeError) as e:
            # JSONDecodeError and pydantic ValidationError are ValueErrors; pydantic passes through a TypeError of a
            # validator that met a value of an unexpected type: invalid output too, not a failed message.
            if res.finish_reason == "length" and max_tokens < LONG_MAX_TOKENS:
                log.warning(
                    "model %s output was cut at %d tokens, asking again with %d", model, max_tokens, LONG_MAX_TOKENS
                )
                max_tokens = LONG_MAX_TOKENS
                continue
            attempt += 1
            summary = _error_summary(e)
            log.warning("model %s returned an invalid %s (attempt %d): %s", model, schema_name, attempt, summary)
            if attempt > retries:
                return None
            current = [
                *messages,
                {"role": "assistant", "content": res.content[:4000] or "(empty)"},
                {
                    "role": "user",
                    "content": f"Your JSON is invalid: {summary}. Reply with ONE corrected JSON object only.",
                },
            ]


def _error_summary(e: ValueError | TypeError) -> str:
    """Short, value-free description of what failed (no message text ends up in logs)."""
    if isinstance(e, ValidationError):
        parts = [
            f"{'.'.join(str(p) for p in err['loc']) or 'root'}: {err['msg']}"
            for err in e.errors(include_url=False, include_input=False)[:6]
        ]
        return "; ".join(parts)
    return str(e)[:300]


def _messages(inp: ExtractInput) -> list[dict]:
    user_text = prompts.build_user_text(
        text=inp.text,
        source=inp.source,
        now=inp.now,
        prefs=inp.prefs,
        forward_from=inp.forward_from,
        link_titles=inp.link_titles,
        reply_item=inp.reply_item,
        clarification=inp.clarification,
        force_query=inp.force_query,
        related=inp.related,
        mode=inp.mode,
    )
    content: str | list[dict] = user_text
    if inp.images:
        content = [{"type": "text", "text": user_text}, *(_image_part(d, m) for d, m in inp.images[:MAX_IMAGES])]
    return [{"role": "system", "content": prompts.SYSTEM_PROMPT}, {"role": "user", "content": content}]


def _image_part(data: bytes, mime: str) -> dict:
    url = f"data:{mime or 'image/jpeg'};base64,{base64.b64encode(data).decode('ascii')}"
    return {"type": "image_url", "image_url": {"url": url}}


def _output(ext: Extraction, inp: ExtractInput, model: str, *, missing_model: str | None = None) -> ExtractOutput:
    ext = _drop_pointless_ask(apply_mode(_apply_overrides(ext, inp), inp.mode), inp.text)
    log.info("extracted with %s: intent=%s items=%d", model, ext.intent, len(ext.items))
    return ExtractOutput(extraction=ext, model=model, prompt_version=PROMPT_VERSION, missing_model=missing_model)


def apply_mode(ext: Extraction, mode: str | None) -> Extraction:
    """New items of a "reminder" message are reminders; of a "dump" message ideas / notes / links / memes / quotes /
    other, without a time, repetition or lead (a reminder becomes a note). Questions and edits are not touched
    (docs/features/german.md §1)."""
    if mode not in ("reminder", "dump") or ext.intent != "save" or not ext.items:
        return ext
    items = []
    for item in ext.items:
        if mode == "reminder" and item.kind not in REMINDER_KINDS:
            item = item.model_copy(update={"kind": "reminder"})
        elif mode == "dump":
            update: dict[str, Any] = {"when": None, "rrule": None, "lead": None}
            if item.kind not in DUMP_KINDS:
                update["kind"] = "note"
            item = item.model_copy(update=update)
            item = item.model_copy(update={"steps": [s.model_copy(update={"when": None}) for s in item.steps]})
        items.append(item)
    ask = ext.ask if mode == "reminder" else None  # a time question makes no sense without times
    return ext.model_copy(update={"items": items, "ask": ask})


def _apply_overrides(ext: Extraction, inp: ExtractInput) -> Extraction:
    """``force_query`` -> intent query; ``reply_item`` -> intent edit with ``edit.target=None`` (the item is known)."""
    if inp.force_query:
        if ext.intent == "query":
            return ext
        # No QuerySpec from the model: an unfiltered query answered in prose is the safest guess.
        return Extraction(intent="query", query=ext.query or QuerySpec(answer="summary"), image=ext.image)
    if inp.reply_item is not None:
        edit = ext.edit or _edit_from_items(ext)
        return Extraction(intent="edit", edit=edit.model_copy(update={"target": None}), image=ext.image)
    return ext


def _edit_from_items(ext: Extraction) -> EditPatch:
    """The model saved a new item instead of editing: reuse its time / repetition / lead as the change (its steps
    as "split": the item replied to is the one to break down)."""
    if not ext.items:
        return EditPatch()
    item = ext.items[0]
    if item.steps:
        return EditPatch(action="split")
    return EditPatch(when=item.when, rrule=item.rrule, lead=item.lead)


def _drop_pointless_ask(ext: Extraction, message: str = "") -> Extraction:
    """No "morning or evening?" question about a time the owner already pinned: an AM/PM question (every option is a
    clock time, two of them 12 hours apart: "17:00" / "05:00") is dropped when the asked item's time phrase names
    that hour one way only — a 24-hour hour 13..23 or 0 ("в 17", "17:30", "в 00:15", "в семнадцать"), or one with
    утра / вечера / am / pm. A bare hour is read with "утром" / "вечером" / "днём" / "ночью" anywhere in the time
    phrase (or, when the phrase has none and the message has only this one item, in the ``message``, if it names only
    one half of the day: "Утром… часов в 8" is 08:00; with several items an "утром" may be another item's: "Утром
    отвезти детей, в 8 забрать посылку" keeps its question); without one, a bare 1-7 is PM, as the prompt tells the
    model ("в 4" -> 16:00). A bare 8-12 ("в 8", "в 9 или в 21", "до 20 в 8") stays a question. Without a time phrase
    the question stays (``when.time`` is then only the model's guess). An item whose time has the pinned hour keeps
    it ("low" confidence becomes "med": no "проверь время" hint); a time of the other half of the day (or none)
    becomes the pinned hour, confidence as it was."""
    ask = ext.ask
    if ask is None or ask.item >= len(ext.items):
        return ext
    options = [_option_time(o) for o in ask.options]
    times = [o for o in options if o is not None]
    if len(times) != len(options):
        return ext
    asked = _am_pm_hours([h for h, _ in times])
    item = ext.items[ask.item]
    if len(asked) != 1 or item.when is None:
        return ext
    half = _half_of_day(item.when.text) or (_half_of_day(message) if len(ext.items) == 1 else None)
    hour = _pinned_hour(item.when.text, next(iter(asked)), half)
    update = None if hour is None else _pinned_update(item, item.when, hour, times)
    if update is None:
        return ext
    log.info("dropped an AM/PM question about an unambiguous time (item %d)", ask.item)
    items = list(ext.items)
    items[ask.item] = item.model_copy(update=update)
    return ext.model_copy(update={"ask": None, "items": items})


_DAYPART = r"(утра|ночи|дня|вечера|am|pm)"
# An option of the question as a clock time: "17:00", "05:00", "5", "в 8", "8 вечера", "20 ч".
_OPTION_RE = re.compile(rf"(?:в|at)?\s*(\d{{1,2}})(?:[:.]([0-5]\d))?\s*(?:ч|h|час|часа|часов)?\s*{_DAYPART}?", re.I)
_PM_PARTS = frozenset({"дня", "вечера", "pm"})
# The half of the day a bare hour is in, named anywhere in the phrase: "утром … часов в 8", "в 8 вечером".
_HALF_WORDS_RE = re.compile(r"(?<![а-яё])(утром|с\s+утра|вечером|дн[её]м|ночью)(?![а-яё])", re.I)
_HALF_OF_WORD = {"утром": "am", "вечером": "pm", "днем": "pm", "днём": "pm", "ночью": "night"}
_BARE_PM_MAX = 7  # a bare hour 1..7 is PM (the prompt: "Hours 1-7 without утра/ночи/am are PM")
# Hours as written in a time phrase: "17:00", "в 17", "к 21", "17 часов"; not a day of month ("13 октября", "20 окт",
# "к 15-му", "к 20му", "в 17.10") or another unit ("в 15 минутах", "до 3 дней"; "в 3 дня" is 15:00).
_CLOCK_RE = re.compile(r"(?<![\d:.])(\d{1,2}):[0-5]\d(?!\d)")
_AT_HOUR_RE = re.compile(
    r"\b(?:в|к|до|после|с|около|at|by|around)\s+(\d{1,2})(?!\d|[:.,]\d|\s*[-–])"
    r"(?!\s*(?:(?:го|е|й|ое|ого|м|му|ом)\b|числ|янв|фев|мар|апр|ма[йяе]|июн|июл|авг|сен|окт|ноя|дек|мин|сек"
    r"|дн(?!я\b)|день|недел|месяц|год|лет|раз|%))",
    re.I,
)
_HOURS_RE = re.compile(r"(?<![\d:.])(\d{1,2})\s*(?:ч\b|час\w*)", re.I)
# Spoken hours (a voice transcript) in hour position, after a preposition: "в семнадцать", "к двадцати двум",
# "в восемь". Not minutes ("в восемь двадцать": 8:20) or a date ("двадцать пятого", "к двадцать первому").
_WORD_HOUR_RE = re.compile(r"\b(?:в|во|к|до|после|около|с|со)\s+([а-яё]+)(?=(?:\s+([а-яё]+))?)", re.I)
_WORD_HOURS = {
    word: hour
    for hour, words in enumerate(
        (
            "",
            "час часу",
            "два двух двум",
            "три трех трем",
            "четыре четырех четырем",
            "пять пяти",
            "шесть шести",
            "семь семи",
            "восемь восьми",
            "девять девяти",
            "десять десяти",
            "одиннадцать одиннадцати",
            "двенадцать двенадцати",
            "тринадцать тринадцати",
            "четырнадцать четырнадцати",
            "пятнадцать пятнадцати",
            "шестнадцать шестнадцати",
            "семнадцать семнадцати",
            "восемнадцать восемнадцати",
            "девятнадцать девятнадцати",
            "двадцать двадцати",
        )
    )
    for word in words.split()
}
_WORD_UNITS = {
    word: n
    for n, words in enumerate(("", "один одна одному", "два две двух двум", "три трех трем"))
    for word in words.split()
}
_ORDINAL_END_RE = re.compile(r"(?:ого|его|ому|ему)$")
_DAYPART_AFTER_RE = re.compile(rf"\s*(?:ч\b|час\w*)?\s*{_DAYPART}\b", re.I)
_HHMM_RE = re.compile(r"(\d{2}):(\d{2})")
_AT_TIME_RE = re.compile(r"T(\d{2}):\d{2}$")


def _option_time(option: str) -> tuple[int, int | None] | None:
    """(hour 0..23, minute or None) of an option that is only a clock time, else None ("Другое", "в пятницу")."""
    text = " ".join(re.sub(r"[()]", " ", option).split()).strip(" .?!").lower()
    m = _OPTION_RE.fullmatch(text)
    if m is None or int(m.group(1)) > 23:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) else None
    return (hour + 12 if m.group(3) in _PM_PARTS and hour < 12 else hour), minute


def _am_pm_hours(hours: list[int]) -> set[int]:
    """Hours on the 12-hour dial (0..11) offered both ways: {5} for 17:00 / 05:00; empty when no two options are
    12 hours apart (17:00 / 18:00 is another question)."""
    return {h % 12 for h in hours for other in hours if other != h and other % 12 == h % 12}


def _pinned_hour(text: str, position: int, half: str | None = None) -> int | None:
    """The one hour (0..23) the time phrase pins on this dial position (0..11), else None: no hour there, a bare one
    that stays ambiguous ("в 8" with no ``half`` of the day: ``_bare_hour``), or two different ones."""
    written = [(h, pinned) for h, pinned in _written_hours(text) if h % 12 == position]
    if not written:
        return None
    hours: set[int] = set()
    for h, pinned in written:
        hour = h if pinned else _bare_hour(h, half)
        if hour is None:
            return None
        hours.add(hour)
    return hours.pop() if len(hours) == 1 else None


def _half_of_day(text: str) -> str | None:
    """ "am" / "pm" / "night" when the text names one half of the day only ("утром", "вечером", "днём", "ночью")."""
    halves = {_HALF_OF_WORD.get(" ".join(m.lower().split()), "am") for m in _HALF_WORDS_RE.findall(text or "")}
    return halves.pop() if len(halves) == 1 else None


def _bare_hour(hour: int, half: str | None) -> int | None:
    """The hour 0..23 a bare hour 1..12 means with the half of the day around it; without one, 1..7 are PM (the
    prompt's rule) and 8..12 stay ambiguous (None)."""
    if half == "am":
        return hour % 12
    if half == "pm":
        return hour % 12 + 12
    if half == "night":
        return hour % 12 + 12 if hour >= 9 else hour % 12 if hour <= 5 or hour == 12 else None
    return hour + 12 if 1 <= hour <= _BARE_PM_MAX else None


def is_am_pm_question(options: list[Any]) -> bool:
    """The options of a question are an AM/PM choice: every one a clock time, two of them 12 hours apart ("08:00" /
    "20:00"); not "1 час" / "30 минут" of a lead question, nor "17:00" / "18:00"."""
    times = [_option_time(o) if isinstance(o, str) else None for o in options]
    if not times or any(t is None for t in times):
        return False
    return bool(_am_pm_hours([t[0] for t in times if t is not None]))


def ask_option_time(option: str) -> time | None:
    """The clock time an answer option of a question is ("08:00", "8 вечера"), else None ("Другое", "в пятницу")."""
    parsed = _option_time(option)
    return time(parsed[0], parsed[1] or 0) if parsed is not None else None


def _pinned_update(
    item: ExtractedItem, when: When, hour: int, options: list[tuple[int, int | None]]
) -> dict[str, Any] | None:
    """The item's change when the question about ``hour`` is dropped: none but "low" -> "med" when its time has that
    hour; the pinned hour (minutes of that option, else of its time) when its time is the other half of the day or
    missing; None (keep the question) when it is another hour or the time is not a plain day / time."""
    m = _HHMM_RE.fullmatch(when.time or "") or _AT_TIME_RE.search(when.at or "")
    current = int(m.group(1)) if m else None
    if current == hour:
        return {"conf": "med"} if item.conf == "low" else {}
    if (current is not None and current % 12 != hour % 12) or when.at or when.in_min or when.period:
        return None
    minute = next((mm for h, mm in options if h == hour and mm is not None), None)
    if minute is None:
        clock = _HHMM_RE.fullmatch(when.time or "")
        minute = int(clock.group(2)) if clock else 0
    return {"when": when.model_copy(update={"time": f"{hour:02d}:{minute:02d}"})}


def _written_hours(text: str) -> list[tuple[int, bool]]:
    """Hours named in a time phrase, each as (hour 0..23, pinned): pinned when it is 13..23 or 0, or утра / вечера /
    am / pm follows it (then the hour is read with it: "8 вечера" -> 20); a bare "8" is (8, False)."""
    out: list[tuple[int, bool]] = []
    for rx in (_CLOCK_RE, _AT_HOUR_RE, _HOURS_RE):
        for m in rx.finditer(text):
            if int(m.group(1)) <= 23:
                out.append(_with_daypart(int(m.group(1)), text, m.end()))
    for m in _WORD_HOUR_RE.finditer(text):
        word, after = m.group(1).lower().replace("ё", "е"), (m.group(2) or "").lower().replace("ё", "е")
        hour, end = _WORD_HOURS.get(word), m.end()
        if hour is None or _ORDINAL_END_RE.search(after):
            continue
        if hour == 20 and after in _WORD_UNITS:
            hour, end = 20 + _WORD_UNITS[after], m.end(2)
        out.append(_with_daypart(hour, text, end))
    return out


def _with_daypart(hour: int, text: str, end: int) -> tuple[int, bool]:
    """(hour, pinned) of an hour written up to ``end`` of ``text``, read with the day part that follows it."""
    m = _DAYPART_AFTER_RE.match(text, end)
    if m is None:
        return hour, hour == 0 or hour >= 13
    part = m.group(1).lower()
    if part in _PM_PARTS and hour < 12:
        hour += 12
    elif part == "ночи" and 9 <= hour <= 11:
        hour += 12
    elif part in ("утра", "ночи", "am") and hour == 12:
        hour = 0
    return hour, True


async def answer_query(
    client: ChutesClient, settings: Settings, question: str, rows: list[dict], now: datetime, prefs: Prefs
) -> str:
    """Short Russian plain-text answer (no HTML) based only on ``rows``.

    The primary model, then (unavailable, unusable answer or 404) the fallback; when the fallback is missing too,
    the primary's error is raised. A paused primary is skipped, a slow one gets the fallback in parallel, as in
    ``extract``.
    """
    if not rows:
        return "Ничего не нашёл 🤷"
    messages = [
        {"role": "system", "content": prompts.ANSWER_SYSTEM_PROMPT},
        {"role": "user", "content": prompts.build_answer_text(question, rows[:MAX_ANSWER_ROWS], now, prefs)},
    ]
    max_tokens = min(settings.llm_max_tokens, MAX_ANSWER_TOKENS)

    async def run(model: str, _primary: bool) -> str | None:
        try:
            return await _answer(client, model, messages, max_tokens)
        except AIBadResponse as e:
            log.warning("answer with %s failed: %s", model, e)
            return None

    answer, _, _ = await _with_fallback(client, settings, run, vision=False, what="answer")
    return answer


async def _answer(client: ChutesClient, model: str, messages: list[dict], max_tokens: int) -> str:
    res = await client.chat(purpose="answer", model=model, messages=messages, max_tokens=max_tokens, temperature=0.2)
    text = _MD_RE.sub("", res.content).strip()
    if not text:
        raise AIBadResponse(f"empty answer from {model}")
    return text
