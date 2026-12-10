"""OpenAI adapter: one streamed Responses round, and embeddings. No other module talks to OpenAI.

The API key comes only from config, is passed only as ``api_key=``, and never appears in logs,
exceptions or reprs (SDK exceptions are replaced by generic ones with the cause suppressed).
"""
import logging
import time
from dataclasses import dataclass, field

import httpx
import openai

from .config import get_config

logger = logging.getLogger(__name__)

EMBED_CLIENT_TIMEOUT = 10.0
BACKOFF_SLEEPS = (2, 4, 8)
READ_TIMEOUT_CAP = 15.0


class LLMError(Exception):
    """A failed model call; ``code`` is "timeout" or "model_error". Messages never carry secrets."""

    def __init__(self, code, message=""):
        super().__init__(message or code)
        self.code = code


@dataclass
class Usage:
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0

    def add(self, other):
        self.input_tokens += other.input_tokens
        self.cached_tokens += other.cached_tokens
        self.output_tokens += other.output_tokens
        self.reasoning_tokens += other.reasoning_tokens


@dataclass
class FunctionCall:
    call_id: str
    name: str
    arguments: str


@dataclass
class RoundResult:
    status: str  # completed | incomplete | refused
    output_items: list
    function_calls: list
    text: str
    usage: Usage = field(default_factory=Usage)
    incomplete_reason: str | None = None


@dataclass
class EmbedResult:
    vectors: list
    tokens: int


def _build_client(max_retries, timeout=None):
    key = get_config().openai_api_key
    if not key:
        raise LLMError("model_error", "OPENAI_API_KEY is not set")
    kwargs = {"api_key": key, "max_retries": max_retries}
    if timeout is not None:
        kwargs["timeout"] = timeout
    return openai.OpenAI(**kwargs)


def get_client():
    """Chat client: built per call from config, never at import; the SDK does not retry."""
    return _build_client(max_retries=0)


def get_embed_client():
    """Query-time embedding client: one SDK retry, 10 s default timeout."""
    return _build_client(max_retries=1, timeout=EMBED_CLIENT_TIMEOUT)


def _map_error(exc):
    """LLMError for an SDK or transport error, or None for anything else (callers then re-raise it)."""
    # APITimeoutError is a subclass of APIConnectionError, so timeouts are tested first.
    if isinstance(exc, (openai.APITimeoutError, httpx.TimeoutException)):
        return LLMError("timeout", "model request timed out")
    if isinstance(exc, (openai.OpenAIError, httpx.HTTPError)):
        return LLMError("model_error", f"model request failed ({type(exc).__name__})")
    return None


def _usage_from(response):
    usage = getattr(response, "usage", None)
    if usage is None:
        return Usage()
    cached = getattr(getattr(usage, "input_tokens_details", None), "cached_tokens", 0) or 0
    reasoning = getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", 0) or 0
    return Usage(usage.input_tokens or 0, cached, usage.output_tokens or 0, reasoning)


def stream_round(input_items, tools, *, deadline, clock=time.monotonic, on_sent=None, tool_choice=None):
    """Run one Responses round. Yields text deltas only; returns the RoundResult.

    Use as ``result = yield from llm.stream_round(...)``. ``deadline`` is an absolute ``clock()``
    value, checked before the request and on every SDK event, text or not. ``on_sent`` is called
    just before the request goes out (never when setup or the deadline check fails first), so the
    caller knows whether the daily-cap unit was really spent.
    """
    if clock() >= deadline:
        raise LLMError("timeout", "turn deadline passed")
    config = get_config()
    client = get_client()
    stream = None
    error = None
    try:
        try:
            if on_sent is not None:
                on_sent()
            extra = {} if tool_choice is None else {"tool_choice": tool_choice}  # only the smoke check forces a tool
            stream = client.responses.create(
                **extra,
                model=config.chat_model,
                input=input_items,
                tools=tools,
                reasoning={"effort": config.reasoning_effort},
                max_output_tokens=config.max_output_tokens,
                stream=True,
                store=False,
                include=["reasoning.encrypted_content"],
                # Per-read timeout: capped so a stream that stalls after the last event is cut quickly;
                # the deadline check on every event enforces the total budget.
                timeout=httpx.Timeout(min(READ_TIMEOUT_CAP, max(1.0, deadline - clock())), connect=5.0),
            )
            return (yield from _consume(stream, deadline, clock))
        except LLMError:
            raise
        except Exception as exc:
            error = _map_error(exc)
            if error is None:
                raise
        # Raised outside the except block so no __context__ keeps the SDK error (it holds the key's headers).
        raise error
    finally:
        close = getattr(stream, "close", None)
        if close is not None:
            try:
                close()
            except Exception:  # closing must never mask the real outcome
                logger.debug("closing the model stream failed", exc_info=True)


def _consume(stream, deadline, clock):
    text = []
    output_items = []
    calls = []
    refused = False
    for event in stream:
        if clock() >= deadline:
            raise LLMError("timeout", "turn deadline passed")
        kind = event.type
        if kind == "response.output_text.delta":
            text.append(event.delta)
            yield event.delta
        elif kind == "response.refusal.delta":
            refused = True
        elif kind == "response.output_item.done":
            item = event.item.model_dump(mode="json", exclude_none=True)
            output_items.append(item)
            if item.get("type") == "function_call":
                calls.append(FunctionCall(item["call_id"], item["name"], item.get("arguments", "")))
        elif kind == "response.completed":
            status = "refused" if refused and not calls else "completed"
            return RoundResult(status, output_items, calls, "".join(text), _usage_from(event.response))
        elif kind == "response.incomplete":
            details = getattr(event.response, "incomplete_details", None)
            return RoundResult("incomplete", output_items, calls, "".join(text), _usage_from(event.response),
                               getattr(details, "reason", None))
        elif kind in ("response.failed", "error"):
            raise LLMError("model_error", "model reported a failure")
        # every other event type (argument and reasoning deltas, etc.) is ignored
    raise LLMError("model_error", "model stream ended without a final event")


def _embed_request(client, texts, timeout):
    """One embeddings call. SDK errors propagate unchanged; the caller decides how to map them."""
    response = client.embeddings.create(model=get_config().embed_model, input=texts, timeout=timeout)
    vectors = [list(item.embedding) for item in response.data]
    dim = get_config().embed_dim
    if len(vectors) != len(texts) or any(len(v) != dim for v in vectors):
        raise LLMError("model_error", f"embedding response did not match {len(texts)} x {dim}")
    return EmbedResult(vectors, response.usage.total_tokens)


def embed(texts, *, timeout=10.0):
    """Query-time embeddings."""
    error = None
    try:
        return _embed_request(get_embed_client(), texts, timeout)
    except LLMError:
        raise
    except Exception as exc:
        error = _map_error(exc)
        if error is None:
            raise
    raise error


def embed_with_backoff(texts, *, sleep=time.sleep):
    """Command-time embeddings: one try plus three retries (2/4/8 s) on rate-limit or connection errors.

    Uses the max_retries=0 chat client on purpose: this function owns the retries.
    """
    client = get_client()
    for attempt in range(len(BACKOFF_SLEEPS) + 1):
        error = None
        try:
            return _embed_request(client, texts, 30.0)
        except LLMError:
            raise
        except (openai.RateLimitError, openai.APIConnectionError, httpx.TransportError):
            if attempt < len(BACKOFF_SLEEPS):
                sleep(BACKOFF_SLEEPS[attempt])
                continue
            error = LLMError("model_error", "embedding failed after retries")
        except Exception as exc:
            error = _map_error(exc)
            if error is None:
                raise
        raise error
