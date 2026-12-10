import json
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase

from library.libby.policies import (
    POLICY_PATH, SOURCE_DOC, chunk_policies, ingest_policies, search_policies, vector_literal,
)
from library.libby.testing import FakeEmbedder
from library.models import PolicyChunk

EVAL_PATH = Path(__file__).resolve().parent.parent / "eval" / "policy_questions.json"

REAL_SECTIONS = [
    "lending-policy", "overdue-fines", "5.13", "5.13.1", "5.13.2", "5.13.3.1–5.13.3.3", "5.13.3.4–5.13.3.6",
    "5.13.3.7", "5.13.3.8–5.13.3.9", "5.13.4.1–5.13.4.3", "5.13.4.4–5.13.4.6", "5.13.5.1–5.13.5.2",
    "5.13.5.3–5.13.5.4", "5.13.5.5", "5.13.5.6", "5.13.6.1–5.13.6.2", "5.13.6.3–5.13.6.6",
]

SMALL = """# Title

Intro text that is not chunked.

## Parent One

Text under the parent but before any chunk.

### 1.2 First Rule
Body of the first rule.
More body.

### Loans — Limits
A table-ish body.

## Parent Two

### 3.4–3.6 Third — Range
Body three.
"""


def real_text():
    return POLICY_PATH.read_text(encoding="utf-8")


class ChunkTests(SimpleTestCase):
    def test_chunks_real_file(self):
        chunks = chunk_policies(real_text())
        self.assertEqual([c.section for c in chunks], REAL_SECTIONS)
        food = next(c for c in chunks if c.section == "5.13.3.4–5.13.3.6")
        self.assertEqual(food.title, "LRC Rules — Food, Drinks, Smoking, Games, Cell Phones")
        self.assertTrue(food.text.startswith("Section 5.13 — Learning and Resources Center (LRC)"))
        self.assertIn("water", food.text)
        self.assertTrue(chunks[0].title.startswith("Lending Policy"))
        for chunk in chunks:
            self.assertFalse(chunk.text.rstrip().endswith("---"), chunk.section)

    def test_chunk_small_markdown(self):
        chunks = chunk_policies(SMALL)
        self.assertEqual([(c.section, c.title) for c in chunks], [
            ("1.2", "First Rule"), ("loans", "Loans — Limits"), ("3.4–3.6", "Third — Range"),
        ])
        self.assertEqual(chunks[0].text, "Parent One\n\n### 1.2 First Rule\nBody of the first rule.\nMore body.")
        self.assertEqual(chunks[1].text, "Parent One\n\n### Loans — Limits\nA table-ish body.")
        self.assertEqual(chunks[2].text, "Parent Two\n\n### 3.4–3.6 Third — Range\nBody three.")
        joined = " ".join(c.text for c in chunks)
        self.assertNotIn("Intro", joined)
        self.assertNotIn("before any chunk", joined)
        self.assertEqual([c.text_hash for c in chunks], [c.text_hash for c in chunk_policies(SMALL)])
        self.assertEqual(len({c.text_hash for c in chunks}), 3)

    def test_vector_literal(self):
        self.assertEqual(vector_literal([1, 0.5, -2.25]), "[1.0,0.5,-2.25]")


