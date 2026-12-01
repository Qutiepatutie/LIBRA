import json
from datetime import date

from django.test import TestCase

from accounts.models import RoleChoices
from library.copies import title_status
from library.models import BookCopy, BookRecommendation, BorrowRecords, ConditionChoices, ItemType, StatusChoices
from library.recommender.serve import neighbours_for
from library.test_recommender_build import RecommenderFixtures


class StatusFixtures(RecommenderFixtures):
    def setUp(self):
        self.borrower = self.make_user("secret-id-42", role=RoleChoices.STUDENT)
        self.profile = self.borrower.profile

    def copies(self, book):
        return list(book.copies.order_by("copy_number"))

    def loan(self, copy, status=StatusChoices.ACTIVE, due=None):
        return BorrowRecords.objects.create(user=self.profile, copy=copy, status=status, due_date=due)

    def status(self, book):
        return title_status([book.pk])[book.pk]


class TitleStatusTests(StatusFixtures, TestCase):
    def test_available(self):
        book = self.make_book("S.1", "Three Copies", copies=3)
        self.loan(self.copies(book)[0], due=date(2026, 12, 5))
        self.assertEqual(self.status(book), {"state": "available", "available": 2, "total": 3, "earliest_due": None})

    def test_all_out_earliest_due(self):
        book = self.make_book("S.2", "Two Out", copies=2)
        first, second = self.copies(book)
        self.loan(first, StatusChoices.ACTIVE, date(2026, 12, 5))
        self.loan(second, StatusChoices.OVERDUE, date(2026, 12, 3))
        self.assertEqual(self.status(book), {"state": "all_out", "available": 0, "total": 2, "earliest_due": "2026-12-03"})

    def test_all_out_null_due(self):
        book = self.make_book("S.3", "No Due Date")
        self.loan(self.copies(book)[0], StatusChoices.ACTIVE, None)
        self.assertEqual(self.status(book), {"state": "all_out", "available": 0, "total": 1, "earliest_due": None})

    def test_null_due_ignored_when_another_loan_has_one(self):
        book = self.make_book("S.3b", "Mixed Due", copies=2)
        first, second = self.copies(book)
        self.loan(first, StatusChoices.ACTIVE, None)
        self.loan(second, StatusChoices.DUE, date(2026, 12, 9))
        self.assertEqual(self.status(book)["earliest_due"], "2026-12-09")

    def test_all_requested(self):
        book = self.make_book("S.4", "Both Pending", copies=2)
        for copy in self.copies(book):
            self.loan(copy, StatusChoices.PENDING)
        self.assertEqual(self.status(book), {"state": "all_requested", "available": 0, "total": 2, "earliest_due": None})

    def test_mixed_pending_and_active(self):
        book = self.make_book("S.5", "Pending And Active", copies=2)
        first, second = self.copies(book)
        self.loan(first, StatusChoices.PENDING)
        self.loan(second, StatusChoices.ACTIVE, date(2026, 12, 7))
        self.assertEqual(self.status(book)["state"], "all_out")

    def test_lost_copy_loan_does_not_make_all_out(self):
        book = self.make_book("S.5c", "Good Pending, Lost Active", copies=2)
        good, lost = self.copies(book)
        BookCopy.objects.filter(pk=lost.pk).update(condition=ConditionChoices.LOST)
        self.loan(good, StatusChoices.PENDING)
        self.loan(lost, StatusChoices.ACTIVE, date(2026, 12, 1))
        self.assertEqual(self.status(book), {"state": "all_requested", "available": 0, "total": 2, "earliest_due": None})

    def test_lost_copy_due_date_ignored_for_earliest_due(self):
        book = self.make_book("S.5d", "Good Active, Lost Active", copies=2)
        good, lost = self.copies(book)
        BookCopy.objects.filter(pk=lost.pk).update(condition=ConditionChoices.DAMAGED)
        self.loan(good, StatusChoices.ACTIVE, date(2026, 12, 20))
        self.loan(lost, StatusChoices.OVERDUE, date(2026, 12, 1))
        self.assertEqual(self.status(book)["earliest_due"], "2026-12-20")

    def test_damaged_copy_counts_in_total_not_available(self):
        book = self.make_book("S.5e", "Two Good One Damaged", copies=3)
        BookCopy.objects.filter(pk=self.copies(book)[2].pk).update(condition=ConditionChoices.DAMAGED)
        self.assertEqual(self.status(book), {"state": "available", "available": 2, "total": 3, "earliest_due": None})

    def test_non_int_ids_are_dropped(self):
        book = self.make_book("S.5f", "Only Real")  # pk may be 1, which True == 1
        result = title_status([book.pk, True, "abc", None, 1.0, "7"])
        self.assertEqual(list(result), [book.pk])

    def test_returned_loan_does_not_hold(self):
        book = self.make_book("S.5b", "Returned")
        self.loan(self.copies(book)[0], StatusChoices.RETURNED, date(2026, 11, 1))
        self.assertEqual(self.status(book)["state"], "available")

    def test_thesis_room_use(self):
        thesis = self.make_book("TH S.6", "A Thesis", item_type=ItemType.THESIS)
        self.assertEqual(self.status(thesis), {"state": "room_use", "available": 1, "total": 1, "earliest_due": None})

    def test_hidden(self):
        lost = self.make_book("S.7", "Lost", copies=2)
        first, second = self.copies(lost)
        BookCopy.objects.filter(pk=first.pk).update(condition=ConditionChoices.LOST)
        BookCopy.objects.filter(pk=second.pk).update(is_archived=True)
        archived = self.make_book("S.8", "Archived Title", is_archived=True)
        result = title_status([lost.pk, archived.pk, 999999])
        for key in (lost.pk, archived.pk, 999999):
            with self.subTest(id=key):
                self.assertEqual(result[key]["state"], "hidden")

    def test_status_keys_exact(self):
        books = [self.make_book(f"S.9{i}", f"Book {i}") for i in range(2)]
        result = title_status([b.pk for b in books] + [999999])
        self.assertEqual(len(result), 3)
        for value in result.values():
            self.assertEqual(set(value), {"state", "available", "total", "earliest_due"})

    def test_no_borrower_data(self):
        book = self.make_book("S.10", "Private", copies=2)
        first = self.copies(book)[0]
        BookCopy.objects.filter(pk=first.pk).update(accession_number="ACC-SECRET-777")
        self.loan(first, StatusChoices.ACTIVE, date(2026, 12, 1))
        payload = json.dumps(title_status([book.pk]))
        for secret in ("secret-id-42", "example.com", "ACC-SECRET-777"):
            self.assertNotIn(secret, payload)

    def test_query_count(self):
        books = [self.make_book(f"S.11{i}", f"Counted {i}", copies=2) for i in range(10)]
        self.loan(self.copies(books[0])[0], StatusChoices.ACTIVE, date(2026, 12, 1))
        with self.assertNumQueries(1):
            title_status([b.pk for b in books])

    def test_empty_input(self):
        self.assertEqual(title_status([]), {})


class NeighboursTests(StatusFixtures, TestCase):
    def test_neighbours_for(self):
        source = self.make_book("N.0", "Source")
        recs = [self.make_book(f"N.{i}", f"Rec {i}") for i in range(1, 7)]
        for rank, (rec, score) in enumerate(zip(recs, (0.50, 0.40, 0.30, 0.20, 0.10, 0.05)), start=1):
            BookRecommendation.objects.create(book=source, recommended=rec, rank=rank, score=score)
        type(recs[1]).objects.filter(pk=recs[1].pk).update(is_archived=True)
        expected = [recs[0].pk, recs[2].pk, recs[3].pk, recs[4].pk]  # rank 6 is under the 0.10 threshold
        self.assertEqual(neighbours_for(source), expected)
        self.assertEqual(neighbours_for(source, limit=2), expected[:2])
