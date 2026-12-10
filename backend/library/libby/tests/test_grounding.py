from django.test import SimpleTestCase, TestCase

from library.libby.grounding import (
    CitationFilter, build_cards, citation_items, clean_reason, clean_show_books, resolve_marker, safe_cover_url,
)
from library.models import BookCopy, Books, ConditionChoices
from library.test_recommender_build import RecommenderFixtures

RANGE = "5.13.3.4–5.13.3.6"
SECTIONS = {RANGE: {"title": "LRC Rules — Food", "text": "stored policy text"}}


def run(chunks, sections=None):
    """Feed chunks; returns (list of per-feed outputs, full output incl. flush, filter)."""
    f = CitationFilter(SECTIONS if sections is None else sections)
    outputs = [f.feed(chunk) for chunk in chunks]
    tail = f.flush()
    return outputs, "".join(outputs) + tail, f


class CitationFilterTests(SimpleTestCase):
    def test_unretrieved_citation_never_streamed(self):
        outputs, full, f = run(["Yes [5.13.3.4] and [9.", "9.9] ok"])
        self.assertEqual(full, "Yes [5.13.3.4] and  ok")
        self.assertEqual(f.cited, ["5.13.3.4"])
        self.assertFalse(any("[9.9.9]" in o or "9.9.9" in o for o in outputs))
        self.assertEqual(f.text, full)

    def test_citation_marker_split_across_deltas(self):
        f = CitationFilter(SECTIONS)
        self.assertEqual(f.feed("[5.13."), "")
        self.assertEqual(f.feed("3.4]"), "[5.13.3.4]")

    def test_split_one_character_at_a_time(self):
        _, full, f = run(list("see [5.13.3.5] now"))
        self.assertEqual(full, "see [5.13.3.5] now")
        self.assertEqual(f.cited, ["5.13.3.5"])

    def test_unclosed_bracket_flushed(self):
        f = CitationFilter(SECTIONS)
        self.assertEqual(f.feed("see [note"), "see ")
        self.assertEqual(f.flush(), "[note")
        self.assertEqual(f.text, "see [note")
        f2 = CitationFilter(SECTIONS)
        long = "[" + "x" * 450
        self.assertEqual(f2.feed(long) + f2.flush(), long)

    def test_newline_releases_held_bracket(self):
        _, full, _ = run(["a [b\nc ", "d]"])
        self.assertEqual(full, "a [b\nc d]")

    def test_non_marker_brackets_untouched(self):
        outputs, full, f = run(["[sic] and [1]"])
        self.assertEqual(full, "[sic] and [1]")
        self.assertEqual(f.cited, [])

    def test_nested_open_bracket_keeps_leading_text(self):
        _, full, f = run(["[see [5.13.3.4]"])
        self.assertEqual(full, "[see [5.13.3.4]")
        self.assertEqual(f.cited, ["5.13.3.4"])

    def test_citation_group_partially_valid(self):
        _, full, f = run(["[5.13.3.4, 9.9.9]"])
        self.assertEqual((full, f.cited), ("[5.13.3.4]", ["5.13.3.4"]))
        _, full, f = run(["[5.13.3.4; 5.13.3.5]"])
        self.assertEqual((full, f.cited), ("[5.13.3.4] [5.13.3.5]", ["5.13.3.4", "5.13.3.5"]))
        _, full, f = run(["[5.13.3.4 and 5.13.4.1]"])
        self.assertEqual((full, f.cited), ("[5.13.3.4]", ["5.13.3.4"]))

    def test_long_citation_group_validated(self):
        _, full, f = run(["[5.13.3.4, 5.13.3.5, 9.9.9, 9.9.8, 9.9.7]"])
        self.assertEqual(full, "[5.13.3.4] [5.13.3.5]")
        self.assertEqual(f.cited, ["5.13.3.4", "5.13.3.5"])
        _, full, f = run(["[Section 5.13.3.4 and Section 5.13.4.1]"])
        self.assertEqual((full, f.cited), ("[5.13.3.4]", ["5.13.3.4"]))

    def test_overlong_bracket_strips_unretrieved_numbers(self):
        text = "[see 9.9.9 and lending-policy " + "word " * 60 + "5.13.3.5 and 8.8.8]"
        self.assertGreater(len(text), 300)
        for pieces in ([text], [text[i:i + 7] for i in range(0, len(text), 7)], list(text)):
            outputs, full, f = run(pieces)
            with self.subTest(pieces=len(pieces)):
                self.assertFalse(any("9.9.9" in o or "8.8.8" in o for o in outputs), outputs)
                self.assertNotIn("9.9.9", full)
                self.assertNotIn("8.8.8", full)
                self.assertNotIn("lending-policy", full)
                self.assertIn("5.13.3.5", full)  # a retrieved number is kept
                self.assertTrue(full.endswith("]"))

    def test_unclosed_section_bracket_at_end_of_stream_stripped(self):
        _, full, _ = run(["end [9.9.9"])
        self.assertEqual(full, "end [")
        _, full, _ = run(["end [see 5.13.3.4 and 9.9"])
        self.assertIn("5.13.3.4", full)
        self.assertNotIn("9.9", full)

    def test_newline_released_bracket_stripped(self):
        _, full, _ = run(["a [9.9.9\nlater 5.13.3.4]"])
        self.assertNotIn("9.9.9", full)
        self.assertIn("later 5.13.3.4]", full)

    def test_displaced_bracket_stripped(self):
        _, full, f = run(["[see 9.9.9 [5.13.3.4]"])
        self.assertNotIn("9.9.9", full)
        self.assertEqual(f.cited, ["5.13.3.4"])
        self.assertIn("[5.13.3.4]", full)

    def test_full_width_brackets_filtered(self):
        _, full, _ = run(["a \uff3b9.9.9\uff3d b"])
        self.assertEqual(full, "a  b")
        _, full, f = run(["a \uff3b5.13.3.4\uff3d b"])
        self.assertEqual((full, f.cited), ("a [5.13.3.4] b", ["5.13.3.4"]))

    def test_strip_mode_tail_is_bounded(self):
        f = CitationFilter(SECTIONS)
        out = f.feed("[" + "a" * 20 + "9" * 5000)
        self.assertLessEqual(len(f._tail), 64)
        out += f.feed("9" * 5000)
        self.assertLessEqual(len(f._tail), 64)
        out += f.feed("]")
        self.assertEqual(len(out) + len(f.flush()), 1 + 20 + 10000 + 1)

    def test_citation_group_all_invalid_removed(self):
        _, full, f = run(["a [9.9.9, 8.8] b"])
        self.assertEqual((full, f.cited), ("a  b", []))

    def test_section_word_prefix(self):
        _, full, _ = run(["[Section 9.9.9]"])
        self.assertEqual(full, "")
        _, full, f = run(["[Sec. 5.13.3.4] [§5.13.3.4] [section 5.13.3.5]"])
        self.assertEqual(full, "[5.13.3.4] [5.13.3.4] [5.13.3.5]")
        self.assertEqual(f.cited, ["5.13.3.4", "5.13.3.5"])

    def test_cited_deduped_in_first_seen_order(self):
        _, _, f = run(["[5.13.3.5] [5.13.3.4] [5.13.3.5]"])
        self.assertEqual(f.cited, ["5.13.3.5", "5.13.3.4"])

    def test_slug_marker(self):
        sections = {"lending-policy": {"title": "Lending", "text": "t"}}
        _, full, f = run(["[lending-policy] [overdue-fines]"], sections)
        self.assertEqual(full, "[lending-policy] ")
        self.assertEqual(f.cited, ["lending-policy"])

    def test_live_sections_reference(self):
        sections = {}
        f = CitationFilter(sections)
        self.assertEqual(f.feed("[5.13.3.4]"), "")
        sections[RANGE] = {"title": "t", "text": "x"}
        self.assertEqual(f.feed("[5.13.3.4]"), "[5.13.3.4]")

    def test_text_accumulates_emitted_only(self):
        _, full, f = run(["Hello [9.9.9] world"])
        self.assertEqual(f.text, "Hello  world")


