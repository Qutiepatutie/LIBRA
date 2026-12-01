"""Libby tests need the throwaway local Postgres settings.

Without ``--settings=backend.test_settings_pg``, ``backend/settings.py`` loads ``backend/.env``, which points at the
live database. Fail here, at import, before the test runner touches any database.
"""
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

REQUIRED_SETTINGS = "backend.test_settings_pg"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")

if settings.SETTINGS_MODULE != REQUIRED_SETTINGS or settings.DATABASES["default"].get("HOST") not in LOCAL_HOSTS:
    raise ImproperlyConfigured(
        f"Libby tests must run with --settings={REQUIRED_SETTINGS} against a local Postgres "
        f"(active settings: {settings.SETTINGS_MODULE}). Refusing to run: no database was touched."
    )
