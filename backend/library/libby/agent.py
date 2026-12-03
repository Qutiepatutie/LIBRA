"""The Libby turn: a bounded loop of streamed model rounds and read-only tool calls.

Nothing here logs or stores model input, output items or prompt text; the caller's log writer reads
only the TurnRecord fields. Exactly one terminal event ("done" or "error") ends every turn, and the
record's status is final before that event is yielded.
"""
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from library.user_analytics import library_today

from . import books as book_search
from . import grounding, llm, tools
from .config import get_config
from .llm import LLMError, Usage

logger = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).parent / "prompts" / "system.txt"
MAX_CALLS_PER_ROUND = 6
# A reply that sends the person to a librarian; English, Filipino and Taglish phrasings.
FALLBACK_MARKERS = ("ask a librarian", "ask the librarian", "magtanong sa librarian", "magtanong sa isang librarian",
                    "librarian sa lrc", "librarian sa counter")


@dataclass
class TurnRecord:
    status: str = ""
    answer: str = ""
    tools: list = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    embed_tokens: int = 0
    model_called: bool = False
    error_code: str | None = None


def render_system_prompt(role, today):
    """The system prompt with only the role and today's date filled in."""
    text = PROMPT_PATH.read_text(encoding="utf-8")
    pretty = f"{today:%A}, {today.day} {today:%B %Y} (Asia/Manila)"
    return text.replace("{{ROLE}}", role).replace("{{TODAY}}", pretty)


def render_history(history):
    """History with each assistant item's shown cards appended to its text as <shown_books> reference data.

    Titles and authors are read from the database (visible, non-archived titles only; any other id is
    dropped); the client sends only ids and reasons. The ids themselves are not shown to the model and
    never become show_books candidates: only this turn's tool results do.
    """
    def shown(item):
        if isinstance(item, dict) and item.get("role") == "assistant" and isinstance(item.get("text"), str):
            return item.get("books") or []
        return []

    ids = [book["id"] for item in history for book in shown(item)]
    titles = book_search.shown_titles(ids) if ids else {}
    rendered = []
    for item in history:
        rows, seen = [], set()
        for book in shown(item):
            if book["id"] in titles and book["id"] not in seen:
                seen.add(book["id"])
                rows.append({**titles[book["id"]], "reason": book["reason"]})
        if not rows:
            rendered.append(item)  # build_input drops anything that is not plain role/text
            continue
        block = tools.wrap_rows("shown_books", rows)
        rendered.append({"role": "assistant", "text": f"{item['text']}\n\n{block}" if item["text"] else block})
    return rendered


def build_input(system, history, message):
    """System prompt, history as plain messages (no other keys), then the current message."""
    # Only user/assistant text survives, so history can never carry a system, developer or tool item.
    kept = [h for h in history
            if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("text"), str)]
    return ([{"role": "system", "content": system}]
            + [{"role": h["role"], "content": h["text"]} for h in kept]
            + [{"role": "user", "content": message}])


def run_turn(*, profile, role, message, history, record, today=None, clock=time.monotonic):
    """Yield (event, data) pairs for one chat turn; always ends with one "done" or "error"."""
    try:
        terminal = yield from _turn(profile, role, message, history, record, today, clock)
    except LLMError as exc:
        terminal = ("error", {"code": exc.code})
    except Exception as exc:
        # Type only: the message can echo model-written query text, which must not reach server logs.
        logger.error("libby turn failed (%s)", type(exc).__name__)
        terminal = ("error", {"code": "model_error"})
    if terminal[0] == "error":
        record.error_code = terminal[1]["code"]
        record.status = "refused" if record.error_code == "refused" else "error"
    yield terminal


def _turn(profile, role, message, history, record, today, clock):
    config = get_config()
    today = today or library_today()
    deadline = clock() + config.timeout_seconds
    box = tools.build_tools(profile, role, today, deadline=deadline, clock=clock)
    record.tools = box.state.records
    citations = grounding.CitationFilter(box.state.sections)
    input_items = build_input(render_system_prompt(role, today), render_history(history), message)

    for _ in range(config.max_rounds):
        if clock() >= deadline:
            raise LLMError("timeout")
        stream = llm.stream_round(input_items, box.schemas, deadline=deadline, clock=clock,
                                  on_sent=lambda: setattr(record, "model_called", True))
        try:
            while True:
                try:
                    piece = next(stream)
                except StopIteration as stop:
                    result = stop.value
                    break
                safe = citations.feed(piece)
                if safe:
                    record.answer = citations.text
                    yield "delta", {"text": safe}
                if clock() >= deadline:
                    raise LLMError("timeout")
        finally:
            stream.close()  # also closes the SDK stream when the client disconnects (GeneratorExit)
        record.usage.add(result.usage)
        record.embed_tokens = box.state.embed_tokens

        if result.status == "refused":
            return "error", {"code": "refused"}
        if result.status == "incomplete":
            return "error", {"code": "incomplete"}
        if not result.function_calls:
            return (yield from _finish(box, citations, record))

        input_items.extend(result.output_items)
        for number, function_call in enumerate(result.function_calls):
            if number < MAX_CALLS_PER_ROUND:
                output = box.dispatch(function_call.name, function_call.arguments)
            else:
                output = '{"error": "too_many_calls"}'
            input_items.append({"type": "function_call_output", "call_id": function_call.call_id, "output": output})
        record.embed_tokens = box.state.embed_tokens
    return "error", {"code": "incomplete"}


def _finish(box, citations, record):
    tail = citations.flush()
    if tail:
        record.answer = citations.text
        yield "delta", {"text": tail}
    record.answer = citations.text
    cards = grounding.build_cards(box.state.shown)
    if not citations.text.strip() and not cards:
        return "error", {"code": "incomplete"}  # nothing to show: not a successful answer
    items = grounding.citation_items(citations.cited, box.state.sections)
    text = citations.text.lower()
    fallback = any(marker in text for marker in FALLBACK_MARKERS) and not items
    record.status = "fallback" if fallback else "ok"  # final before any further event is yielded
    if cards:
        yield "books", cards
    if items:
        yield "citations", items
    return "done", {}