class ResolveTests(SimpleTestCase):
    def test_resolve_marker(self):
        sections = {RANGE: {}, "lending-policy": {}, "5.13": {}}
        for marker in ("5.13.3.4", "5.13.3.5", "5.13.3.4-5.13.3.6", RANGE, "lending-policy", "5.13"):
            with self.subTest(marker=marker):
                self.assertIsNotNone(resolve_marker(marker, sections))
        for marker in ("5.13.3.7", "5.13.4", "overdue-fines", "5.13.3", "", "abc",
                       "5.13.3.5.99", "5.13.3.4.0", "5.13.3.4.1"):
            with self.subTest(marker=marker):
                self.assertIsNone(resolve_marker(marker, sections))
        self.assertEqual(resolve_marker("5.13.3.5", sections), RANGE)
        self.assertEqual(resolve_marker("5.13.3.4-5.13.3.6", sections), RANGE)

    def test_citation_items_from_sections(self):
        items = citation_items(["5.13.3.4"], SECTIONS)
        self.assertEqual(items, [{"section": "5.13.3.4", "title": "LRC Rules — Food", "text": "stored policy text"}])
        self.assertEqual(citation_items(["9.9.9"], SECTIONS), [])


class CleanTests(SimpleTestCase):
    def test_reason_trimmed_and_cleaned(self):
        reason = clean_reason("a\x00b‮  c\n\td" + "x" * 500)
        self.assertLessEqual(len(reason), 120)
        self.assertNotIn("\x00", reason)
        self.assertNotIn("‮", reason)
        self.assertTrue(reason.startswith("ab c d"))
        self.assertEqual(clean_reason(None), "")
        self.assertEqual(clean_show_books([{"id": 1, "reason": None}], {1}), [{"id": 1, "reason": ""}])

    def test_show_books_drops_unknown_id(self):
        self.assertEqual(clean_show_books([{"id": 1, "reason": "r"}, {"id": 99, "reason": "x"}], {1}),
                         [{"id": 1, "reason": "r"}])

    def test_show_books_caps_five_and_dedupes(self):
        items = [{"id": i} for i in (1, 2, 2, 3, 4, 5, 6, 7)]
        result = clean_show_books(items, set(range(1, 8)))
        self.assertEqual([r["id"] for r in result], [1, 2, 3, 4, 5])
        invalid_first = [{"id": 99}] + items
        self.assertEqual([r["id"] for r in clean_show_books(invalid_first, set(range(1, 8)))], [1, 2, 3, 4, 5])

    def test_show_books_non_int_ids_dropped(self):
        items = [{"id": "abc"}, {"id": None}, {"id": True}, {"id": 3.7}, "text", None, {"id": [3]}]
        self.assertEqual(clean_show_books(items, {1, 3}), [{"id": 3, "reason": ""}])
        self.assertEqual(clean_show_books(items[:3], {1, 3}), [])

    def test_show_books_ignores_extra_keys_and_non_lists(self):
        self.assertEqual(clean_show_books([{"id": 1, "title": "FAKE"}], {1}), [{"id": 1, "reason": ""}])
        self.assertEqual(clean_show_books("nope", {1}), [])

    def test_cover_url_scheme(self):
        for bad in ("javascript:alert(1)", "data:image/svg+xml,<svg/>", "//evil", "ftp://x",
                    "https://x/" + "a" * 2040, "", None, "https://"):
            with self.subTest(url=str(bad)[:20]):
                self.assertIsNone(safe_cover_url(bad))
        good = "https://xyz.supabase.co/storage/v1/object/public/covers/a.jpg"
        self.assertEqual(safe_cover_url(good), good)
        self.assertEqual(safe_cover_url("http://example.com/a.png"), "http://example.com/a.png")


