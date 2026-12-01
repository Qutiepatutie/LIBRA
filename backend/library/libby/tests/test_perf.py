import json
from datetime import date

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from library.copies import catalog_books, title_status
from library.libby.books import candidate_rows, status_matches
from library.libby.grounding import build_cards
from library.libby.tools import build_tools
from library.models import BookRecommendation, Books, BorrowRecords, StatusChoices
from library.recommender.serve import recommendations_for
from library.test_recommender_build import RecommenderFixtures

VECTOR_COLUMN = '"books"."embedding"'


class EmbeddingNotLoadedTests(RecommenderFixtures, TestCase):
    """The 1536-float vector must not ride along on queries that never read it."""

    def setUp(self):
        self.user = self.make_user("perf-1")
        self.profile = self.user.profile
        self.book = self.make_book("610.1 A", "Nursing Basics", "Smith")
        self.other = self.make_book("610.2 B", "Nursing Advanced", "Jones")

    def assert_no_vector_selected(self, queries):
        selected = [q["sql"] for q in queries if VECTOR_COLUMN in q["sql"]]
        self.assertEqual(selected, [])

    def test_catalog_books_sql_does_not_select_the_vector(self):
        self.assertNotIn(VECTOR_COLUMN, str(catalog_books(Books.objects.all()).query))

    def test_get_books_endpoint_does_not_load_the_vector(self):
        client = APIClient()
        client.force_authenticate(self.user)
        with CaptureQueriesContext(connection) as queries:
            response = client.get("/getBooks/")
        self.assertEqual(response.status_code, 200)
        self.assert_no_vector_selected(queries)
        for item in response.json()["data"]:
            self.assertNotIn("embedding", item)
        self.assertEqual({i["title"] for i in response.json()["data"]}, {"Nursing Basics", "Nursing Advanced"})

    def test_recommendations_do_not_load_the_vector(self):
        BookRecommendation.objects.create(book=self.book, recommended=self.other, rank=1, score=0.9)
        with CaptureQueriesContext(connection) as queries:
            items = recommendations_for(self.book, include_score=False)
        self.assertEqual(len(items), 1)
        self.assert_no_vector_selected(queries)

    def test_libby_loaders_do_not_load_the_vector(self):
        ids = [self.book.pk, self.other.pk]
        statuses = title_status(ids)
        with CaptureQueriesContext(connection) as queries:
            rows = candidate_rows(ids, statuses)
            matches = status_matches("Nursing Basics")
            cards = build_cards([{"id": self.book.pk, "reason": "r"}])
        self.assertEqual((len(rows), len(matches), len(cards)), (2, 2, 1))
        self.assert_no_vector_selected(queries)

    def test_my_loans_does_not_load_the_vector(self):
        BorrowRecords.objects.create(user=self.profile, copy=self.book.copies.get(), status=StatusChoices.ACTIVE,
                                     due_date=date(2026, 12, 9))
        box = build_tools(self.profile, "student", date(2026, 12, 1))
        with CaptureQueriesContext(connection) as queries:
            out = box.dispatch("get_my_loans", "{}")
        self.assertIn("Nursing Basics", out)
        self.assert_no_vector_selected(queries)
