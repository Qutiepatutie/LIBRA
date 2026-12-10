import csv
import json
import os
import runpy
import subprocess
import sys
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from library.libby import config
from library.libby.books import embed_text
from library.libby.llm import LLMError
from library.libby.policies import ingest_policies
from library.libby.testing import FakeEmbedder, ScriptedModel, fake_embed
from library.libby.tests.test_books import BookFixtures
from library.libby.tests.test_config import ENABLED, env
from library.models import Books, ItemType

BACKEND = Path(__file__).resolve().parents[3]
BOOK_REQUESTS = BACKEND / "library" / "libby" / "eval" / "book_requests.json"
CANARY = "sk-test-CANARY-KEY"
WITH_KEY = {"OPENAI_API_KEY": CANARY}


def run(command, *args, **kwargs):
    out = StringIO()
    call_command(command, *args, stdout=out, **kwargs)
    return out.getvalue()


def smoke_rounds(chat=None, contract=None, final=None):
    """Rounds libby_smoke consumes: a plain chat, a forced tool call, then the round after the tool result."""
    return [
        chat or [("text", "OK")],
        contract or [("reasoning", "r1"), ("call", "search_policies", {"query": "smoke test"}, "call_1")],
        final or [("text", "done")],
    ]


class SmokeTests(SimpleTestCase):
    def test_smoke_prints_ok(self):
        with env(**WITH_KEY), ScriptedModel(smoke_rounds()), FakeEmbedder():
            out = run("libby_smoke")
        self.assertIn("text=OK", out)
        self.assertIn("dims=1536", out)
        self.assertIn("chat_model=gpt-6-luna", out)
        self.assertIn("embed_model=text-embedding-3-small", out)
        self.assertIn("input_tokens=10", out)
        self.assertIn("output_tokens=5", out)
        self.assertIn("reasoning_tokens=3", out)
        self.assertIn("tools_contract=ok", out)
        self.assertNotIn(CANARY, out)

    def test_smoke_does_not_need_libby_enabled(self):
        with env(**WITH_KEY, LIBBY_ENABLED="false"), ScriptedModel(smoke_rounds()), FakeEmbedder():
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

        with env(**WITH_KEY), ScriptedModel(smoke_rounds()), mock.patch("library.libby.llm.embed", boom):
            with self.assertRaises(CommandError) as ctx:
                run("libby_smoke")
        self.assertEqual(str(ctx.exception), "libby_smoke failed: rate_limited")

    def test_smoke_uses_the_scripted_rounds_only(self):
        """The suite must never reach the real API: the fake rounds are consumed and nothing else is called."""
        model = ScriptedModel(smoke_rounds())
        with env(**WITH_KEY), model, FakeEmbedder() as fake:
            run("libby_smoke")
        self.assertEqual(len(model.inputs), 3)
        self.assertEqual(model.tools[0], [])
        self.assertEqual(fake.texts, ["Libby smoke test"])

    def test_smoke_exercises_strict_schemas_and_the_stateless_second_round(self):
        from library.libby import tools

        model = ScriptedModel(smoke_rounds())
        with env(**WITH_KEY), model, FakeEmbedder():
            run("libby_smoke")
        # Round 2 sends the real strict tool schemas and forces a call to search_policies.
        self.assertEqual(model.tools[1], tools.SCHEMAS)
        self.assertEqual(model.tool_choices[1], {"type": "function", "name": "search_policies"})
        self.assertTrue(all(s["strict"] for s in model.tools[1]))
        # Round 3 passes back the model's own output items (reasoning included), then the tool result.
        second = model.inputs[2]
        self.assertEqual([i.get("type") for i in second[len(model.inputs[1]):]],
                         ["reasoning", "function_call", "function_call_output"])
        output = second[-1]
        self.assertEqual(output["call_id"], "call_1")
        self.assertTrue(output["output"].startswith("<policy_text>"))
        self.assertEqual(model.tools[2], tools.SCHEMAS)

    def test_smoke_fails_cleanly_when_no_tool_call_comes_back(self):
        with env(**WITH_KEY), ScriptedModel(smoke_rounds(contract=[("text", "no call")])), FakeEmbedder():
            with self.assertRaises(CommandError) as ctx:
                run("libby_smoke")
        self.assertEqual(str(ctx.exception), "libby_smoke failed: no_tool_call")

    def test_smoke_fails_cleanly_when_the_second_round_does_not_complete(self):
        with env(**WITH_KEY), ScriptedModel(smoke_rounds(final=[("incomplete",)])), FakeEmbedder():
            with self.assertRaises(CommandError) as ctx:
                run("libby_smoke")
        self.assertEqual(str(ctx.exception), "libby_smoke failed: incomplete")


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
        self.assertLessEqual(len(rows) - 1, 5 * len(json.loads(BOOK_REQUESTS.read_text(encoding="utf-8"))))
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


