"""POST /libbyChat/: the Libby chat endpoint, streamed as server-sent events.

Check order (each rejection happens before the daily counter is touched): 401 (DRF) -> 503 disabled or
misconfigured -> 403 role -> 403 no profile -> 413 -> 400 -> 409 busy -> 429 cap -> model.
Error bodies are fixed codes and never echo input.
"""
import json
import logging
import threading
import time

from django.core.exceptions import SuspiciousOperation
from django.db import connection
from django.http import StreamingHttpResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.models import RoleChoices, UserProfile
from library.user_analytics import library_today

from . import agent, config, grounding
from .text import clean_text
from .logging import refund, try_consume, write_log, write_rate_limited

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 262144
MAX_HISTORY_ITEMS = 50
MAX_HISTORY_TEXT = 2000
LOCK_NAMESPACE = 7301  # high 32 bits of the per-user advisory lock key

_last_logged_misconfig = None

# Concurrent Libby streams per process: each holds a server thread and a DB connection for up to a minute.
_stream_slots = {}
_stream_slots_lock = threading.Lock()


def _slots_for(size):
    """The process-wide semaphore for this size (the size only changes if the env is edited mid-process)."""
    with _stream_slots_lock:
        if size not in _stream_slots:
            _stream_slots[size] = threading.BoundedSemaphore(size)
        return _stream_slots[size]


def _reject(code, status):
    return Response({"code": code}, status=status)


def _log_misconfig_once(ids):
    """Log the misconfiguration (ids only, never values) once per process per distinct set of ids."""
    global _last_logged_misconfig
    key = frozenset(ids)
    if key != _last_logged_misconfig:
        _last_logged_misconfig = key
        logger.error("libby misconfigured: %s", ", ".join(sorted(key)))


def _parse_shown_books(raw):
    """The {id, reason} cards an assistant item says it showed, or None when malformed.

    Only ids and reasons are accepted: titles come from the database (agent.render_history), and history
    ids are never show_books candidates.
    """
    if not isinstance(raw, list) or len(raw) > grounding.MAX_CARDS:
        return None
    books = []
    for book in raw:
        if not isinstance(book, dict) or set(book) != {"id", "reason"} \
                or type(book["id"]) is not int or not isinstance(book["reason"], str):
            return None
        books.append({"id": book["id"], "reason": grounding.clean_reason(book["reason"])})
    return books


def _parse_history(raw, limit):
    """{"role", "text"} items (assistant items may add "books"), or None when the history is malformed."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_HISTORY_ITEMS:
        return None
    items = []
    for item in raw:
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant") \
                or not isinstance(item.get("text"), str):
            return None
        parsed = {"role": item["role"], "text": clean_text(item["text"])[:MAX_HISTORY_TEXT]}
        if "books" in item:
            books = _parse_shown_books(item["books"]) if item["role"] == "assistant" else None
            if books is None:
                return None
            parsed["books"] = books
        items.append(parsed)
    return items[-limit:] if limit > 0 else []


def _lock_key(user_id):
    """One bigint key: fixed namespace in the high 32 bits, the user's pk (masked to 32 bits) in the low 32.

    The two-int form of pg_advisory_lock would overflow for BigAutoField pks of 2**31 or more.
    """
    return (LOCK_NAMESPACE << 32) | (int(user_id) & 0xFFFFFFFF)


def _try_lock(user_id):
    # Session-level advisory lock: needs a session-mode DB connection (direct, or Supavisor session mode
    # on port 5432). Never point DB_PORT at the 6543 transaction pooler, which would leak locks across clients.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [_lock_key(user_id)])
        return cursor.fetchone()[0]


def _unlock(user_id):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_unlock(%s)", [_lock_key(user_id)])


def _frame(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class LibbyStreamingResponse(StreamingHttpResponse):
    """Runs the turn's cleanup on close, so a response closed before its first iteration still logs."""

    def __init__(self, *args, cleanup, **kwargs):
        super().__init__(*args, **kwargs)
        self._cleanup = cleanup

    def close(self):
        self._cleanup()
        super().close()


