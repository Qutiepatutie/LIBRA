import logging
import os
from unittest import mock

from django.core import checks
from django.core.checks import run_checks
from django.test import SimpleTestCase, override_settings

from library.libby.config import config_errors, get_config, libby_checks

KEY = "sk-test-CANARY-KEY"
ENABLED = {"LIBBY_ENABLED": "true", "OPENAI_API_KEY": KEY}


def env(**values):
    """Replace every LIBBY_*/OPENAI_API_KEY variable with exactly `values`."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("LIBBY_") and k != "OPENAI_API_KEY"}
    clean.update(values)
    return mock.patch.dict(os.environ, clean, clear=True)


def check_ids():
    return [e.id for e in libby_checks(None)]


class ConfigTests(SimpleTestCase):
    def test_defaults(self):
        with env():
            c = get_config()
        self.assertIs(c.enabled, False)
        self.assertEqual(c.chat_model, "gpt-6-luna")
        self.assertEqual(c.reasoning_effort, "medium")
        self.assertEqual(c.embed_model, "text-embedding-3-small")
        self.assertEqual(c.embed_dim, 1536)
        self.assertEqual(c.daily_limit, 30)
        self.assertEqual(c.max_input_chars, 500)
        self.assertEqual(c.history_turns, 10)
        self.assertEqual(c.max_rounds, 4)
        self.assertEqual(c.log_retention_days, 90)
        self.assertEqual(c.max_output_tokens, 1200)
        self.assertEqual(c.timeout_seconds, 30.0)

    def test_enabled_parsing(self):
        for raw in ("TRUE", "1", "yes"):
            with self.subTest(raw=raw), env(LIBBY_ENABLED=raw):
                self.assertIs(get_config().enabled, True)
        for raw in ("false", "", "0"):
            with self.subTest(raw=raw), env(LIBBY_ENABLED=raw):
                self.assertIs(get_config().enabled, False)

    def test_bad_int_falls_back(self):
        with env(LIBBY_DAILY_LIMIT="abc"), self.assertLogs("library.libby.config", level=logging.WARNING):
            self.assertEqual(get_config().daily_limit, 30)

    def test_non_positive_or_non_finite_fall_back(self):
        cases = [("LIBBY_HISTORY_TURNS", "0", "history_turns", 10), ("LIBBY_DAILY_LIMIT", "-5", "daily_limit", 30),
                 ("LIBBY_TIMEOUT_SECONDS", "nan", "timeout_seconds", 30.0),
                 ("LIBBY_TIMEOUT_SECONDS", "inf", "timeout_seconds", 30.0),
                 ("LIBBY_DAILY_LIMIT", "1.5", "daily_limit", 30)]
        for name, raw, attr, default in cases:
            with self.subTest(name=name, raw=raw), env(**{name: raw}), self.assertLogs("library.libby.config"):
                self.assertEqual(getattr(get_config(), attr), default)

    def test_api_key_not_in_repr(self):
        with env(OPENAI_API_KEY=KEY):
            c = get_config()
            self.assertEqual(c.openai_api_key, KEY)
            self.assertNotIn(KEY, repr(c))


class QuietLogMixin:
    def setUp(self):
        logger = logging.getLogger("library.libby.config")
        previous = logger.level
        logger.setLevel(logging.CRITICAL)  # invalid-value warnings are expected here
        self.addCleanup(logger.setLevel, previous)


class CheckTests(QuietLogMixin, SimpleTestCase):
    def test_check_dim_mismatch(self):
        with env(**ENABLED, LIBBY_EMBED_DIM="3072"):
            self.assertIn("libby.E001", check_ids())

    def test_check_missing_key(self):
        with env(LIBBY_ENABLED="true"):
            self.assertIn("libby.E002", check_ids())

    def test_check_bad_numbers(self):
        with env(**ENABLED, LIBBY_DAILY_LIMIT="0", LIBBY_MAX_ROUNDS="x",
                 LIBBY_HISTORY_TURNS="1.5", LIBBY_TIMEOUT_SECONDS="nan"), self.assertLogs("library.libby.config"):
            errors = [e for e in libby_checks(None) if e.id == "libby.E003"]
        self.assertEqual(len(errors), 4)
        with env(**ENABLED, LIBBY_TIMEOUT_SECONDS="2.5"):
            self.assertEqual(check_ids(), [])

    def test_check_default_secret_key_when_not_debug(self):
        with env(**ENABLED):
            with override_settings(DEBUG=False, SECRET_KEY="dev-secret"):
                self.assertIn("libby.E004", check_ids())
            with override_settings(DEBUG=True, SECRET_KEY="dev-secret"):
                self.assertNotIn("libby.E004", check_ids())
            with override_settings(DEBUG=False, SECRET_KEY="something-else"):
                self.assertNotIn("libby.E004", check_ids())

    def test_check_clean_config(self):
        with env(**ENABLED), override_settings(DEBUG=False, SECRET_KEY="something-else"):
            self.assertEqual(libby_checks(None), [])

    def test_check_silent_when_disabled(self):
        with env(LIBBY_EMBED_DIM="3072", LIBBY_DAILY_LIMIT="0", LIBBY_MAX_ROUNDS="x"), self.assertLogs("library.libby.config"):
            with override_settings(DEBUG=False, SECRET_KEY="dev-secret"):
                self.assertEqual(libby_checks(None), [])

    def test_check_messages_never_contain_key(self):
        with env(**ENABLED, LIBBY_EMBED_DIM="3072", LIBBY_DAILY_LIMIT="0"):
            with override_settings(DEBUG=False, SECRET_KEY="dev-secret"):
                for e in libby_checks(None):
                    self.assertNotIn(KEY, e.msg + (e.hint or ""))

    def test_check_registered(self):
        with env(**ENABLED, LIBBY_EMBED_DIM="3072"):
            self.assertIn("libby.E001", [m.id for m in run_checks()])


class ConfigErrorsTests(QuietLogMixin, SimpleTestCase):
    def test_config_errors_enabled_without_key(self):
        with env(LIBBY_ENABLED="true"), override_settings(DEBUG=True):
            self.assertEqual(config_errors(), ["libby.E002"])

    def test_config_errors_empty_when_disabled(self):
        with env(LIBBY_EMBED_DIM="3072", LIBBY_DAILY_LIMIT="0"), override_settings(DEBUG=False, SECRET_KEY="dev-secret"):
            self.assertEqual(config_errors(), [])

    def test_config_errors_empty_when_clean(self):
        with env(**ENABLED), override_settings(DEBUG=False, SECRET_KEY="other"):
            self.assertEqual(config_errors(), [])

    def test_config_errors_matches_checks(self):
        with env(**ENABLED, LIBBY_EMBED_DIM="3072", LIBBY_DAILY_LIMIT="0"), override_settings(DEBUG=False, SECRET_KEY="dev-secret"):
            self.assertEqual(config_errors(), [e.id for e in libby_checks(None)])
            self.assertEqual(sorted(set(config_errors())), ["libby.E001", "libby.E003", "libby.E004"])
            self.assertNotIn(KEY, " ".join(config_errors()))