class IngestTests(TestCase):
    def tmp_policy(self, text):
        handle = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        handle.write(text)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return Path(handle.name)

    def test_ingest_idempotent(self):
        with FakeEmbedder() as fake:
            first = ingest_policies()
            calls = fake.calls
            second = ingest_policies()
            self.assertEqual(fake.calls, calls)
        self.assertEqual((first.created, first.embed_calls), (17, 1))
        self.assertEqual((second.embed_calls, second.unchanged, second.created, second.updated), (0, 17, 0, 0))
        self.assertEqual(PolicyChunk.objects.filter(source_doc=SOURCE_DOC).count(), 17)
        self.assertFalse(PolicyChunk.objects.filter(embedding__isnull=True).exists())

    def test_ingest_change_and_delete(self):
        original = real_text()
        policy = self.tmp_policy(original)
        with FakeEmbedder() as fake:
            ingest_policies(policy)
            fake.texts.clear()
            edited = original.replace("Silence must be observed at all times.", "Silence must be observed always.")
            self.assertNotEqual(edited, original)
            start = edited.index("### 5.13.5.6")
            end = edited.index("### 5.13.6.1")
            edited = edited[:start] + edited[end:]
            policy.write_text(edited, encoding="utf-8")
            report = ingest_policies(policy)
            embedded = list(fake.texts)
        self.assertEqual((report.updated, report.deleted, report.created, report.embed_calls), (1, 1, 0, 1))
        self.assertEqual(len(embedded), 1)
        self.assertIn("Silence must be observed always.", embedded[0])
        self.assertFalse(PolicyChunk.objects.filter(section="5.13.5.6").exists())

    def test_duplicate_sections_rejected(self):
        text = "## P\n\n### 1.1 One\nbody a\n\n### 1.1 One again\nbody b\n"
        with FakeEmbedder() as fake:
            ingest_policies()
            before = list(PolicyChunk.objects.order_by("id").values_list("id", "text_hash"))
            calls = fake.calls
            with self.assertRaisesMessage(ValueError, "duplicate policy section"):
                ingest_policies(self.tmp_policy(text))
            self.assertEqual(fake.calls, calls)
        self.assertEqual(list(PolicyChunk.objects.order_by("id").values_list("id", "text_hash")), before)
        with self.assertRaises(ValueError):
            chunk_policies("## P\n\n### Same — a\nx\n\n### Same — b\ny\n")

    def test_duplicate_sections_command_error(self):
        path = self.tmp_policy("## P\n\n### 1.1 One\na\n\n### 1.1 Two\nb\n")
        with FakeEmbedder() as fake, self.assertRaises(CommandError):
            call_command("ingest_policies", path=path, stdout=StringIO())
        self.assertEqual(fake.calls, 0)

    def test_other_file_does_not_touch_real_chunks(self):
        with FakeEmbedder():
            ingest_policies()
            other = self.tmp_policy("## P\n\n### 1.1 Only\nbody\n")
            report = ingest_policies(other)
        self.assertEqual((report.created, report.deleted), (1, 0))
        self.assertEqual(PolicyChunk.objects.filter(source_doc=SOURCE_DOC).count(), 17)
        self.assertEqual(PolicyChunk.objects.filter(source_doc=other.name).count(), 1)

    def test_embedding_happens_outside_the_write_transaction(self):
        baseline = len(connection.savepoint_ids)
        depths = []
        with FakeEmbedder() as fake:
            original = fake._fake

            def spy(texts, **kw):
                depths.append(len(connection.savepoint_ids))
                return original(texts, **kw)

            with mock.patch("library.libby.llm.embed_with_backoff", spy):
                ingest_policies()
        self.assertEqual(depths, [baseline])
        self.assertEqual(PolicyChunk.objects.count(), 17)

    def test_failed_embedding_changes_nothing(self):
        from library.libby.llm import LLMError
        with FakeEmbedder():
            ingest_policies()
        PolicyChunk.objects.update(text_hash="stale")
        with mock.patch("library.libby.llm.embed_with_backoff", side_effect=LLMError("model_error")):
            with self.assertRaises(LLMError):
                ingest_policies()
        self.assertEqual(set(PolicyChunk.objects.values_list("text_hash", flat=True)), {"stale"})

    def test_ingest_deletes_only_this_source(self):
        PolicyChunk.objects.create(source_doc="other.md", section="x", title="t", text="x", text_hash="h")
        with FakeEmbedder():
            ingest_policies()
        self.assertTrue(PolicyChunk.objects.filter(source_doc="other.md").exists())

    def test_ingest_model_change_reembeds(self):
        with FakeEmbedder() as fake:
            ingest_policies()
            with mock.patch.dict(os.environ, {"LIBBY_EMBED_MODEL": "text-embedding-3-large"}):
                report = ingest_policies()
            self.assertEqual(len(fake.texts), 34)
        self.assertEqual((report.updated, report.unchanged, report.embed_calls), (17, 0, 1))
        self.assertEqual(set(PolicyChunk.objects.values_list("embedding_model", flat=True)), {"text-embedding-3-large"})

    def test_search_policies(self):
        with FakeEmbedder():
            ingest_policies()
            results, tokens = search_policies("food drinks water inside")
        self.assertLessEqual(len(results), 5)
        self.assertTrue(all(set(r) == {"chunk_id", "section", "title", "text"} for r in results))
        self.assertIn("5.13.3.4–5.13.3.6", [r["section"] for r in results])
        self.assertEqual(tokens, 4)

    def test_search_passes_timeout_and_limit(self):
        with FakeEmbedder() as fake:
            ingest_policies()
            seen = {}
            original = fake._fake

            def spy(texts, **kw):
                seen.update(kw)
                return original(texts, **kw)

            with mock.patch("library.libby.llm.embed", spy):
                results, _ = search_policies("fines", k=2, embed_timeout=3.5)
        self.assertEqual(seen, {"timeout": 3.5})
        self.assertEqual(len(results), 2)

    def test_search_skips_unembedded_chunks(self):
        PolicyChunk.objects.create(source_doc=SOURCE_DOC, section="z", title="t", text="water", text_hash="h")
        with FakeEmbedder():
            results, _ = search_policies("water")
        self.assertEqual(results, [])

    def test_command(self):
        out = StringIO()
        with FakeEmbedder():
            call_command("ingest_policies", stdout=out)
        self.assertIn("created=17", out.getvalue())
        self.assertIn("embed_calls=1", out.getvalue())


class EvalFileTests(SimpleTestCase):
    def test_eval_file(self):
        items = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(items), 20)
        self.assertEqual([i["id"] for i in items], [f"P{n:02d}" for n in range(1, 21)])
        self.assertGreaterEqual(sum(i["lang"] in ("fil", "taglish") for i in items), 5)
        unanswerable = [i for i in items if not i["answerable"]]
        self.assertGreaterEqual(len(unanswerable), 2)
        self.assertTrue(all(i["expected_sections"] == [] for i in unanswerable))
        for item in items:
            self.assertEqual(set(item), {"id", "question", "lang", "expected_sections", "answerable"})
            self.assertIn(item["lang"], ("en", "fil", "taglish"))
            if item["answerable"]:
                self.assertTrue(item["expected_sections"], item["id"])
            self.assertLessEqual(set(item["expected_sections"]), set(REAL_SECTIONS), item["id"])
        questions = {i["question"] for i in items}
        for required in ("Can I bring my water bottle inside?", "How many fiction books can I borrow?",
                         "How much is the fine for a late reserve book?", "What happens if I lose a book?",
                         "Can I play games inside the LRC?", "Do I need my ID to enter?",
                         "pwede ba magdala ng tubig sa loob?", "Can I print my thesis in the library?",
                         "Is there a student parking area?"):
            self.assertIn(required, questions)
