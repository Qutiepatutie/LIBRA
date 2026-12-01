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
}
_TIMEOUT = ("LIBBY_TIMEOUT_SECONDS", 30.0)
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
    timeout_seconds: float


def _number(name, default, cast):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return cast(raw.strip())
    except (TypeError, ValueError):
        logger.warning("Invalid %s %r; using %s", name, raw, default)
        return default


def get_config():
    env = os.environ.get
    values = {field_name: _number(name, default, int) for field_name, (name, default) in _INTS.items()}
    return LibbyConfig(
        enabled=env("LIBBY_ENABLED", "").strip().lower() in ("true", "1", "yes"),
        openai_api_key=env("OPENAI_API_KEY", "").strip(),
        chat_model=env("LIBBY_CHAT_MODEL", "gpt-6-luna").strip() or "gpt-6-luna",
        reasoning_effort=env("LIBBY_REASONING_EFFORT", "medium").strip() or "medium",
        embed_model=env("LIBBY_EMBED_MODEL", "text-embedding-3-small").strip() or "text-embedding-3-small",
        timeout_seconds=_number(*_TIMEOUT, float),
        **values,
    )


def _positive_number(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return False
    return math.isfinite(value) and value > 0


@register()
def libby_checks(app_configs, **kwargs):
    """Fail fast on a mis-set Libby deployment; silent while Libby is disabled."""
    config = get_config()
    if not config.enabled:
        return []

    from library.models import EMBED_DIM

    errors = []
    if config.embed_dim != EMBED_DIM:
        errors.append(checks.Error(
            f"LIBBY_EMBED_DIM ({config.embed_dim}) does not match library.models.EMBED_DIM ({EMBED_DIM}).",
            hint="Change LIBBY_EMBED_DIM, EMBED_DIM and the vector(n) columns together (with a migration).",
            id="libby.E001",
        ))
    if not config.openai_api_key:
        errors.append(checks.Error(
            "OPENAI_API_KEY is empty while LIBBY_ENABLED is true.",
            hint="Set OPENAI_API_KEY on the server, or set LIBBY_ENABLED=false.",
            id="libby.E002",
        ))
    for name in _NUMERIC_VARS:
        raw = os.environ.get(name)
        if raw is not None and raw.strip() and not _positive_number(raw):
            errors.append(checks.Error(
                f"{name} must be a positive number (got {raw!r}).",
                hint=f"Fix or unset {name}.",
                id="libby.E003",
            ))
    if not settings.DEBUG and settings.SECRET_KEY == "dev-secret":
        errors.append(checks.Error(
            "SECRET_KEY is the built-in default while DEBUG is false and Libby is enabled.",
            hint="Set a strong SECRET_KEY in the environment.",
            id="libby.E004",
        ))
    return errors
