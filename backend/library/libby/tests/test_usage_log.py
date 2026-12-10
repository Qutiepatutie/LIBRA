import io
import json
import re
import threading
from datetime import timedelta
from types import SimpleNamespace

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import EducationLevel, UserLogin, UserProfile
from library.libby import config
from library.libby.llm import Usage
from library.libby.logging import refund, try_consume, write_log, write_rate_limited
from library.libby.tests.test_config import env
from library.management.commands.purge_libby_logs import Command
from library.models import LibbyDailyUsage, LibbyMessageLog
from library.user_analytics import library_today


def make_profile(email="log@example.com", id_number="log-1"):
    user = UserLogin.objects.create_user(email, "test-password")
    return UserProfile.objects.create(
        user=user, id_number=id_number, education_level=EducationLevel.COLLEGE, year_level="1",
    )


def make_record(**over):
    fields = dict(
        status="ok",
        answer="Sealed water only [5.13.3.4].",
        tools=[
            {"name": "search_policies", "args": {"query": "water"}, "refs": {"sections": ["5.13.3.4"]}, "ms": 12},
            {"name": "search_books", "args": {"query": "nursing"}, "refs": {"ids": [1, 2]}, "ms": 30},
        ],
        usage=Usage(30, 6, 15, 9),
        embed_tokens=4,
    )
    fields.update(over)
    return SimpleNamespace(**fields)


def usage_count(profile, day):
    return LibbyDailyUsage.objects.get(user=profile, day=day).count


def purge(*args):
    out = io.StringIO()
    call_command("purge_libby_logs", *args, stdout=out)
    return out.getvalue()


def age_log(row, **delta):
    LibbyMessageLog.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(**delta))


class DailyCapTests(TestCase):
    def setUp(self):
        self.profile = make_profile()
        self.day = library_today()

    def test_try_consume_limit(self):
        results = [try_consume(self.profile, self.day, 3) for _ in range(4)]
        self.assertEqual(results, [True, True, True, False])
        self.assertEqual(usage_count(self.profile, self.day), 3)

    def test_limit_below_one_is_refused_without_a_row(self):
        self.assertFalse(try_consume(self.profile, self.day, 0))
        self.assertFalse(LibbyDailyUsage.objects.exists())

    def test_days_are_independent(self):
        self.assertTrue(try_consume(self.profile, self.day, 1))
        self.assertTrue(try_consume(self.profile, self.day + timedelta(days=1), 1))

    def test_refund(self):
        try_consume(self.profile, self.day, 5)
        refund(self.profile, self.day)
        self.assertEqual(usage_count(self.profile, self.day), 0)
        refund(self.profile, self.day)
        self.assertEqual(usage_count(self.profile, self.day), 0)

    def test_refund_without_a_row_is_a_no_op(self):
        refund(self.profile, self.day)
        self.assertFalse(LibbyDailyUsage.objects.exists())


class ConcurrentCapTests(TransactionTestCase):
    def test_concurrent_consume_never_exceeds_limit(self):
        profile = make_profile("race@example.com", "race-1")
        day = library_today()
        LibbyDailyUsage.objects.create(user=profile, day=day, count=29)

        barrier = threading.Barrier(8)
        results, errors = [], []

        def worker():
            try:
                barrier.wait(timeout=10)
                results.append(try_consume(profile, day, 30))
            except Exception as exc:  # surfaced below
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 8)
        self.assertEqual(results.count(True), 1)
        self.assertEqual(usage_count(profile, day), 30)