class BookEvalRoutingTests(BookFixtures, TestCase):
    def eval_rows(self):
        with tempfile.TemporaryDirectory() as tmp, FakeEmbedder(), env(**WITH_KEY):
            path = Path(tmp) / "out.csv"
            run("libby_eval", "books", "--out", str(path))
            with open(path, encoding="utf-8-sig", newline="") as handle:
                return list(csv.DictReader(handle))

    @staticmethod
    def first_request(predicate):
        return next(i for i in json.loads(BOOK_REQUESTS.read_text(encoding="utf-8")) if predicate(i))

    def test_similar_request_goes_through_find_similar_and_never_returns_the_named_title(self):
        item = self.first_request(lambda i: i.get("tool") == "find_similar_books")
        named = self.make_book("800 A", item["title"], "Author One", ["novel"], "a novel about justice")
        other = self.make_book("800 B", "Another Novel", "Author Two", ["novel"], "a novel about justice")
        self.seed(named, other)
        rows = [r for r in self.eval_rows() if r["id"] == item["id"]]
        ids = [int(r["book_id"]) for r in rows]
        self.assertIn(other.pk, ids)
        self.assertNotIn(named.pk, ids)  # a plain search would rank the named title first

    def test_thesis_request_can_return_theses(self):
        item = self.first_request(lambda i: i.get("include_theses") and not i.get("tool"))
        thesis = self.make_book("TH 1", item["request"], "Student", ["research"], item["request"],
                                item_type=ItemType.THESIS)
        self.seed(thesis)
        rows = [r for r in self.eval_rows() if r["id"] == item["id"]]
        self.assertIn(thesis.pk, [int(r["book_id"]) for r in rows])

    def test_other_requests_still_hide_theses(self):
        item = self.first_request(lambda i: not i.get("include_theses") and not i.get("tool"))
        thesis = self.make_book("TH 1", item["request"], "Student", ["care"], item["request"],
                                item_type=ItemType.THESIS)
        self.seed(thesis)
        rows = [r for r in self.eval_rows() if r["id"] == item["id"]]
        self.assertNotIn(thesis.pk, [int(r["book_id"]) for r in rows])


