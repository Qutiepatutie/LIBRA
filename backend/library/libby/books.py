"""Book embeddings, hybrid search (vector + full text + trigram merged with RRF) and similar books.

All SQL uses ``%s`` parameters; user and model text is never formatted into SQL text.
Read-only except ``embed_books``, which writes only books.embedding*.
"""
import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass

from django.db import connection, transaction

from library.copies import HIDDEN, ROOM_USE, AVAILABLE, title_status
from library.models import Books, ItemType
from library.recommender.dewey import subject_token
from library.recommender.serve import neighbours_for

from . import llm
from .config import get_config
from .policies import vector_literal

logger = logging.getLogger(__name__)

RRF_K = 60
MAX_CANDIDATES = 30
KEYWORD_MIN_BEFORE_TRIGRAM = 5
TRIGRAM_THRESHOLD = 0.3
TITLE_MATCH_THRESHOLD = 0.4
SIMILAR_VECTOR_LIMIT = 12


def _norm(text):
    """Case-insensitive, whitespace-insensitive form for comparing titles and authors."""
    return " ".join(text.lower().split())


PLACEHOLDER_TEXT = {"", "none", "null"}


def _real_text(value):
    """The stripped text, or "" when it is blank or a saved placeholder such as the literal "None"."""
    text = str(value).strip() if value is not None else ""
    return "" if text.lower() in PLACEHOLDER_TEXT else text


def _dewey_label(call_number):
    token = subject_token(call_number)
    return token[1] if token else None


def embed_text(book):
    """The text that is embedded for a title; never includes the call number."""
    lines = [book.title]
    if book.author:
        lines.append(f"by {book.author}")
    label = _dewey_label(book.call_number)
    if label:
        lines.append(f"Subject: {label}")
    lines.append(f"Type: {book.item_type}")
    description = _real_text(book.description)
    if description:
        lines.append(description)
    tags = [tag for tag in map(_real_text, book.tags or []) if tag]
    if tags:
        lines.append("Tags: " + ", ".join(tags))
    return "\n".join(lines)


@dataclass
class EmbedReport:
    embedded: int
    skipped: int
    batches: int
    tokens: int


