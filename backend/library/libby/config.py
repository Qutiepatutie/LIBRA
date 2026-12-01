"""Libby configuration, read from the environment on every call, plus system checks (SEC-22)."""
import logging
import math
import os
from dataclasses import dataclass, field

from django.conf import settings
from django.core import checks
from django.core.checks import register

logger = logging.getLogger(__name__)

# Integer settings: field name -> (env var, default).
_INTS = {
    "embed_dim": ("LIBBY_EMBED_DIM", 1536),
    "daily_limit": ("LIBBY_DAILY_LIMIT", 30),
    "max_input_chars": ("LIBBY_MAX_INPUT_CHARS", 500),
    "history_turns": ("LIBBY_HISTORY_TURNS", 10),
    "max_rounds": ("LIBBY_MAX_ROUNDS", 4),
    "log_retention_days": ("LIBBY_LOG_RETENTION_DAYS", 90),
    "max_output_tokens": ("LIBBY_MAX_OUTPUT_TOKENS", 1200),
    "max_streams": ("LIBBY_MAX_STREAMS", 2),
}
_TIMEOUT = ("LIBBY_TIMEOUT_SECONDS", 30.0)
# A turn must end well inside gunicorn's worker timeout (90 s in gunicorn.conf.py).
TIMEOUT_MAX_SECONDS = 60.0
# Upper bounds: a turn must end inside the worker timeout; stream slots stay below any plausible thread count.
MAX_STREAMS_LIMIT = 32
_MAXIMA = {"LIBBY_TIMEOUT_SECONDS": TIMEOUT_MAX_SECONDS, "LIBBY_MAX_STREAMS": MAX_STREAMS_LIMIT}
_NUMERIC_VARS = [name for name, _ in _INTS.values()] + [_TIMEOUT[0]]


@dataclass(frozen=True)
class LibbyConfig:
    enabled: bool
    openai_api_key: str = field(repr=False)
    chat_model: str
    reasoning_effort: str
    embed_model: str
    embed_dim: int
    daily_limit: int
    max_input_chars: int
    history_turns: int
    max_rounds: int
    log_retention_days: int
    max_output_tokens: int
    max_streams: int
    timeout_seconds: float


def _number(name, default, cast, maximum=None):
    """Env number; unset/empty gives the default, invalid, non-positive, non-finite or above `maximum` warns and gives the default."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = cast(raw.strip())
        valid = math.isfinite(value) and value > 0 and (maximum is None or value <= maximum)
    except (TypeError, ValueError):
        valid = False
    if not valid:
        logger.warning("Invalid %s %r; using %s", name, raw, default)
        return default
    return value


def get_config():
    env = os.environ.get
    values = {field_name: _number(name, default, int, maximum=_MAXIMA.get(name)) for field_name, (name, default) in _INTS.items()}
    return LibbyConfig(
        enabled=env("LIBBY_ENABLED", "").strip().lower() in ("true", "1", "yes"),
        openai_api_key=env("OPENAI_API_KEY", "").strip(),
        chat_model=env("LIBBY_CHAT_MODEL", "gpt-6-luna").strip() or "gpt-6-luna",
        reasoning_effort=env("LIBBY_REASONING_EFFORT", "medium").strip() or "medium",
        embed_model=env("LIBBY_EMBED_MODEL", "text-embedding-3-small").strip() or "text-embedding-3-small",
        timeout_seconds=_number(*_TIMEOUT, float, maximum=TIMEOUT_MAX_SECONDS),
        **values,
    )


def _valid(raw, cast, maximum=None):
    try:
        value = cast(raw.strip())
        return math.isfinite(value) and value > 0 and (maximum is None or value <= maximum)
    except (TypeError, ValueError):
        return False


def invalid_numeric_vars():
    """Names of numeric LIBBY_* variables that are set, non-empty and invalid (whether or not Libby is enabled)."""
    invalid = []
    for name in _NUMERIC_VARS:
        raw = os.environ.get(name)
        cast = float if name == _TIMEOUT[0] else int
        maximum = _MAXIMA.get(name)
        if raw is not None and raw.strip() and not _valid(raw, cast, maximum):
            invalid.append(name)
    return invalid


def _problems():
    """(id, message, hint) for each misconfiguration; empty while Libby is disabled. Cheap, no side effects."""
    config = get_config()
    if not config.enabled:
        return []

    from library.models import EMBED_DIM

    problems = []
    if config.embed_dim != EMBED_DIM:
        problems.append((
            "libby.E001",
            f"LIBBY_EMBED_DIM ({config.embed_dim}) does not match library.models.EMBED_DIM ({EMBED_DIM}).",
            "Change LIBBY_EMBED_DIM, EMBED_DIM and the vector(n) columns together (with a migration).",
        ))
    if not config.openai_api_key:
        problems.append((
            "libby.E002",
            "OPENAI_API_KEY is empty while LIBBY_ENABLED is true.",
            "Set OPENAI_API_KEY on the server, or set LIBBY_ENABLED=false.",
        ))
    for name in invalid_numeric_vars():
        kind = "number" if name == _TIMEOUT[0] else "integer"
        limit = f" of at most {int(_MAXIMA[name])}" if name in _MAXIMA else ""
        problems.append((
            "libby.E003",
            f"{name} must be a positive {kind}{limit} (got {os.environ.get(name)!r}).",
            f"Fix or unset {name}.",
        ))
    if not settings.DEBUG and settings.SECRET_KEY == "dev-secret":
        problems.append((
            "libby.E004",
            "SECRET_KEY is the built-in default while DEBUG is false and Libby is enabled.",
            "Set a strong SECRET_KEY in the environment.",
        ))
    return problems


def config_errors():
    """Ids of the problems the system checks detect (never values); for the runtime guard, since checks skip gunicorn."""
    return [problem_id for problem_id, _, _ in _problems()]


@register()
def libby_checks(app_configs, **kwargs):
    """Fail fast on a mis-set Libby deployment; silent while Libby is disabled."""
    found = [checks.Error(msg, hint=hint, id=pid) for pid, msg, hint in _problems()]
    if get_config().enabled and str(settings.DATABASES["default"].get("PORT") or "") == "6543":
        found.append(checks.Warning(
            "The database port is 6543, the Supabase transaction pooler, while Libby is enabled.",
            hint="Libby's per-user lock needs a session-mode connection (direct or port 5432); see LIBBY.md.",
            id="libby.W001",
        ))
    return found