class MessageLogTests(TestCase):
    def setUp(self):
        self.profile = make_profile()

    def test_log_row_fields(self):
        with env():
            row = write_log(self.profile, question="can I bring water?", record=make_record(), latency_ms=845)
        row.refresh_from_db()
        self.assertEqual(row.user_id, self.profile.pk)
        self.assertEqual(row.question, "can I bring water?")
        self.assertEqual(row.answer, "Sealed water only [5.13.3.4].")
        self.assertEqual(row.status, "ok")
        self.assertEqual(
            (row.input_tokens, row.cached_tokens, row.output_tokens, row.reasoning_tokens, row.embed_tokens),
            (30, 6, 15, 9, 4),
        )
        self.assertEqual(row.latency_ms, 845)
        self.assertEqual(row.model, "gpt-6-luna")
        self.assertEqual(row.reasoning_effort, "medium")
        self.assertEqual([t["name"] for t in row.tools], ["search_policies", "search_books"])
        self.assertEqual(LibbyMessageLog.objects.count(), 1)

    def test_usage_summed_like_the_agent_does(self):
        total = Usage()
        total.add(Usage(10, 2, 5, 3))
        total.add(Usage(20, 4, 10, 6))
        with env():
            row = write_log(self.profile, question="q", record=make_record(usage=total), latency_ms=1)
        self.assertEqual((row.input_tokens, row.cached_tokens, row.output_tokens, row.reasoning_tokens),
                         (30, 6, 15, 9))

    def test_dict_usage_is_still_accepted(self):
        usage = {"input_tokens": 3, "cached_tokens": 1, "output_tokens": 2, "reasoning_tokens": 1}
        row = write_log(self.profile, question="q", record=make_record(usage=usage), latency_ms=1)
        self.assertEqual((row.input_tokens, row.cached_tokens, row.output_tokens, row.reasoning_tokens),
                         (3, 1, 2, 1))

    def test_missing_usage_is_zero(self):
        row = write_log(self.profile, question="q", record=make_record(usage=None), latency_ms=1)
        self.assertEqual(row.input_tokens, 0)

    def test_unknown_status_is_logged_as_error(self):
        for bad in ("fall_back", "OK", "", "rate_limited_x", 7):
            with self.subTest(status=bad):
                row = write_log(self.profile, question="q", record=make_record(status=bad), latency_ms=1)
                self.assertEqual(row.status, "error")
        for good in ("ok", "fallback", "refused", "error"):
            with self.subTest(status=good):
                self.assertEqual(write_log(self.profile, question="q", record=make_record(status=good),
                                           latency_ms=1).status, good)

    def test_tool_args_and_refs_are_capped(self):
        record = make_record(tools=[{
            "name": "search_books",
            "args": {"query": "x" * 5000, **{f"k{i}": i for i in range(100)}},
            "refs": {"ids": list(range(500)), "sections": ["s" * 100] * 100},
            "ms": 1,
        }])
        row = write_log(self.profile, question="q", record=record, latency_ms=1)
        tool = row.tools[0]
        self.assertLessEqual(len(tool["args"]), 30)
        self.assertLessEqual(len(tool["args"]["query"]), 200)
        self.assertLessEqual(len(tool["refs"]["ids"]), 30)
        self.assertLessEqual(len(tool["refs"]["sections"]), 30)
        self.assertTrue(all(len(v) <= 200 for v in tool["refs"]["sections"]))
        self.assertLess(len(json.dumps(row.tools)), 20000)

    def test_nested_payload_is_bounded_overall(self):
        """Per-level caps still allow 30 x 30 x 200 chars; the stored record has a total bound."""
        nested = {f"a{i}": {f"b{j}": ["z" * 500] * 30 for j in range(30)} for i in range(30)}
        record = make_record(tools=[{"name": "search_books", "args": nested, "refs": nested, "ms": 1}])
        row = write_log(self.profile, question="q", record=record, latency_ms=1)
        tool = row.tools[0]
        self.assertLessEqual(len(json.dumps(tool["args"])), 4096)
        self.assertLessEqual(len(json.dumps(tool["refs"])), 4096)
        self.assertEqual(tool["name"], "search_books")
        self.assertIs(tool["args"].get("truncated"), True)

    def test_my_loans_error_marker_is_kept_without_content(self):
        rejected = make_record(tools=[
            {"name": "get_my_loans", "args": {"user": "x"}, "refs": {"error": "invalid_arguments"}, "ms": 1},
        ])
        row = write_log(self.profile, question="q", record=rejected, latency_ms=1)
        self.assertEqual(row.tools[0]["refs"], {"loans": 0, "fines": 0, "error": "invalid_arguments"})
        self.assertEqual(row.tools[0]["args"], {})

        ok = make_record(tools=[{"name": "get_my_loans", "args": {}, "refs": {"loans": 2, "fines": 1}, "ms": 1}])
        self.assertEqual(write_log(self.profile, question="q", record=ok, latency_ms=1).tools[0]["refs"],
                         {"loans": 2, "fines": 1})

    def test_my_loans_error_marker_cannot_carry_content(self):
        for hostile in ("Fundamentals of Nursing", "due 2026-12-03", "x" * 100, ["a"], {"t": "x"}, 5):
            with self.subTest(error=hostile):
                record = make_record(tools=[
                    {"name": "get_my_loans", "args": {}, "refs": {"loans": 1, "fines": 0, "error": hostile}, "ms": 1},
                ])
                row = write_log(self.profile, question="q", record=record, latency_ms=1)
                self.assertEqual(row.tools[0]["refs"], {"loans": 1, "fines": 0})

    def test_non_string_status_is_logged_as_error(self):
        for bad in (["ok"], {"ok": 1}, {"ok"}, 1.5, True):
            with self.subTest(status=bad):
                row = write_log(self.profile, question="q", record=make_record(status=bad), latency_ms=1)
                self.assertEqual(row.status, "error")

    def test_normal_tool_records_are_not_altered_by_the_caps(self):
        record = make_record()
        row = write_log(self.profile, question="q", record=record, latency_ms=1)
        self.assertEqual(row.tools, record.tools)

    def test_missing_status_is_logged_as_error(self):
        row = write_log(self.profile, question="q", record=make_record(status=None), latency_ms=1)
        self.assertEqual(row.status, "error")

    def test_model_and_effort_come_from_config(self):
        with env(LIBBY_CHAT_MODEL="other-model", LIBBY_REASONING_EFFORT="low"):
            row = write_log(self.profile, question="q", record=make_record(), latency_ms=1)
        self.assertEqual((row.model, row.reasoning_effort), ("other-model", "low"))

    def test_nothing_but_the_whitelisted_fields_is_stored(self):
        record = make_record(
            output_items=[{"type": "reasoning", "encrypted_content": "SECRET-REASONING"}],
            input="SECRET-PROMPT",
            prompt="SECRET-PROMPT",
            ip="10.0.0.1",
        )
        row = write_log(self.profile, question="q", record=record, latency_ms=1)
        blob = json.dumps({f.name: str(getattr(row, f.attname)) for f in LibbyMessageLog._meta.fields})
        for secret in ("SECRET-REASONING", "SECRET-PROMPT", "10.0.0.1"):
            self.assertNotIn(secret, blob)
        names = {f.name for f in LibbyMessageLog._meta.fields}
        self.assertEqual(
            names,
            {"id", "user", "created_at", "question", "answer", "tools", "input_tokens", "cached_tokens",
             "output_tokens", "reasoning_tokens", "embed_tokens", "latency_ms", "status", "model",
             "reasoning_effort"},
        )

    def test_tool_records_are_reduced_to_name_args_refs_ms(self):
        record = make_record(tools=[
            {"name": "search_books", "args": {"query": "x"}, "refs": {"ids": [1]}, "ms": 3,
             "output": "FULL-TOOL-OUTPUT", "result": {"title": "Leaky"}},
        ])
        row = write_log(self.profile, question="q", record=record, latency_ms=1)
        self.assertEqual(row.tools, [{"name": "search_books", "args": {"query": "x"}, "refs": {"ids": [1]}, "ms": 3}])

    def test_my_loans_not_copied_into_log(self):
        """G-11: for get_my_loans only counts are logged, even if the record carries more."""
        record = make_record(tools=[
            {
                "name": "get_my_loans",
                "args": {"user": "someone-else"},
                "refs": {"loans": 2, "fines": 1, "titles": ["Fundamentals of Nursing"], "due": ["2026-12-03"]},
                "ms": 5,
                "output": '<my_loans>{"loans":[{"title":"Fundamentals of Nursing","due_date":"2026-12-03"}]}</my_loans>',
            },
        ])
        row = write_log(self.profile, question="when is my book due?", record=record, latency_ms=1)
        row.refresh_from_db()
        self.assertEqual(row.tools, [{"name": "get_my_loans", "args": {}, "refs": {"loans": 2, "fines": 1}, "ms": 5}])
        serialized = json.dumps(row.tools)
        self.assertNotIn("Fundamentals", serialized)
        self.assertNotIn("2026-12-03", serialized)

    def test_my_loans_counts_must_be_integers(self):
        record = make_record(tools=[
            {"name": "get_my_loans", "args": {}, "refs": {"loans": "Secret Title", "fines": None}, "ms": 1},
        ])
        row = write_log(self.profile, question="q", record=record, latency_ms=1)
        self.assertEqual(row.tools[0]["refs"], {"loans": 0, "fines": 0})

    def test_rate_limited_logged_without_tokens(self):
        row = write_rate_limited(self.profile, question="one more please")
        row.refresh_from_db()
        self.assertEqual(row.status, "rate_limited")
        self.assertEqual(row.question, "one more please")
        self.assertEqual(row.answer, "")
        self.assertEqual(row.tools, [])
        self.assertEqual(
            (row.input_tokens, row.cached_tokens, row.output_tokens, row.reasoning_tokens, row.embed_tokens,
             row.latency_ms),
            (0, 0, 0, 0, 0, 0),
        )


