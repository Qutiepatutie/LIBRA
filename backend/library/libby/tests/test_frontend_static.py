import re

from django.conf import settings
from django.test import SimpleTestCase

SINKS = re.compile(r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|eval\(")


class FrontendStaticTests(SimpleTestCase):
    """SEC-32: model, book and citation text is only ever rendered as React text children."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = settings.BASE_DIR.parent / "frontend" / "src"

    def libby_files(self):
        self.assertTrue(self.src.is_dir(), f"frontend sources not found at {self.src}")  # fail, never skip
        files = [p for p in (self.src / "components" / "libby").rglob("*") if p.is_file()]
        files.append(self.src / "api" / "libby.js")
        return files

    def test_no_raw_html_sinks_in_libby_frontend(self):
        files = self.libby_files()
        self.assertGreaterEqual(len(files), 5)
        for path in files:
            with self.subTest(file=path.name):
                self.assertTrue(path.is_file(), path)
                self.assertIsNone(SINKS.search(path.read_text(encoding="utf-8")), path)

    def test_book_cover_has_no_referrer(self):
        card = (self.src / "components" / "libby" / "BookCard.jsx").read_text(encoding="utf-8")
        self.assertIn('referrerPolicy="no-referrer"', card)

    def test_scanner_would_catch_a_sink(self):
        for sample in ("<div dangerouslySetInnerHTML={{__html: x}} />", "el.innerHTML = x", "eval(code)",
                       "n.insertAdjacentHTML('beforeend', x)", "n.outerHTML = x"):
            with self.subTest(sample=sample):
                self.assertIsNotNone(SINKS.search(sample))
