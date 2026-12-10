"""Copy availability, derived on every read; there is no stored "available" flag."""
from django.db.models import Count, DateField, Exists, IntegerField, Max, Min, OuterRef, Prefetch, Subquery
from django.db.models.functions import Coalesce

from .models import BookCopy, Books, BorrowRecords, ConditionChoices, ItemType, StatusChoices
from .user_analytics import OPEN_STATUSES


# A pending request already reserves its copy, so it holds the copy like a checkout.
HOLD_STATUSES = (StatusChoices.PENDING, *OPEN_STATUSES)


def available_copies(book=None):
    """Circulating copies with no hold-status loan, optionally for one title, by copy number."""
    held = BorrowRecords.objects.filter(copy=OuterRef('pk'), status__in=HOLD_STATUSES)
    copies = BookCopy.objects.filter(is_archived=False, condition=ConditionChoices.GOOD).filter(~Exists(held))
    if book is not None:
        copies = copies.filter(book=book)
    return copies.order_by('copy_number')


def _count_per_title(copies):
    # A subquery per count, not a join, so other annotations on the caller's queryset stay exact.
    counts = copies.filter(book=OuterRef('pk')).order_by().values('book').annotate(n=Count('pk')).values('n')
    return Coalesce(Subquery(counts, output_field=IntegerField()), 0)


def with_copy_counts(books_qs):
    """Annotate titles with total_copies (non-archived) and available_copies."""
    return books_qs.annotate(
        total_copies=_count_per_title(BookCopy.objects.filter(is_archived=False)),
        available_copies=_count_per_title(available_copies()),
    )


def with_availability(copies_qs):
    """Annotate is_available from the single rule above, so listing copies costs no query per copy."""
    return copies_qs.annotate(is_available=Exists(available_copies().filter(pk=OuterRef("pk"))))


def catalog_books(books_qs):
    """Titles with copy counts and the non-archived copies (listed_copies) the catalog serializer reads."""
    listed = with_availability(BookCopy.objects.filter(is_archived=False)).order_by("copy_number")
    # The Libby embedding (1536 floats) is never part of a catalog response, so it is not loaded.
    return with_copy_counts(books_qs.defer("embedding")).prefetch_related(
        Prefetch("copies", queryset=listed, to_attr="listed_copies"),
    )


AVAILABLE = "available"
ALL_OUT = "all_out"
HIDDEN = "hidden"
ROOM_USE = "room_use"
ALL_REQUESTED = "all_requested"


def title_availability(book_ids):
    """Map title id to AVAILABLE, ALL_OUT or HIDDEN in one query; ids not found are absent."""
    good = BookCopy.objects.filter(book=OuterRef("pk"), is_archived=False, condition=ConditionChoices.GOOD)
    rows = Books.objects.filter(pk__in=list(book_ids)).annotate(
        has_good=Exists(good),
        has_free=Exists(available_copies().filter(book=OuterRef("pk"))),
    ).values_list("pk", "has_good", "has_free")
    return {pk: AVAILABLE if free else ALL_OUT if good_copy else HIDDEN for pk, good_copy, free in rows}


def title_status(book_ids):
    """Map every requested title id to a borrower-free status dict, in one query.

    {"state", "available", "total", "earliest_due"}: state is AVAILABLE, ALL_OUT, ALL_REQUESTED,
    ROOM_USE (theses never leave the room) or HIDDEN (unknown, archived, or no good copy).
    earliest_due is an ISO date of the earliest open loan on a good copy, None when no open loan has a due date.
    Never selects user, accession or loan ids. Non-int ids are ignored (absent from the result).
    """
    ids = [i for i in book_ids if type(i) is int]  # drops bools and anything a caller failed to coerce
    open_loans = BorrowRecords.objects.filter(
        copy__book=OuterRef("pk"), copy__is_archived=False, copy__condition=ConditionChoices.GOOD,
        status__in=OPEN_STATUSES,
    )
    good = BookCopy.objects.filter(book=OuterRef("pk"), is_archived=False, condition=ConditionChoices.GOOD)
    earliest = open_loans.order_by().values("copy__book").annotate(due=Min("due_date")).values("due")
    rows = with_copy_counts(Books.objects.filter(pk__in=ids)).annotate(
        has_good=Exists(good),
        has_open=Exists(open_loans),
        earliest_due=Subquery(earliest, output_field=DateField()),
    ).values_list("pk", "is_archived", "item_type", "has_good", "has_open", "earliest_due",
                  "available_copies", "total_copies")

    result = {pk: {"state": HIDDEN, "available": 0, "total": 0, "earliest_due": None} for pk in ids}
    for pk, archived, item_type, has_good, has_open, due, available, total in rows:
        if archived or not has_good:
            continue
        if item_type == ItemType.THESIS:
            state = ROOM_USE
        elif available >= 1:
            state = AVAILABLE
        elif has_open:
            state = ALL_OUT
        else:
            state = ALL_REQUESTED
        result[pk] = {
            "state": state, "available": available, "total": total,
            "earliest_due": due.isoformat() if state == ALL_OUT and due else None,
        }
    return result


def assign_copy(book):
    """Return the lowest-numbered available copy of a title, or None. Call inside transaction.atomic().

    The title row is locked, not the copy rows: a concurrent request only adds a loan row and
    leaves the copy row untouched, so a copy lock would not make the second request re-check.
    """
    book_id = getattr(book, 'pk', book)
    if Books.objects.select_for_update().filter(pk=book_id).first() is None:
        return None
    return available_copies(book_id).first()


def next_copy_number(book):
    """Highest copy number so far, archived copies included, plus one."""
    highest = BookCopy.objects.filter(book=book).aggregate(highest=Max('copy_number'))['highest']
    return (highest or 0) + 1