class CardTests(RecommenderFixtures, TestCase):
    def test_show_books_drops_book_archived_mid_turn(self):
        a = self.make_book("610.1 A", "Alpha", "A")
        b = self.make_book("610.2 B", "Beta", "B")
        shown = [{"id": a.pk, "reason": "r"}, {"id": b.pk, "reason": "r"}]
        self.assertEqual([c["id"] for c in build_cards(shown)], [a.pk, b.pk])
        Books.objects.filter(pk=a.pk).update(is_archived=True)
        self.assertEqual([c["id"] for c in build_cards(shown)], [b.pk])
        BookCopy.objects.filter(book=b).update(condition=ConditionChoices.LOST)
        self.assertEqual(build_cards(shown), [])

    def test_books_event_fields_from_db(self):
        book = self.make_book("610.1 A", "Real Title", "Real Author", description="secret desc",
                              cover_url="https://x.supabase.co/c.jpg")
        cards = build_cards([{"id": book.pk, "reason": "r", "title": "FAKE"}])
        self.assertEqual(len(cards), 1)
        self.assertEqual(set(cards[0]), {"id", "title", "author", "item_type", "cover_url", "status", "reason"})
        self.assertEqual(cards[0]["title"], "Real Title")
        self.assertEqual(cards[0]["cover_url"], "https://x.supabase.co/c.jpg")
        self.assertEqual(cards[0]["status"]["state"], "available")
        self.assertNotIn("secret desc", str(cards))

    def test_card_cover_url_sanitised(self):
        book = self.make_book("610.1 A", "T", "A", cover_url="javascript:alert(1)")
        self.assertIsNone(build_cards([{"id": book.pk, "reason": ""}])[0]["cover_url"])

    def test_cards_keep_shown_order_and_empty(self):
        a = self.make_book("610.1 A", "Alpha", "A")
        b = self.make_book("610.2 B", "Beta", "B")
        cards = build_cards([{"id": b.pk, "reason": "1"}, {"id": a.pk, "reason": "2"}])
        self.assertEqual([(c["id"], c["reason"]) for c in cards], [(b.pk, "1"), (a.pk, "2")])
        self.assertEqual(build_cards([]), [])
