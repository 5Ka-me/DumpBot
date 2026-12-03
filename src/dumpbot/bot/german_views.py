"""Messages of the German exercises (docs/features/german.md §2.7): the exercise, the verdict, the /de menu. Pure."""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING, Final

from aiogram.types import InlineKeyboardMarkup

from dumpbot.bot.cbdata import DeCb
from dumpbot.bot.keyboards import button, chunked, markup
from dumpbot.bot.views import clip, esc
from dumpbot.domain.german.check import ALMOST, RIGHT
from dumpbot.domain.german.make import LEVEL_NAMES, MAX_LEVEL

if TYPE_CHECKING:
    from dumpbot.db.models import DeExercise
    from dumpbot.domain.german.check import Verdict
    from dumpbot.domain.prefs import Prefs
    from dumpbot.services.german import QueueCount, Stats

View = tuple[str, InlineKeyboardMarkup | None]

FLAG: Final = "🇩🇪"
STOP_LABEL: Final = "✋ Хватит"
MORE_LABEL: Final = "➡️ Ещё"
LATER_LABEL: Final = "⏭ Позже"
REPLY_HINT: Final = "✍️ Ответь reply на это сообщение"
TYPE_HINT: Final = "✍️ Напиши ответ"
ALREADY_DONE: Final = "Это задание уже решено ✅"
ALREADY_TAKEN: Final = "Ответ уже принят — задание вернётся из очереди."
MAX_ANSWER: Final = 300  # characters of the owner's answer quoted back
MAX_EXPLANATION: Final = 800
NO_AI: Final = "🤖 ИИ сейчас недоступен — проверить ответ не могу. Задание вернётся позже."
NO_AI_FREE: Final = "🤖 ИИ сейчас недоступен — попробуй позже."
BUDGET_OUT: Final = "🤖 Бюджет на ИИ в этом месяце исчерпан — свободная практика и задания уровней 4–5 недоступны."
EMPTY_QUEUE: Final = "📚 Очередь пуста."
QUEUE_WAIT: Final = "📚 В очереди {n}, но их рано повторять — вернутся позже."
TIMES_PROMPT: Final = (
    "🕒 Напиши в ответ на это сообщение время заданий через пробел, например: <code>9:30 13 19</code>. "
    "Пусто или <code>-</code> — без автоматических заданий."
)
STOPPED: Final = "🔔 Вышел из режима немецкого."
VOCAB_STARTED: Final = "🔄 Пополняю словарь…"
NO_WORDS: Final = "😢 Не нашёл слов для задания — нажми «🔄 Обновить словарь» в /de."


def _times(times: list[time]) -> str:
    return ", ".join(t.strftime("%H:%M") for t in sorted(times)) or "нет"


def question_lines(ex: DeExercise) -> list[str]:
    data = ex.data or {}
    origin = " · из очереди" if ex.origin == "queue" else ""
    lines = [f"{FLAG} <b>Задание</b> · уровень {ex.level}{origin}", ""]
    prompt = esc(str(data.get("prompt") or ""))
    show = esc(str(data.get("show") or ""))
    lines.append(f"{prompt}\n<b>{show}</b>" if prompt.endswith("?") else f"{prompt}: <b>{show}</b>")
    if data.get("hint"):
        lines.append(f"<i>{esc(str(data['hint']))}</i>")
    return lines


def exercise_view(ex: DeExercise, *, auto: bool) -> View:
    """The exercise: options as buttons (two per row) or a hint how to answer, and [⏭ Позже]."""
    lines = question_lines(ex)
    options = (ex.data or {}).get("options") or []
    rows = []
    if options:
        rows.extend(chunked((button(str(o), DeCb(a="opt", id=ex.id, v=i)) for i, o in enumerate(options)), 2))
    else:
        lines += ["", REPLY_HINT if auto else TYPE_HINT]
    rows.append([button(LATER_LABEL, DeCb(a="later", id=ex.id))])
    return "\n".join(lines), markup(*rows)


def verdict_text(verdict: Verdict, ex: DeExercise, *, explanation: str | None = None, answer: str | None = None) -> str:
    data = ex.data or {}
    if verdict.result == RIGHT:
        head = "✅ Верно!"
    elif verdict.result == ALMOST:
        head = "✅ Почти верно"
    else:
        head = "❌ Неверно"
    lines = [head]
    if answer is not None and verdict.result != RIGHT:
        lines.append(f"Твой ответ: {esc(clip(answer, MAX_ANSWER))}")
    if verdict.result != RIGHT and verdict.expected:
        lines.append(f"Правильно: <b>{esc(verdict.expected)}</b>")
    if verdict.note:
        lines.append(esc(verdict.note))
    if explanation:
        lines.append(f"💡 {esc(clip(explanation, MAX_EXPLANATION))}")
    elif data.get("explain") and (verdict.result != RIGHT or ex.level <= 3):
        lines.append(f"<i>{esc(str(data['explain']))}</i>")
    if not verdict.ok:
        lines.append("🔁 Задание вернётся из очереди через 4 ч.")
    return "\n".join(lines)