class PurgeTests(TestCase):
    def setUp(self):
        self.profile = make_profile()
        self.other = make_profile("other@example.com", "other-1")

    def log(self, profile=None, **age):
        row = write_rate_limited(profile or self.profile, question="q")
        if age:
            age_log(row, **age)
        return row

    def test_purge_boundary(self):
        keep = self.log(days=89, hours=23)
        old = self.log(days=90, seconds=1)
        older = self.log(days=120)
        today = library_today()
        keep_usage = LibbyDailyUsage.objects.create(user=self.profile, day=today - timedelta(days=6), count=1)
        edge_usage = LibbyDailyUsage.objects.create(user=self.profile, day=today - timedelta(days=7), count=1)
        old_usage = LibbyDailyUsage.objects.create(user=self.profile, day=today - timedelta(days=8), count=1)

        with env():
            out = purge()

        self.assertTrue(LibbyMessageLog.objects.filter(pk=keep.pk).exists())
        self.assertFalse(LibbyMessageLog.objects.filter(pk__in=[old.pk, older.pk]).exists())
        self.assertTrue(LibbyDailyUsage.objects.filter(pk=keep_usage.pk).exists())
        self.assertTrue(LibbyDailyUsage.objects.filter(pk=edge_usage.pk).exists())
        self.assertFalse(LibbyDailyUsage.objects.filter(pk=old_usage.pk).exists())
        self.assertEqual(out.strip(), "deleted_logs=2 deleted_usage=1")

    def test_retention_follows_config(self):
        row = self.log(days=11)
        with env(LIBBY_LOG_RETENTION_DAYS="10"):
            purge()
        self.assertFalse(LibbyMessageLog.objects.filter(pk=row.pk).exists())

    def _two_users(self):
        today = library_today()
        mine = self.log(self.profile)
        theirs = self.log(self.other)
        LibbyDailyUsage.objects.create(user=self.profile, day=today, count=3)
        LibbyDailyUsage.objects.create(user=self.other, day=today, count=4)
        return mine, theirs

    def assert_only_other_left(self, theirs):
        self.assertEqual(list(LibbyMessageLog.objects.values_list("pk", flat=True)), [theirs.pk])
        self.assertEqual(list(LibbyDailyUsage.objects.values_list("user_id", flat=True)), [self.other.pk])

    def test_purge_user_only_that_user(self):
        _, theirs = self._two_users()
        out = purge("--user", str(self.profile.pk))
        self.assert_only_other_left(theirs)
        self.assertEqual(out.strip(), "deleted_logs=1 deleted_usage=1")

    def test_purge_id_number_only_that_user(self):
        _, theirs = self._two_users()
        purge("--id-number", "log-1")
        self.assert_only_other_left(theirs)

    def test_purge_unknown_user_fails(self):
        self.log()
        with self.assertRaises(CommandError):
            purge("--user", "999999")
        with self.assertRaises(CommandError):
            purge("--id-number", "nobody")
        self.assertEqual(LibbyMessageLog.objects.count(), 1)

    def test_purge_user_and_id_number_together_fail(self):
        with self.assertRaises(CommandError):
            purge("--user", str(self.profile.pk), "--id-number", "log-1")

    def test_purge_refuses_invalid_retention(self):
        old = self.log(days=400)
        for bad in ("0", "-5", "abc"):
            with self.subTest(value=bad):
                with env(LIBBY_LOG_RETENTION_DAYS=bad):
                    with self.assertRaises(CommandError):
                        purge()
                self.assertTrue(LibbyMessageLog.objects.filter(pk=old.pk).exists())

    def test_purge_is_not_blocked_by_libby_system_checks(self):
        """A misconfigured Libby (E002: no key) must not stop the retention cron job."""
        self.assertEqual(Command.requires_system_checks, [])
        old = self.log(days=400)
        with env(LIBBY_ENABLED="true"):
            # execute() runs the system checks (as manage.py does) unless the command opts out.
            Command(stdout=io.StringIO(), stderr=io.StringIO()).execute(
                user=None, id_number=None, check=False, skip_checks=False, force_color=False, no_color=False,
            )
        self.assertFalse(LibbyMessageLog.objects.filter(pk=old.pk).exists())

    def test_purge_output_has_no_content(self):
        self.log(days=100)
        out = purge()
        self.assertRegex(out, r"^deleted_logs=\d+ deleted_usage=\d+\s*$")
        self.assertIsNone(re.search(r"log@example|log-1", out))

    def test_purge_check_flags_stale_rows(self):
        fresh = self.log(days=91)
        with env():
            out = io.StringIO()
            call_command("purge_libby_logs", "--check", stdout=out)  # 91 d < 90 + 2 d: passes
        stale = self.log(days=93)
        with env():
            with self.assertRaises(CommandError):
                purge("--check")
        # --check deletes nothing
        self.assertEqual(LibbyMessageLog.objects.filter(pk__in=[fresh.pk, stale.pk]).count(), 2)


