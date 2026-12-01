"""Grounding: what the model says is checked against what the server retrieved before it reaches the screen.

CitationFilter removes citation markers for policy sections that were not retrieved this turn;
clean_show_books / build_cards turn the model's book picks into cards built only from database rows.
"""
import re
import unicodedata
from urllib.parse import urlsplit

from library.copies import HIDDEN, title_status
from library.models import Books

MAX_CARDS = 5
MAX_REASON = 120
MAX_HOLD = 40
MAX_URL = 2048

PART_RE = re.compile(r"^(\d+(?:\.\d+)+(?:\s*[–-]\s*\d+(?:\.\d+)+)?|[a-z]+(?:-[a-z]+)+)$")
_GROUP_HINT = re.compile(r"\d+\.\d+|[a-z]+(?:-[a-z]+)+")
_SPLIT = re.compile(r"\s*(?:,|;|\s+and\s+)\s*")
_PREFIX = re.compile(r"^(?:section|sec\.?|§)\s*", re.IGNORECASE)
_DOTTED = re.compile(r"^\d+(?:\.\d+)*$")
_RANGE_DASH = re.compile(r"\s*[–-]\s*")


def _normalise(marker):
    marker = marker.strip()
    # Hyphens are part of slugs; only a numeric marker's hyphen is a range dash.
    return _RANGE_DASH.sub("–", marker) if marker[:1].isdigit() else marker


def _tuple(number):
    return tuple(int(p) for p in number.split("."))


def resolve_marker(marker, sections):
    """The retrieved section key this marker maps to, or None if it was not retrieved this turn."""
    marker = _normalise(marker)
    if not marker:
        return None
    keys = {_normalise(key): key for key in sections}
    if marker in keys:
        return keys[marker]
    if _DOTTED.match(marker):
        number = _tuple(marker)
        for normalised, key in keys.items():
            low, dash, high = normalised.partition("–")
            if dash and _DOTTED.match(low) and _DOTTED.match(high) and _tuple(low) <= number <= _tuple(high):
                return key
    return None


class CitationFilter:
    """Streams text through, holding back any ``[...]`` until it can be validated whole."""

    def __init__(self, sections):
        self.sections = sections  # live reference: tools fill it during the turn
        self.cited = []
        self.text = ""
        self._held = ""

    def feed(self, delta):
        data, self._held = self._held + delta, ""
        out = []
        while data:
            start = data.find("[")
            if start == -1:
                out.append(data)
                break
            out.append(data[:start])
            data = data[start:]
            end, newline = data.find("]"), data.find("\n")
            closed = end != -1 and end < MAX_HOLD and (newline == -1 or newline > end)
            if closed and "[" not in data[1:end]:
                out.append(self._rewrite(data[1:end], data[:end + 1]))
                data = data[end + 1:]
            elif closed or newline != -1 or len(data) >= MAX_HOLD:
                out.append("[")  # not a bracket we can hold any longer: plain text, rescan the rest
                data = data[1:]
            else:
                self._held = data
                break
        emitted = "".join(out)
        self.text += emitted
        return emitted

    def flush(self):
        held, self._held = self._held, ""
        self.text += held
        return held

    def _rewrite(self, content, original):
        if not _GROUP_HINT.search(content):
            return original
        valid = []
        for part in _SPLIT.split(content):
            part = _PREFIX.sub("", part.strip()).strip()
            if PART_RE.match(part) and resolve_marker(part, self.sections) is not None:
                valid.append(part)
                if part not in self.cited:
                    self.cited.append(part)
        return " ".join(f"[{part}]" for part in valid)


def citation_items(cited, sections):
    """Citation entries built from the retrieved chunks, never from model text."""
    items = []
    for marker in cited:
        key = resolve_marker(marker, sections)
        if key is not None:
            chunk = sections[key]
            items.append({"section": marker, "title": chunk.get("title", ""), "text": chunk.get("text", "")})
    return items


def clean_reason(value):
    text = "".join(c for c in str(value) if unicodedata.category(c) not in ("Cc", "Cf") or c in "\t\n\r ")
    return " ".join(text.split())[:MAX_REASON]


def clean_show_books(items, candidate_ids):
    """Up to 5 distinct picks whose ids Libby actually retrieved; reasons cleaned, other keys ignored."""
    if not isinstance(items, list):
        return []
    result, seen = [], set()
    for item in items:
        if not isinstance(item, dict) or isinstance(item.get("id"), bool):
            continue
        try:
            book_id = int(item["id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if book_id not in candidate_ids or book_id in seen:
            continue
        seen.add(book_id)
        result.append({"id": book_id, "reason": clean_reason(item.get("reason", ""))})
        if len(result) == MAX_CARDS:
            break
    return result


def safe_cover_url(url):
    if not isinstance(url, str) or len(url) > MAX_URL:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return url if parts.scheme in ("https", "http") and parts.netloc else None


def build_cards(shown):
    """Cards for the final book picks, re-read from the database so nothing hidden or archived slips through."""
    ids = [item["id"] for item in shown]
    books = {b.pk: b for b in Books.objects.filter(pk__in=ids, is_archived=False)}
    statuses = title_status(list(books))
    cards = []
    for item in shown:
        book = books.get(item["id"])
        if book is None or statuses[book.pk]["state"] == HIDDEN:
            continue
        cards.append({
            "id": book.pk, "title": book.title, "author": book.author, "item_type": book.item_type,
            "cover_url": safe_cover_url(book.cover_url), "status": statuses[book.pk], "reason": item["reason"],
        })
    return cards
