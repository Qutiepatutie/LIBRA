import csv
import importlib
import json
import os
import runpy
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from library.libby import config
from library.libby.books import embed_text
from library.libby.llm import EmbedResult, LLMError
from library.libby.policies import ingest_policies
from library.libby.testing import FakeEmbedder, ScriptedModel, fake_embed
from library.libby.tests.test_books import BookFixtures
from library.libby.tests.test_config import ENABLED, env
from library.models import Books

BACKEND = Path(__file__).resolve().parents[3]
BOOK_REQUESTS = BACKEND / "library" / "libby" / "eval" / "book_requests.json"
CANARY = "sk-test-CANARY-KEY"
WITH_KEY = {"OPENAI_API_KEY": CANARY}


def run(command, *args, **kwargs):
    out = StringIO()
    call_command(command, *args, stdout=out, **kwargs)
    return out.getvalue()


class SmokeTests(SimpleTestCase):
    def test_smoke_prints_ok(self):
        with env(**WITH_KEY), ScriptedModel([[("text", "OK")]]), FakeEmbedder():
            out = run("libby_smoke")
        self.assertIn("text=OK", out)
        self.assertIn("dims=1536", out)
        self.assertIn("chat_model=gpt-6-luna", out)
        self.assertIn("embed_model=text-embedding-3-small", out)
        self.assertIn("input_tokens=10", out)
        self.assertIn("output_tokens=5", out)
        self.assertIn("reasoning_tokens=3", out)
        self.assertNotIn(CANARY, out)

    def test_smoke_does_not_need_libby_enabled(self):
        with env(**WITH_KEY, LIBBY_ENABLED="false"), ScriptedModel([[("text", "OK")]]), FakeEmbedder():
            self.assertIn("text=OK", run("libby_smoke"))

    def test_smoke_missing_key(self):
        with env():
            with self.assertRaises(CommandError) as ctx:
                run("libby_smoke")
        message = str(ctx.exception)
        self.assertIn("libby_smoke failed", message)
        self.assertIn("OPENAI_API_KEY", message)
        self.assertNotIn("Traceback", message)

    def test_smoke_llm_error_is_a_clean_command_error(self):
        with env(**WITH_KEY), ScriptedModel([[("timeout",)]]), FakeEmbedder():
            with self.assertRaises(CommandError) as ctx:
                run("libby_smoke")
        self.assertEqual(str(ctx.exception), "libby_smoke failed: timeout")
        self.assertNotIn(CANARY, str(ctx.exception))

    def test_smoke_embed_error_never_shows_the_key(self):
        def boom(texts, **_):
            raise LLMError("rate_limited", f"leaked {CANARY}")

        with env(**WITH_KEY), ScriptedModel([[("text", "OK")]]), mock.patch("library.libby.llm.embed", boom):
            with self.assertRaises(CommandError) as ctx:
                run("libby_smoke")
        self.assertEqual(str(ctx.exception), "libby_smoke failed: rate_limited")

    def test_smoke_uses_the_scripted_round_only(self):
        """The suite must never reach the real API: the fake rounds are consumed and nothing else is called."""
        model = ScriptedModel([[("text", "OK")]])
        with env(**WITH_KEY), model, FakeEmbedder() as fake:
            run("libby_smoke")
        self.assertEqual(len(model.inputs), 1)
        self.assertEqual(model.tools, [[]])
        self.assertEqual(fake.texts, ["Libby smoke test"])