class InvalidNumericVarsTests(TestCase):
    def test_invalid_numeric_vars(self):
        with env(
            LIBBY_LOG_RETENTION_DAYS="0",
            LIBBY_TIMEOUT_SECONDS="nan",
            LIBBY_DAILY_LIMIT="1.5",
            LIBBY_MAX_ROUNDS="4",
        ):
            with self.assertLogs("library.libby.config", "WARNING"):
                self.assertFalse(config.get_config().enabled)  # warns and falls back
            names = config.invalid_numeric_vars()
        self.assertEqual(
            sorted(names), ["LIBBY_DAILY_LIMIT", "LIBBY_LOG_RETENTION_DAYS", "LIBBY_TIMEOUT_SECONDS"]
        )

    def test_unset_and_empty_are_not_listed(self):
        with env(LIBBY_LOG_RETENTION_DAYS="", LIBBY_DAILY_LIMIT="   "):
            self.assertEqual(config.invalid_numeric_vars(), [])

    def test_valid_values_are_not_listed(self):
        with env(LIBBY_LOG_RETENTION_DAYS="30", LIBBY_TIMEOUT_SECONDS="12.5"):
            self.assertEqual(config.invalid_numeric_vars(), [])

    def test_e003_still_reports_when_enabled(self):
        with env(LIBBY_ENABLED="true", OPENAI_API_KEY="k", LIBBY_DAILY_LIMIT="-1"):
            with self.assertLogs("library.libby.config", "WARNING"):
                self.assertIn("libby.E003", config.config_errors())


class AnswerCleaningTests(TestCase):
    def test_control_characters_and_surrogates_in_the_answer_do_not_lose_the_row(self):
        from types import SimpleNamespace

        from library.libby.llm import Usage
        from library.libby.logging import write_log

        user = UserLogin.objects.create_user("clean@example.com", "pw")
        profile = UserProfile.objects.create(user=user, id_number="clean-1")
        record = SimpleNamespace(status="ok", answer="ans" + chr(0) + "wer" + chr(0xD800) + chr(10) + "end",
                                 tools=[], usage=Usage(), embed_tokens=0)
        row = write_log(profile, question="q", record=record, latency_ms=1)
        row.refresh_from_db()
        self.assertEqual(row.answer, "answer" + chr(10) + "end")