def embed_books(batch_size=100):
    """Embed non-archived titles whose text or embedding model changed; each batch commits on its own."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    model = get_config().embed_model
    pending, skipped = [], 0
    for book in Books.objects.filter(is_archived=False).order_by("id"):
        text = embed_text(book)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if book.embedding_hash == digest and book.embedding_model == model and book.embedding is not None:
            skipped += 1
        else:
            pending.append((book, text, digest))

    batches = tokens = 0
    for start in range(0, len(pending), batch_size):
        batch = pending[start:start + batch_size]
        result = llm.embed_with_backoff([text for _, text, _ in batch])
        for (book, _, digest), vector in zip(batch, result.vectors):
            book.embedding, book.embedding_model, book.embedding_hash = vector, model, digest
        with transaction.atomic():
            Books.objects.bulk_update([b for b, _, _ in batch], ["embedding", "embedding_model", "embedding_hash"])
        batches += 1
        tokens += result.tokens
    return EmbedReport(len(pending), skipped, batches, tokens)


def rrf(lists, k=RRF_K):
    """Reciprocal rank fusion of ranked id lists; ties by id ascending."""
    scores = defaultdict(float)
    for ranked in lists:
        for rank, item in enumerate(ranked, start=1):
            scores[item] += 1.0 / (k + rank)
    return sorted(scores, key=lambda item: (-scores[item], item))


def _ids(sql, params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return [row[0] for row in cursor.fetchall()]


def vector_ids(vec, limit=MAX_CANDIDATES, exclude_ids=(), *, include_theses=True):
    """Non-archived titles nearest to ``vec`` by cosine distance (theses only if asked, so they use no slots)."""
    return _ids(
        "SELECT id FROM books WHERE is_archived = false AND embedding IS NOT NULL "
        "AND (%s::boolean OR item_type <> %s) "
        "AND NOT (id = ANY(%s::bigint[])) ORDER BY embedding <=> %s::vector, id LIMIT %s",
        [include_theses, ItemType.THESIS, list(exclude_ids), vector_literal(vec), int(limit)],
    )


def keyword_ids(query, limit=MAX_CANDIDATES, *, include_theses=True):
    """Full-text matches, topped up with trigram matches when there are few."""
    if not query or not query.strip():
        return []
    found = _ids(
        "SELECT id FROM books WHERE is_archived = false AND (%s::boolean OR item_type <> %s) "
        "AND search_tsv @@ websearch_to_tsquery('simple', %s) "
        "ORDER BY ts_rank_cd(search_tsv, websearch_to_tsquery('simple', %s)) DESC, id LIMIT %s",
        [include_theses, ItemType.THESIS, query, query, int(limit)],
    )
    if len(found) < KEYWORD_MIN_BEFORE_TRIGRAM:
        fuzzy = _ids(
            "SELECT id FROM books WHERE is_archived = false AND (%s::boolean OR item_type <> %s) "
            "AND (similarity(title, %s) >= %s OR similarity(author, %s) >= %s) "
            "ORDER BY GREATEST(similarity(title, %s), similarity(author, %s)) DESC, id LIMIT %s",
            [include_theses, ItemType.THESIS, query, TRIGRAM_THRESHOLD, query, TRIGRAM_THRESHOLD,
             query, query, int(limit)],
        )
        seen = set(found)
        found += [i for i in fuzzy if i not in seen]
    return found[:limit]


def availability_sort(ids, statuses):
    """Drop hidden titles; available and room-use first, then all-out and all-requested; stable."""
    kept = [i for i in ids if statuses.get(i, {}).get("state", HIDDEN) != HIDDEN]
    first = (AVAILABLE, ROOM_USE)
    return [i for i in kept if statuses[i]["state"] in first] + [i for i in kept if statuses[i]["state"] not in first]


MAX_BOOK_ID = 2 ** 63 - 1


def shown_titles(ids):
    """Title and author (nothing else, SEC-06) for each visible non-archived id; any other id is absent."""
    ids = [i for i in ids if type(i) is int and 0 < i <= MAX_BOOK_ID]  # out of bigint range would fail the query
    statuses = title_status(ids)
    visible = [i for i in ids if statuses[i]["state"] != HIDDEN]
    return {pk: {"title": title, "author": author} for pk, title, author in
            Books.objects.filter(pk__in=visible, is_archived=False).values_list("pk", "title", "author")}


def candidate_rows(ids, statuses):
    """The only fields about a title that ever reach the model (SEC-06)."""
    by_id = {b.pk: b for b in Books.objects.filter(pk__in=list(ids)).defer("embedding")}
    return [
        {"id": b.pk, "title": b.title, "author": b.author, "item_type": b.item_type,
         "dewey_label": _dewey_label(b.call_number), "status": statuses[b.pk]}
        for b in (by_id[i] for i in ids if i in by_id)
    ]


def _finish(ranked, include_theses):
    """Drop theses if asked, attach status, sort availability-first, cap, and build rows."""
    if not include_theses:
        theses = set(Books.objects.filter(pk__in=ranked, item_type=ItemType.THESIS).values_list("pk", flat=True))
        ranked = [i for i in ranked if i not in theses]
    statuses = title_status(ranked)
    ordered = availability_sort(ranked, statuses)[:MAX_CANDIDATES]
    return candidate_rows(ordered, statuses)


def search_books(query, include_theses=False, *, embed_timeout=10.0):
    """Hybrid search; returns (candidate rows, embed tokens). Degrades to keyword-only if embedding fails."""
    vector_list, tokens = [], 0
    if embed_timeout > 0 and query and query.strip():
        try:
            result = llm.embed([query], timeout=embed_timeout)
            vector_list = vector_ids(result.vectors[0], include_theses=include_theses)
            tokens = result.tokens
        except llm.LLMError as exc:
            logger.warning("Libby query embedding failed (%s); using keyword search only", exc.code)
    ranked = rrf([vector_list, keyword_ids(query, include_theses=include_theses)])
    return _finish(ranked, include_theses), tokens


def match_title(title):
    """The best visible non-archived title for ``title``: exact (case-insensitive) first, else fuzzy.

    Several records can share a title; the lowest id may be hidden (all copies lost), so candidates are
    tried in order until one is visible. Returns None when none is.
    """
    ids = list(Books.objects.filter(is_archived=False, title__iexact=title).order_by("id").values_list("pk", flat=True))
    if not ids and title.strip():
        ids = _ids(
            "SELECT id FROM books WHERE is_archived = false AND similarity(title, %s) >= %s "
            "ORDER BY similarity(title, %s) DESC, id LIMIT 5",
            [title, TITLE_MATCH_THRESHOLD, title],
        )
    statuses = title_status(ids)
    for book_id in ids:
        if statuses[book_id]["state"] != HIDDEN:
            return Books.objects.get(pk=book_id)
    return None


def same_work_ids(book_id):
    """Ids of every non-archived record with the same title and author (case and spacing ignored), the book included."""
    book = Books.objects.get(pk=book_id)
    ids = _ids(
        "SELECT id FROM books WHERE is_archived = false "
        "AND lower(regexp_replace(btrim(title), '[[:space:]]+', ' ', 'g')) = %s "
        "AND lower(regexp_replace(btrim(author), '[[:space:]]+', ' ', 'g')) = %s",
        [_norm(book.title), _norm(book.author)],
    )
    return set(ids) | {book_id}


def find_similar_books(title):
    """Titles similar to the one named: TF-IDF neighbours fused with stored-embedding neighbours."""
    book = match_title(title)
    if book is None or title_status([book.pk])[book.pk]["state"] == HIDDEN:
        return {"matched": None, "candidates": []}  # hidden titles are never returned by any book tool
    vector_list = []
    if book.embedding is not None:
        vector_list = vector_ids(book.embedding, SIMILAR_VECTOR_LIMIT, exclude_ids=[book.pk])
    ranked = [i for i in rrf([neighbours_for(book, 12), vector_list]) if i != book.pk]

    key = (_norm(book.title), _norm(book.author))
    same_work = {b.pk for b in Books.objects.filter(pk__in=ranked).defer("embedding")
                 if (_norm(b.title), _norm(b.author)) == key}
    ranked = [i for i in ranked if i not in same_work]
    return {
        "matched": {"id": book.pk, "title": book.title},
        "candidates": _finish(ranked, include_theses=book.item_type == ItemType.THESIS),
    }


def status_matches(title, limit=5):
    """Titles matching ``title`` (exact first, then trigram) with their availability; hidden ones dropped."""
    ids = list(Books.objects.filter(is_archived=False, title__iexact=title).order_by("id").values_list("pk", flat=True))
    if title.strip():
        ids += [i for i in _ids(
            "SELECT id FROM books WHERE is_archived = false AND similarity(title, %s) >= %s "
            "ORDER BY similarity(title, %s) DESC, id LIMIT %s",
            [title, TRIGRAM_THRESHOLD, title, int(limit) + 5],
        ) if i not in ids]
    statuses = title_status(ids)
    kept = [i for i in ids if statuses[i]["state"] != HIDDEN][:limit]
    by_id = {b.pk: b for b in Books.objects.filter(pk__in=kept).defer("embedding")}
    return [{"id": i, "title": by_id[i].title, "author": by_id[i].author, "status": statuses[i]} for i in kept]