class PolicyEvalTests(TestCase):
    def test_eval_policies_runs(self):
        with FakeEmbedder():
            ingest_policies()
            with env(**WITH_KEY):
                out = StringIO()
                try:
                    call_command("libby_eval", "policies", stdout=out)
                except CommandError:
                    pass  # fake embeddings may miss an expected section; the report is what we check
        lines = out.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 21)
        self.assertRegex(lines[-1], r"^passed=\d+/18$")
        self.assertTrue(all(line.split()[0] in ("PASS", "FAIL", "REVIEW") for line in lines[:-1]))
        self.assertEqual(sum(1 for line in lines if line.startswith("REVIEW")), 2)
        self.assertNotIn(CANARY, out.getvalue())

    def test_eval_policies_fails_when_an_answerable_question_misses(self):
        with env(**WITH_KEY), mock.patch("library.management.commands.libby_eval.search_policies", return_value=([], 0)):
            out = StringIO()
            with self.assertRaises(CommandError):
                call_command("libby_eval", "policies", stdout=out)
        self.assertIn("passed=0/18", out.getvalue())

    def test_eval_refuses_without_key(self):
        with env():
            for args in (("policies",), ("books", "--out", "x.csv")):
                with self.subTest(args=args):
                    with self.assertRaises(CommandError) as ctx:
                        run("libby_eval", *args)
                    self.assertIn("OPENAI_API_KEY", str(ctx.exception))


class BookEvalTests(BookFixtures, TestCase):
    def test_eval_books_csv(self):
        for n in range(6):
            book = self.make_book(f"610.{n} N", f"Nursing Care {n}", "Smith", ["nursing"], "caring for sick patients")
            Books.objects.filter(pk=book.pk).update(
                embedding=fake_embed(embed_text(Books.objects.get(pk=book.pk))),
                embedding_model="text-embedding-3-small",
            )
        with tempfile.TemporaryDirectory() as tmp, FakeEmbedder(), env(**WITH_KEY):
            path = Path(tmp) / "out.csv"
            out = run("libby_eval", "books", "--out", str(path))
            with open(path, encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["id", "request", "rank", "book_id", "title", "state", "relevant"])
        self.assertLessEqual(len(rows) - 1, 75)
        self.assertGreater(len(rows) - 1, 0)
        for row in rows[1:]:
            self.assertEqual(row[6], "")
            self.assertIn(int(row[2]), range(1, 6))
        self.assertRegex(out, r"available_share=\d\.\d+")

    def test_csv_cells_cannot_start_a_spreadsheet_formula(self):
        book = self.make_book("610.1 N", "=HYPERLINK(\"http://evil\")", "Smith", [], "")
        Books.objects.filter(pk=book.pk).update(
            embedding=fake_embed(embed_text(Books.objects.get(pk=book.pk))), embedding_model="text-embedding-3-small",
        )
        with tempfile.TemporaryDirectory() as tmp, FakeEmbedder(), env(**WITH_KEY):
            path = Path(tmp) / "out.csv"
            run("libby_eval", "books", "--out", str(path))
            with open(path, encoding="utf-8-sig", newline="") as handle:
                titles = [row[4] for row in list(csv.reader(handle))[1:]]
        self.assertTrue(titles)
        self.assertTrue(all(not t.startswith(("=", "+", "-", "@")) for t in titles))

    def test_eval_books_with_empty_catalog_reports_zero(self):
        with tempfile.TemporaryDirectory() as tmp, FakeEmbedder(), env(**WITH_KEY):
            path = Path(tmp) / "out.csv"
            out = run("libby_eval", "books", "--out", str(path))
        self.assertIn("available_share=0.00", out)


class BookRequestsFileTests(SimpleTestCase):
    def test_book_requests_file(self):
        items = json.loads(BOOK_REQUESTS.read_text(encoding="utf-8"))
        self.assertEqual([i["id"] for i in items], [f"B{n:02d}" for n in range(1, 16)])
        self.assertTrue(all(isinstance(i["request"], str) and i["request"].strip() for i in items))
        requests = " ".join(i["request"].lower() for i in items)
        for needle in ("books about caring for sick patients", "rizal", "something like noli me tangere",
                       "research about nursing theses"):
            self.assertIn(needle, requests)


