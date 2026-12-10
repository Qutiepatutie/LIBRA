"""Libby's daily cap counter and message log (SEC-13, SEC-26).

The log keeps the question and the answer text for the retention period and nothing else: no IP, user
agent, name or email, no model input, no output items. For get_my_loans only counts are kept (G-11).
"""
import json
import re
from datetime import timedelta

from django.db import connection

from library.models import LibbyMessageLog, LibbyStatus
from library.user_analytics import day_start

from . import config
from .text import clean_text

_CONSUME_SQL = (
    "INSERT INTO libby_daily_usage (user_id, day, count) VALUES (%s, %s, 1) "
    "ON CONFLICT (user_id, day) DO UPDATE SET count = libby_daily_usage.count + 1 "
    "WHERE libby_daily_usage.count < %s RETURNING count"
)
_REFUND_SQL = "UPDATE libby_daily_usage SET count = count - 1 WHERE user_id = %s AND day = %s AND count > 0"

_USAGE_FIELDS = ("input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens")
_STATUSES = set(LibbyStatus.values)

# Bounds on what a tool record can add to a row: model-chosen arguments must not bloat the log.
MAX_STRING = 200
MAX_ITEMS = 30
MAX_JSON_CHARS = 4096  # stored args / refs of one tool call, serialized
_ERROR_CODE = re.compile(r"[a-z_]{1,40}")
_MAX_DEPTH = 3


def try_consume(profile, day, limit):
    """Take one message from the user's daily allowance in a single atomic statement; False once spent."""
    if limit < 1:
        return False
    with connection.cursor() as cursor:
        cursor.execute(_CONSUME_SQL, [profile.pk, day, limit])
        return cursor.fetchone() is not None


def refund(profile, day):
    """Give one message back (only called when the model was never reached)."""
    with connection.cursor() as cursor:
        cursor.execute(_REFUND_SQL, [profile.pk, day])


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _usage_value(usage, name):
    """Token count from an llm.Usage (attributes) or a plain dict."""
    return _count(usage.get(name) if isinstance(usage, dict) else getattr(usage, name, 0))


def _cap(value, depth=0):
    """Shorten strings, lists and dicts recursively so a stored value stays small."""
    if isinstance(value, str):
        return value[:MAX_STRING]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if depth >= _MAX_DEPTH:
        return None
    if isinstance(value, (list, tuple)):
        return [_cap(v, depth + 1) for v in list(value)[:MAX_ITEMS]]
    if isinstance(value, dict):
        return {str(k)[:MAX_STRING]: _cap(v, depth + 1) for k, v in list(value.items())[:MAX_ITEMS]}
    return str(value)[:MAX_STRING]


def _bounded(value):
    """_cap's per-level limits do not bound the total; replace an oversized value with a marker."""
    return value if len(json.dumps(value)) <= MAX_JSON_CHARS else {"truncated": True}


def _clean_tool(tool):
    """Reduce a tool record to name/args/refs/ms; get_my_loans keeps counts only."""
    name = str(tool.get("name", ""))[:100]
    if name == "get_my_loans":
        refs = tool.get("refs") if isinstance(tool.get("refs"), dict) else {}
        counts = {"loans": _count(refs.get("loans")), "fines": _count(refs.get("fines"))}
        error = refs.get("error")
        if isinstance(error, str) and _ERROR_CODE.fullmatch(error):
            counts["error"] = error  # a short code such as invalid_arguments, never free text
        return {"name": name, "args": {}, "refs": counts, "ms": _count(tool.get("ms"))}
    return {
        "name": name,
        "args": _bounded(_cap(tool["args"])) if isinstance(tool.get("args"), dict) else {},
        "refs": _bounded(_cap(tool["refs"])) if isinstance(tool.get("refs"), dict) else {},
        "ms": _count(tool.get("ms")),
    }


def write_log(profile, *, question, record, latency_ms):
    """One row for a turn, built from an explicit whitelist of the turn record's fields."""
    cfg = config.get_config()
    usage = getattr(record, "usage", None)
    status = getattr(record, "status", None)
    tools = [_clean_tool(t) for t in (getattr(record, "tools", None) or []) if isinstance(t, dict)]
    return LibbyMessageLog.objects.create(
        user=profile,
        question=question,
        answer=clean_text(getattr(record, "answer", "") or ""),
        tools=tools,
        status=status if isinstance(status, str) and status in _STATUSES else LibbyStatus.ERROR,
        embed_tokens=_count(getattr(record, "embed_tokens", 0)),
        latency_ms=_count(latency_ms),
        model=cfg.chat_model,
        reasoning_effort=cfg.reasoning_effort,
        **{name: _usage_value(usage, name) for name in _USAGE_FIELDS},
    )


def write_rate_limited(profile, *, question, day=None):
    """A message turned away by the cap: logged, but with no answer, tools or tokens.

    With ``day`` (the Manila day), at most one such row is written per user per day: the cap is open to any
    account, and one row per rejected request would let a single account fill the database.
    """
    if day is not None:
        start, end = day_start(day), day_start(day + timedelta(days=1))
        if LibbyMessageLog.objects.filter(user=profile, status=LibbyStatus.RATE_LIMITED,
                                          created_at__gte=start, created_at__lt=end).exists():
            return None
    return LibbyMessageLog.objects.create(user=profile, question=question, status=LibbyStatus.RATE_LIMITED)
