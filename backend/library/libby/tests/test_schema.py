import importlib
import re
from datetime import date

from django.db import IntegrityError, connection, migrations, transaction
from django.test import TestCase

from accounts.models import EducationLevel, UserLogin, UserProfile
from library.models import EMBED_DIM, Books, LibbyDailyUsage, LibbyMessageLog, LibbyStatus, PolicyChunk

LIBBY_TABLES = ("policy_chunks", "libby_message_log", "libby_daily_usage")


CREATE_API_ROLES = (
    "DO $$ BEGIN "
    "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; "
    "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF; "
    "END $$"
)


def make_book(**extra):
    fields = dict(call_number="LB-1", title="Noli Me Tangere", author="Jose Rizal", publisher="P",
                  year_published="1887", pages="400")
    fields.update(extra)
    return Books.objects.create(**fields)


def make_profile(email="libby@example.com", id_number="libby-1"):
    user = UserLogin.objects.create_user(email, "test-password")
    return UserProfile.objects.create(
        user=user, id_number=id_number, education_level=EducationLevel.COLLEGE, year_level="1",
    )


def scalar(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params or [])
        return cursor.fetchone()


class SchemaTests(TestCase):
    def test_extensions_installed(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT extname FROM pg_extension")
            names = {row[0] for row in cursor.fetchall()}
        self.assertLessEqual({"vector", "pg_trgm"}, names)

    def test_search_tsv_generated(self):
        book = make_book()
        for term, expected in (("rizal", True), ("tangere", True), ("medicine", False)):
            with self.subTest(term=term):
                found = scalar(
                    "SELECT search_tsv @@ websearch_to_tsquery('simple', %s) FROM books WHERE id = %s",
                    [term, book.pk],
                )[0]
                self.assertIs(found, expected)

    def test_indexes_exist(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'books'")
            names = {row[0] for row in cursor.fetchall()}
        self.assertLessEqual({"books_search_tsv_gin", "books_title_trgm", "books_author_trgm"}, names)

    def test_embedding_roundtrip(self):
        book = make_book(embedding=[0.0] * (EMBED_DIM - 1) + [1.0])
        book.refresh_from_db()
        self.assertEqual(len(book.embedding), EMBED_DIM)
        self.assertEqual(float(book.embedding[-1]), 1.0)

    def test_rls_enabled_no_policies(self):
        for table in LIBBY_TABLES:
            with self.subTest(table=table):
                self.assertEqual(
                    scalar("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s", [table]),
                    (True, False),
                )
                self.assertEqual(scalar("SELECT count(*) FROM pg_policies WHERE tablename = %s", [table])[0], 0)

    def test_anon_role_sees_nothing(self):
        """Local proxy for the Supabase Data API: a role with SELECT granted still sees zero rows under RLS."""
        profile = make_profile()
        with connection.cursor() as cursor:
            cursor.execute(
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') "
                "THEN CREATE ROLE anon NOLOGIN; END IF; END $$"
            )
            for table in LIBBY_TABLES:
                cursor.execute(f"GRANT SELECT ON {table} TO anon")
        PolicyChunk.objects.create(source_doc="d", section="1", title="t", text="x", text_hash="h")
        LibbyMessageLog.objects.create(user=profile, question="q", status=LibbyStatus.OK)
        LibbyDailyUsage.objects.create(user=profile, day=date(2026, 1, 1), count=1)
        for table in LIBBY_TABLES:
            with self.subTest(table=table), connection.cursor() as cursor:
                cursor.execute(f"SELECT count(*) FROM {table}")
                self.assertEqual(cursor.fetchone()[0], 1)  # the owner still sees it
                cursor.execute("SET LOCAL ROLE anon")
                try:
                    cursor.execute(f"SELECT count(*) FROM {table}")
                    self.assertEqual(cursor.fetchone()[0], 0)
                finally:
                    cursor.execute("RESET ROLE")

    def test_revoke_block_strips_api_role_grants(self):
        migration = importlib.import_module("library.migrations.0022_libby_tables")
        sequences = [f"{t}_id_seq" for t in LIBBY_TABLES]
        with connection.cursor() as cursor:
            cursor.execute(CREATE_API_ROLES)  # rolled back with the test transaction, like the grants
            for table in LIBBY_TABLES:
                cursor.execute(f"GRANT ALL ON {table} TO anon, authenticated")  # Supabase default privileges
            for sequence in sequences:
                cursor.execute(f"GRANT ALL ON SEQUENCE {sequence} TO anon, authenticated")
            cursor.execute(migration.REVOKE_API_ROLES)  # the exact migration SQL
            for role in ("anon", "authenticated"):
                for table in LIBBY_TABLES:
                    cursor.execute(
                        "SELECT has_table_privilege(%s, %s, 'SELECT') OR has_table_privilege(%s, %s, 'INSERT')",
                        [role, table, role, table],
                    )
                    self.assertIs(cursor.fetchone()[0], False, (role, table))
                for sequence in sequences:
                    cursor.execute("SELECT has_sequence_privilege(%s, %s, 'USAGE')", [role, sequence])
                    self.assertIs(cursor.fetchone()[0], False, (role, sequence))

    def test_revoke_block_noop_without_roles(self):
        migration = importlib.import_module("library.migrations.0022_libby_tables")
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
            if cursor.fetchone()[0]:
                self.skipTest("API roles exist in this cluster")
            cursor.execute(migration.REVOKE_API_ROLES)

    def test_search_and_table_migrations_set_a_lock_timeout_going_forwards_and_back(self):
        from django.core.management import call_command
        from io import StringIO

        for name in ("0021_libby_search", "0022_libby_tables"):
            for backwards in (False, True):
                with self.subTest(migration=name, backwards=backwards):
                    out = StringIO()
                    call_command("sqlmigrate", "library", name, backwards=backwards, stdout=out)
                    statements = [line for line in out.getvalue().splitlines()
                                  if line.strip() and not line.startswith("--") and line not in ("BEGIN;", "COMMIT;")]
                    self.assertEqual(statements[0], "SET LOCAL lock_timeout = '5s';")

    def test_extension_migration_reverse_is_noop(self):
        module = importlib.import_module("library.migrations.0020_libby_extensions")
        ops = module.Migration.operations
        self.assertEqual(len(ops), 1)
        self.assertIsInstance(ops[0], migrations.RunSQL)
        self.assertIs(ops[0].reverse_sql, migrations.RunSQL.noop)
        self.assertEqual(
            re.sub(r"\s+", " ", ops[0].sql).strip(),
            "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;",
        )

    def test_deleting_profile_deletes_logs(self):
        profile = make_profile()
        LibbyMessageLog.objects.create(user=profile, question="q", status=LibbyStatus.OK)
        LibbyDailyUsage.objects.create(user=profile, day=date(2026, 1, 1), count=1)
        profile.user.delete()
        self.assertEqual(LibbyMessageLog.objects.count(), 0)
        self.assertEqual(LibbyDailyUsage.objects.count(), 0)

    def test_usage_unique(self):
        profile = make_profile()
        LibbyDailyUsage.objects.create(user=profile, day=date(2026, 1, 1), count=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            LibbyDailyUsage.objects.create(user=profile, day=date(2026, 1, 1), count=2)

    def test_policy_chunk_unique(self):
        PolicyChunk.objects.create(source_doc="d", section="1", title="t", text="x", text_hash="h")
        with self.assertRaises(IntegrityError), transaction.atomic():
            PolicyChunk.objects.create(source_doc="d", section="1", title="t2", text="y", text_hash="h2")
