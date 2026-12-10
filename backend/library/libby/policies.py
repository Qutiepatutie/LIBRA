"""Policy RAG: chunk the LRC policy markdown, embed it, and search it by vector similarity."""
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from django.db import connection, transaction

from . import llm
from .config import get_config

POLICY_PATH = Path(__file__).parent / "policies" / "library_policies.md"
SOURCE_DOC = "library_policies.md"

_NUMBERED = re.compile(r"^(\d+(?:\.\d+)*(?:\s*[–-]\s*\d+(?:\.\d+)*)?)\s+(.+)$")
_HEADING = re.compile(r"^(#{1,3}) (.*)$")


@dataclass
class Chunk:
    section: str
    title: str
    text: str
    text_hash: str


@dataclass
class IngestReport:
    created: int
    updated: int
    unchanged: int
    deleted: int
    embed_calls: int


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _section_and_title(heading):
    numbered = _NUMBERED.match(heading)
    if numbered:
        return numbered.group(1), numbered.group(2)
    return _slug(heading.split(" — ")[0]), heading


def _body(lines):
    """Body text of a chunk; a trailing horizontal rule belongs to the layout, not the policy."""
    while lines and lines[-1].strip() in ("", "---"):
        lines = lines[:-1]
    return "\n".join(lines)


def chunk_policies(markdown):
    """One chunk per ``###`` heading, prefixed with its most recent ``##`` heading."""
    chunks = []
    parent = ""
    heading = None
    body = []

    def finish():
        if heading is None:
            return
        text = f"{parent}\n\n### {heading}\n{_body(body)}".strip()
        section, title = _section_and_title(heading)
        chunks.append(Chunk(section, title, text, hashlib.sha256(text.encode("utf-8")).hexdigest()))

    for line in markdown.splitlines():
        match = _HEADING.match(line)
        if not match:
            if heading is not None:
                body.append(line)
            continue
        finish()
        heading, body = None, []
        level, content = len(match.group(1)), match.group(2).strip()
        if level == 2:
            parent = content
        elif level == 3:
            heading = content
    finish()
    sections = [c.section for c in chunks]
    duplicates = sorted({s for s in sections if sections.count(s) > 1})
    if duplicates:
        raise ValueError(f"duplicate policy section: {', '.join(duplicates)}")
    return chunks


def vector_literal(vec):
    """pgvector text literal for a raw-SQL parameter, e.g. ``[0.1,0.2]``."""
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


def ingest_policies(path=POLICY_PATH):
    """Sync policy_chunks with the file; embeds only new or changed chunks, in one call.

    Rows are keyed by the file name, so ingesting another file never touches the real policy chunks.
    The embedding call happens before the write transaction opens.
    """
    from library.models import PolicyChunk

    path = Path(path)
    source_doc = path.name
    chunks = chunk_policies(path.read_text(encoding="utf-8"))  # raises on duplicate sections, before any API call
    model = get_config().embed_model
    existing = {row.section: row for row in PolicyChunk.objects.filter(source_doc=source_doc)}
    todo = [c for c in chunks
            if (row := existing.get(c.section)) is None
            or row.text_hash != c.text_hash or row.embedding_model != model or row.embedding is None]

    vectors, embed_calls = {}, 0
    if todo:
        result = llm.embed_with_backoff([c.text for c in todo])
        embed_calls = 1
        vectors = {c.section: v for c, v in zip(todo, result.vectors)}

    created = updated = 0
    with transaction.atomic():
        for chunk in todo:
            values = {"title": chunk.title, "text": chunk.text, "text_hash": chunk.text_hash,
                      "embedding": vectors[chunk.section], "embedding_model": model}
            _, was_created = PolicyChunk.objects.update_or_create(
                source_doc=source_doc, section=chunk.section, defaults=values)
            created += was_created
            updated += not was_created
        keep = {c.section for c in chunks}
        deleted, _ = PolicyChunk.objects.filter(source_doc=source_doc).exclude(section__in=keep).delete()
    return IngestReport(created, updated, len(chunks) - len(todo), deleted, embed_calls)


def search_policies(query, k=5, *, embed_timeout=10.0):
    """Top-k policy chunks by cosine distance to the query; returns (rows, embed tokens)."""
    result = llm.embed([query], timeout=embed_timeout)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, section, title, text FROM policy_chunks "
            "WHERE source_doc = %s AND embedding IS NOT NULL "
            "ORDER BY embedding <=> %s::vector, id LIMIT %s",
            [SOURCE_DOC, vector_literal(result.vectors[0]), int(k)],
        )
        rows = [{"chunk_id": r[0], "section": r[1], "title": r[2], "text": r[3]} for r in cursor.fetchall()]
    return rows, result.tokens