class TimeoutBoundTests(SimpleTestCase):
    def test_timeout_upper_bound(self):
        with env(LIBBY_TIMEOUT_SECONDS="120"):
            with self.assertLogs("library.libby.config", "WARNING"):
                self.assertEqual(config.get_config().timeout_seconds, 30.0)
            self.assertIn("LIBBY_TIMEOUT_SECONDS", config.invalid_numeric_vars())
        with env(**ENABLED, LIBBY_TIMEOUT_SECONDS="120"):
            with self.assertLogs("library.libby.config", "WARNING"):
                self.assertIn("libby.E003", config.config_errors())
        with env(**ENABLED, LIBBY_TIMEOUT_SECONDS="60"):
            self.assertEqual(config.get_config().timeout_seconds, 60.0)
            self.assertNotIn("LIBBY_TIMEOUT_SECONDS", config.invalid_numeric_vars())
            self.assertNotIn("libby.E003", config.config_errors())

    def test_max_constant(self):
        self.assertEqual(config.TIMEOUT_MAX_SECONDS, 60.0)

    def test_just_over_the_bound_is_invalid(self):
        with env(LIBBY_TIMEOUT_SECONDS="60.5"):
            self.assertEqual(config.invalid_numeric_vars(), ["LIBBY_TIMEOUT_SECONDS"])


class GunicornConfTests(SimpleTestCase):
    def load(self):
        return runpy.run_path(str(BACKEND / "gunicorn.conf.py"))

    def test_gunicorn_conf_supports_streaming(self):
        clean = {k: v for k, v in os.environ.items() if k not in ("GUNICORN_THREADS", "WEB_CONCURRENCY", "PORT")}
        with mock.patch.dict(os.environ, clean, clear=True):
            conf = self.load()
        self.assertEqual(conf["wsgi_app"], "backend.wsgi")
        self.assertEqual(conf["worker_class"], "gthread")
        self.assertEqual(conf["threads"], 4)
        self.assertEqual(conf["workers"], 2)
        self.assertGreater(conf["timeout"], 30)
        self.assertEqual(conf["graceful_timeout"], 30)
        self.assertEqual(conf["bind"], "0.0.0.0:8000")
        with mock.patch.dict(os.environ, {"GUNICORN_THREADS": "6", "WEB_CONCURRENCY": "3", "PORT": "10000"}):
            conf = self.load()
        self.assertEqual((conf["threads"], conf["workers"], conf["bind"]), (6, 3, "0.0.0.0:10000"))

    def test_gunicorn_timeout_exceeds_libby_max(self):
        self.assertGreaterEqual(self.load()["timeout"], config.TIMEOUT_MAX_SECONDS + 20)


class TestSettingsTests(SimpleTestCase):
    def test_test_settings_clear_openai_env(self):
        import backend.test_settings_pg as settings_module

        # Reloading rebuilds DATABASES['default'] in the dict Django is already using; put the live entry back.
        live_entry = settings_module.DATABASES["default"]
        try:
            with mock.patch.dict(os.environ, {
                "OPENAI_BASE_URL": "http://x", "OPENAI_LOG": "debug", "OPENAI_ORG_ID": "org", "OPENAI_API_KEY": "k",
            }):
                importlib.reload(settings_module)
                leftovers = [k for k in os.environ if k.startswith("OPENAI_")]
        finally:
            settings_module.DATABASES["default"] = live_entry
        self.assertEqual(leftovers, [])


class RunbookTests(SimpleTestCase):
    def test_runbook_covers_the_operational_rules(self):
        text = (BACKEND / "LIBBY.md").read_text(encoding="utf-8")
        for needle in (
            "gunicorn backend.wsgi -c gunicorn.conf.py", "WEB_CONCURRENCY", "GUNICORN_THREADS", "6543", "5432",
            "OPENAI_LOG", "purge_libby_logs --check", "embed_books", "libby_smoke", "libby_eval policies",
            "rebuild_recommendations", "ingest_policies", "SECRET_KEY", "changePass",
        ):
            self.assertIn(needle, text)
        self.assertNotIn(CANARY, text)
        self.assertNotRegex(text, r"sk-[A-Za-z0-9]{10,}")