class _Turn:
    """One accepted message: runs the agent, and cleans up exactly once however the stream ends."""

    def __init__(self, profile, role, message, history, day, slots):
        self.profile, self.role, self.message, self.history, self.day = profile, role, message, history, day
        self.slots = slots
        self.record = agent.TurnRecord()
        self.started = time.monotonic()
        self.turn = None
        self._cleaned = False

    def stream(self):
        try:
            yield ": libby\n\n"
            self.turn = agent.run_turn(profile=self.profile, role=self.role, message=self.message,
                                       history=self.history, record=self.record)
            for event, data in self.turn:
                yield _frame(event, data)
        finally:
            self.cleanup()

    def cleanup(self):
        if self._cleaned:
            return
        self._cleaned = True
        steps = (
            ("close turn", lambda: self.turn.close() if self.turn is not None else None),
            ("refund", self._refund_if_unsent),
            ("write log", self._write_log),
            ("unlock", lambda: _unlock(self.profile.pk)),
            ("release stream slot", self.slots.release),
        )
        for name, step in steps:
            try:
                step()
            except Exception as exc:  # one failing step must not skip the others; type only, never the message
                logger.error("libby cleanup step %r failed (%s)", name, type(exc).__name__)

    def _refund_if_unsent(self):
        if not self.record.model_called:
            refund(self.profile, self.day)

    def _write_log(self):
        if self.record.status == "":
            self.record.status = "error"  # closed before a terminal event: a disconnect
        latency_ms = int((time.monotonic() - self.started) * 1000)
        write_log(self.profile, question=self.message, record=self.record, latency_ms=latency_ms)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def libby_chat(request):
    logger.debug("libby chat request")
    cfg = config.get_config()
    errors = config.config_errors()
    if not cfg.enabled or errors:
        if errors:
            _log_misconfig_once(errors)
        return _reject("libby_disabled", 503)
    if request.user.role not in (RoleChoices.STUDENT, RoleChoices.FACULTY):
        return _reject("forbidden", 403)
    try:
        profile = request.user.profile
    except UserProfile.DoesNotExist:
        return _reject("no_profile", 403)

    raw_length = request.META.get("CONTENT_LENGTH")
    if raw_length not in (None, ""):
        try:
            length = int(raw_length)
            if length < 0:
                raise ValueError
        except ValueError:
            return _reject("bad_request", 400)
        if length > MAX_BODY_BYTES:
            return _reject("too_large", 413)
    try:
        body = request.body
    except SuspiciousOperation:  # Django's own body-size limit
        return _reject("too_large", 413)
    if len(body) > MAX_BODY_BYTES:
        return _reject("too_large", 413)

    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return _reject("bad_request", 400)
    if not isinstance(payload, dict):
        return _reject("bad_request", 400)
    message = payload.get("message")
    if not isinstance(message, str):
        return _reject("bad_request", 400)
    message = clean_text(message).strip().strip("\ufeff").strip()  # JS trim() also removes U+FEFF; Python strip() does not
    if not message:
        return _reject("bad_request", 400)
    if len(message) > cfg.max_input_chars:
        return _reject("message_too_long", 400)
    history = _parse_history(payload.get("history"), cfg.history_turns)
    if history is None:
        return _reject("bad_request", 400)

    if not _try_lock(profile.pk):
        return _reject("busy", 409)
    slots = _slots_for(cfg.max_streams)
    if not slots.acquire(blocking=False):  # every Libby stream slot of this process is in use
        _unlock(profile.pk)
        return _reject("server_busy", 409)
    slot_held = True
    try:
        day = library_today()  # once per request: the same day is used to consume and to refund
        if not try_consume(profile, day, cfg.daily_limit):
            write_rate_limited(profile, question=message, day=day)
            slots.release()
            slot_held = False
            _unlock(profile.pk)
            return _reject("libby_resting", 429)
        turn = _Turn(profile, request.user.role, message, history, day, slots)
        response = LibbyStreamingResponse(turn.stream(), content_type="text/event-stream; charset=utf-8",
                                          cleanup=turn.cleanup)
        response["Cache-Control"] = "no-cache, no-store"
        response["X-Accel-Buffering"] = "no"
        return response
    except BaseException:
        # Anything between taking the lock and handing back the response must free it (the stream's
        # cleanup owns the unlock and the slot only once the response exists).
        if slot_held:
            slots.release()
        _unlock(profile.pk)
        raise
