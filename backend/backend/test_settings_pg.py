"""Throwaway local Postgres (pgvector/pgvector:pg18). Never points at the live DB.

Run from the backend directory (container libby-test-pg on 127.0.0.1:55433):

    python manage.py test library.libby --settings=backend.test_settings_pg -v 2
"""
import os

from django.core.exceptions import ImproperlyConfigured

os.environ.setdefault("SUPABASE_URL", "http://127.0.0.1:9")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test-only-dummy-key")

from .test_settings import *  # noqa: E402,F401,F403

DATABASES['default'] = {
    'ENGINE': 'django.db.backends.postgresql',
    'NAME': 'postgres',
    'USER': os.environ.get('LIBBY_TEST_DB_USER', 'postgres'),
    'PASSWORD': os.environ.get('LIBBY_TEST_DB_PASSWORD', 'postgres'),
    'HOST': os.environ.get('LIBBY_TEST_DB_HOST', '127.0.0.1'),
    'PORT': os.environ.get('LIBBY_TEST_DB_PORT', '55433'),
    'TEST': {'NAME': 'test_bookly_libby'},
}

# The test runner creates and drops a database on this host: local only.
if DATABASES['default']['HOST'] not in ('127.0.0.1', 'localhost', '::1'):
    raise ImproperlyConfigured("test_settings_pg only runs against a local Postgres (LIBBY_TEST_DB_HOST).")



def scrub_env(environ):
    """Tests must never reach the real API or inherit a developer's Libby settings.

    Removes every OPENAI_* variable (key, base URL, org, log level) and every LIBBY_* variable except the
    LIBBY_TEST_* ones that configure this file.
    """
    for name in [k for k in environ if k.startswith("OPENAI_")
                 or (k.startswith("LIBBY_") and not k.startswith("LIBBY_TEST_"))]:
        del environ[name]


scrub_env(os.environ)
