"""Libby's daily cap counter and message log (SEC-13, SEC-26).

The log keeps the question and the answer text for the retention period and nothing else: no IP, user
agent, name or email, no model input, no output items. For get_my_loans only counts are kept (G-11).
"""
from django.db import connection

from library.models import LibbyMessageLog, LibbyStatus

from . import config

_CONSUME_SQL = (
    "INSERT INTO libby_daily_usage (user_id, day, count) VALUES (%s, %s, 1) "
    "ON CONFLICT (user_id, day) DO UPDATE SET count = libby_daily_usage.count + 1 "
    "WHERE libby_daily_usage.count < %s RETURNING count"
)
_REFUND_SQL = "UPDATE libby_daily_usage SET count = count - 1 WHERE user_id = %s AND day = %s AND count > 0"

_USAGE_FIELDS = ("input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens")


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


def _clean_tool(tool):
    """Reduce a tool record to name/args/refs/ms; get_my_loans keeps counts only."""
    name = str(tool.get("name", ""))[:100]
    if name == "get_my_loans":
        refs = tool.get("refs") if isinstance(tool.get("refs"), dict) else {}
        return {
            "name": name,
            "args": {},
            "refs": {"loans": _count(refs.get("loans")), "fines": _count(refs.get("fines"))},
            "ms": _count(tool.get("ms")),
        }
    return {
        "name": name,
        "args": tool.get("args") if isinstance(tool.get("args"), dict) else {},
        "refs": tool.get("refs") if isinstance(tool.get("refs"), dict) else {},
        "ms": _count(tool.get("ms")),
    }


def write_log(profile, *, question, record, latency_ms):
    """One row for a turn, built from an explicit whitelist of the turn record's fields."""
    cfg = config.get_config()
    usage = getattr(record, "usage", None) or {}
    tools = [_clean_tool(t) for t in (getattr(record, "tools", None) or []) if isinstance(t, dict)]
    return LibbyMessageLog.objects.create(
        user=profile,
        question=question,
        answer=getattr(record, "answer", "") or "",
        tools=tools,
        status=getattr(record, "status", None) or LibbyStatus.ERROR,
        embed_tokens=_count(getattr(record, "embed_tokens", 0)),
        latency_ms=_count(latency_ms),
        model=cfg.chat_model,
        reasoning_effort=cfg.reasoning_effort,
        **{name: _count(usage.get(name)) for name in _USAGE_FIELDS},
    )


def write_rate_limited(profile, *, question):
    """A message turned away by the cap: logged, but with no answer, tools or tokens."""
    return LibbyMessageLog.objects.create(user=profile, question=question, status=LibbyStatus.RATE_LIMITED)