class BookScoreTests(SimpleTestCase):
    HEADER = ["id", "request", "rank", "book_id", "title", "state", "relevant"]

    def score(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "judged.csv"
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(self.HEADER)
                writer.writerows(rows)
            with env():  # scoring is offline: no OpenAI key needed
                return run("libby_eval", "books", "--score", str(path))

    def test_precision_and_available_share(self):
        out = self.score([
            ["B01", "r1", 1, 1, "t", "available", "y"],
            ["B01", "r1", 2, 2, "t", "all_out", "Y"],
            ["B01", "r1", 3, 3, "t", "available", "n"],
            ["B01", "r1", 4, 4, "t", "room_use", "1"],
            ["B01", "r1", 5, 5, "t", "all_requested", "no"],
            ["B02", "r2", 1, 6, "t", "available", "yes"],
            ["B02", "r2", 2, 7, "t", "available", "true"],
        ])
        lines = out.strip().splitlines()
        self.assertIn("B01 precision_at_5=0.60 judged=5", lines)
        self.assertIn("B02 precision_at_5=1.00 judged=2", lines)
        self.assertEqual(lines[-1], "precision_at_5=0.71 judged=7 available_share=0.71")

    def test_blank_rows_are_not_judged(self):
        out = self.score([
            ["B01", "r1", 1, 1, "t", "available", "y"],
            ["B01", "r1", 2, 2, "t", "available", ""],
        ])
        self.assertIn("B01 precision_at_5=1.00 judged=1", out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("precision_at_5=1.00 judged=1"))

    def test_nothing_judged_is_reported_not_divided_by_zero(self):
        out = self.score([["B01", "r1", 1, 1, "t", "available", ""]])
        self.assertIn("judged=0", out)

    def test_unknown_relevance_value_is_an_error(self):
        with self.assertRaises(CommandError) as ctx:
            self.score([["B01", "r1", 1, 1, "t", "available", "maybe"]])
        self.assertIn("maybe", str(ctx.exception))

    def test_missing_columns_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, env():
            path = Path(tmp) / "bad.csv"
            path.write_text("id,request\nB01,x\n", encoding="utf-8")
            with self.assertRaises(CommandError):
                run("libby_eval", "books", "--score", str(path))

    def test_score_and_out_together_are_refused(self):
        with env(**WITH_KEY):
            with self.assertRaises(CommandError):
                run("libby_eval", "books", "--score", "a.csv", "--out", "b.csv")


class BookRequestsFileTests(SimpleTestCase):
    def test_book_requests_file(self):
        items = json.loads(BOOK_REQUESTS.read_text(encoding="utf-8"))
        self.assertEqual([i["id"] for i in items], [f"N{n:02d}" for n in range(1, 19)])
        self.assertTrue(all(isinstance(i["request"], str) and i["request"].strip() for i in items))
        self.assertTrue(all(i.get("tool", "search_books") in ("search_books", "find_similar_books") for i in items))
        similar = [i for i in items if i.get("tool") == "find_similar_books"]
        self.assertEqual([i["id"] for i in similar], ["N15", "N16"])
        self.assertTrue(all(isinstance(i["title"], str) and i["title"].strip() for i in similar))
        self.assertEqual([i["id"] for i in items if i.get("include_theses") is True],
                         [f"N{n:02d}" for n in range(9, 15)])
        self.assertEqual([i["id"] for i in items if "no-match" in i.get("note", "")], ["N17", "N18"])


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
    def test_scrub_env_removes_openai_and_libby_but_keeps_test_vars(self):
        from backend.test_settings_pg import scrub_env

        environ = {
            "OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "http://x", "OPENAI_LOG": "debug", "OPENAI_ORG_ID": "org",
            "LIBBY_ENABLED": "true", "LIBBY_DAILY_LIMIT": "1", "LIBBY_TEST_DB_PORT": "55434", "PATH": "/bin",
        }
        scrub_env(environ)
        self.assertEqual(environ, {"LIBBY_TEST_DB_PORT": "55434", "PATH": "/bin"})

    def test_test_settings_clear_openai_env(self):
        """The scrub ran when the settings module loaded: nothing OPENAI_* is left in this process."""
        self.assertEqual([k for k in os.environ if k.startswith("OPENAI_")], [])


class WrongSettingsGuardTests(SimpleTestCase):
    def run_libby_tests(self, settings_module, **extra_env):
        env_vars = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
        env_vars.update(extra_env)
        return subprocess.run(
            [sys.executable, "manage.py", "test", "library.libby.tests.test_config", "--settings=" + settings_module],
            cwd=BACKEND, env=env_vars, capture_output=True, text=True, timeout=120,
        )

    def test_libby_tests_refuse_to_run_under_other_settings(self):
        """B12-2: under any settings but test_settings_pg the package fails before a database is touched."""
        result = self.run_libby_tests("backend.test_settings")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("backend.test_settings_pg", output)
        self.assertNotIn("Creating test database", output)
        self.assertNotIn("Ran ", output.split("backend.test_settings_pg")[0])

    def test_libby_tests_run_under_the_pg_settings(self):
        """The same invocation with the right settings gets past the guard (config tests need no database)."""
        result = self.run_libby_tests("backend.test_settings_pg")
        self.assertIn("Ran ", result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class RunbookTests(SimpleTestCase):
    def test_runbook_covers_the_operational_rules(self):
        text = (BACKEND / "LIBBY.md").read_text(encoding="utf-8")
        for needle in (
            "gunicorn backend.wsgi -c gunicorn.conf.py", "WEB_CONCURRENCY", "GUNICORN_THREADS", "6543", "5432",
            "OPENAI_LOG", "purge_libby_logs --check", "embed_books", "libby_smoke", "libby_eval policies",
            "rebuild_recommendations", "ingest_policies", "SECRET_KEY", "changePass",
            "up to `LIBBY_TIMEOUT_SECONDS`", "/rest/v1/libby_message_log", "lock_timeout", "first words",
            "OPENAI_API_KEY` is not needed", "--score", "precision@5",
        ):
            self.assertIn(needle, text)
        self.assertNotIn(CANARY, text)
        self.assertNotRegex(text, r"sk-[A-Za-z0-9]{10,}")