def answered_view(ex: DeExercise, verdict: Verdict, queue: QueueCount) -> View:
    """A button exercise after the press: the question, the verdict and what next."""
    text = "\n".join([*question_lines(ex), "", verdict_text(verdict, ex)])
    return text, next_markup(ex.id, queue)


def next_markup(exercise_id: int, queue: QueueCount) -> InlineKeyboardMarkup:
    row = [button(MORE_LABEL, DeCb(a="more", id=exercise_id))]
    if queue.ready:
        row.append(button(f"📚 Очередь ({queue.ready})", DeCb(a="q")))
    return markup(row, [button(STOP_LABEL, DeCb(a="stop"))])


def level_up_text(level: int) -> str:
    name = LEVEL_NAMES.get(level, "")
    return f"🎉 <b>Уровень {level}!</b> Теперь: {esc(name)}.\nМожно вернуться на прошлый в /de."


def free_text(lang: str, ok: bool, german: str, russian: str, explanation: str) -> str:
    if lang == "de":
        lines = ["✅ Всё верно!" if ok else "✏️ Поправил:"]
        if not ok and german:
            lines.append(f"<b>{esc(german)}</b>")
        if russian:
            lines.append(f"🇷🇺 {esc(russian)}")
    else:
        lines = [f"{FLAG} <b>{esc(german)}</b>"] if german else ["🤷 Не получилось перевести."]
    if explanation:
        lines.append(f"💡 {esc(explanation)}")
    return "\n".join(lines)


def free_markup() -> InlineKeyboardMarkup:
    return markup([button("▶️ Задание", DeCb(a="go")), button(STOP_LABEL, DeCb(a="stop"))])


def menu_view(prefs: Prefs, stats: Stats) -> View:
    level = prefs.de_level
    auto = f"🔔 {_times(prefs.de_times)}" if prefs.de_enabled and prefs.de_times else "🔕 выключены"
    lines = [
        f"{FLAG} <b>Немецкий</b> · уровень {level} — {esc(LEVEL_NAMES.get(level, ''))}",
        "",
        f"📖 Выучено слов: {stats.learned} из {stats.words} (новых на уровне: {stats.new_left})",
        f"🔥 Серия: {stats.streak} дн. · сегодня ответов: {stats.answered_today}",
    ]
    if stats.week_total:
        share = round(100 * stats.week_right / stats.week_total)
        lines.append(f"📊 За неделю: {stats.week_right} из {stats.week_total} верно ({share}%)")
    lines.append(
        f"📚 В очереди: {stats.queue.total}" + (f" (готовы сейчас: {stats.queue.ready})" if stats.queue.total else "")
    )
    lines.append(f"⏰ Автозадания: {auto}")
    lines.append("")
    lines.append("Режим немецкого: <code>#de</code> в сообщении, выйти — <code>#нап</code> или 5 минут тишины.")
    if stats.new_left < 10:
        lines.append("Новых слов почти не осталось — нажми «🔄 Обновить словарь».")
    rows = [
        [button("▶️ Задание", DeCb(a="go")), button(f"📚 Очередь ({stats.queue.ready})", DeCb(a="q"))],
        [
            button("⬇️ Уровень", DeCb(a="down")) if level > 1 else None,
            button("⬆️ Уровень", DeCb(a="up")) if level < MAX_LEVEL else None,
        ],
        [
            button("🔕 Выключить автозадания" if prefs.de_enabled else "🔔 Включить автозадания", DeCb(a="auto")),
            button("🕒 Время", DeCb(a="time")),
        ],
        [button("🔄 Обновить словарь", DeCb(a="vocab"))],
    ]
    return "\n".join(lines), markup(*[[b for b in row if b is not None] for row in rows])


def mode_text(mode: str) -> str:
    texts = {
        "reminder": "🔔 Режим: напоминания (по умолчанию).",
        "dump": "🗄 Режим: свалка — сохраняю без напоминаний. До 5 минут тишины, выйти — <code>#нап</code>.",
        "de": "🇩🇪 Режим: немецкий — до 5 минут тишины, выйти — <code>#нап</code>.",
    }
    return texts.get(mode, "")


def already(done: bool) -> str:
    """An answer to an exercise answered before: right (done) or wrong (it waits in the queue)."""
    return ALREADY_DONE if done else ALREADY_TAKEN


def times_saved(prefs: Prefs) -> str:
    if not prefs.de_times:
        return "🔕 Автоматических заданий не будет (время не задано)."
    if not prefs.de_enabled:
        return f"🕒 Время сохранено: {_times(prefs.de_times)}. Автозадания выключены — включи их в /de."
    return f"⏰ Задания будут приходить в {_times(prefs.de_times)}."


def vocab_added(n: int) -> str:
    if n <= 0:
        return "🤷 Новых слов не добавилось — попробуй ещё раз позже."
    return f"📖 Добавил в словарь новых слов: {n}."
