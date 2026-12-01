from django.test import SimpleTestCase

from library.libby.grounding import clean_reason
from library.libby.text import clean_text

NUL, BEL, ESC, TAB, LF, CR = (chr(c) for c in (0, 7, 27, 9, 10, 13))
SURROGATE = chr(0xD800)
RLO, ZWSP = chr(0x202E), chr(0x200B)


class CleanTextTests(SimpleTestCase):
    def test_removes_control_characters_and_surrogates(self):
        self.assertEqual(clean_text("a" + NUL + "b" + BEL + "c" + ESC + "d" + SURROGATE + "e"), "abcde")

    def test_keeps_tab_and_newlines_by_default(self):
        self.assertEqual(clean_text("a" + TAB + "b" + LF + "c" + CR + "d"), "a" + TAB + "b" + LF + "c" + CR + "d")

    def test_newlines_can_become_spaces(self):
        self.assertEqual(clean_text("a" + TAB + "b" + LF + "c" + CR + "d", newlines="space"), "a b c d")

    def test_format_characters_only_dropped_on_request(self):
        text = "x" + RLO + "y" + ZWSP + "z"
        self.assertEqual(clean_text(text), text)
        self.assertEqual(clean_text(text, drop_format=True), "xyz")

    def test_keeps_ordinary_unicode(self):
        text = "Pilipinas " + chr(0x65E5) + chr(0x672C) + " caf" + chr(0xE9) + " " + chr(0x1F4DA)
        self.assertEqual(clean_text(text), text)

    def test_clean_reason_uses_the_shared_cleaner(self):
        self.assertEqual(clean_reason("a" + NUL + "b" + RLO + " " + LF + " c"), "ab c")
        self.assertEqual(clean_reason(None), "")
