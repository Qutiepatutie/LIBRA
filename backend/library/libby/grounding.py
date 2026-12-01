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
MAX_HOLD = 200
MAX_URL = 2048
MAX_TAIL = 64  # longest partial token held back between deltas; real section numbers are far shorter

PART_RE = re.compile(r"^(\d+(?:\.\d+)+(?:\s*[–-]\s*\d+(?:\.\d+)+)?|[a-z]+(?:-[a-z]+)+)$")
_GROUP_HINT = re.compile(r"\d+\.\d+|[a-z]+(?:-[a-z]+)+")
_SPLIT = re.compile(r"\s*(?:,|;|\s+and\s+)\s*")
_PREFIX = re.compile(r"^(?:section|sec\.?|§)\s*", re.IGNORECASE)
_DOTTED = re.compile(r"^\d+(?:\.\d+)*$")
_RANGE_DASH = re.compile(r"\s*[–-]\s*")
_TOKEN = re.compile(r"\d+(?:\.\d+)+(?:\s*[–-]\s*\d+(?:\.\d+)+)?|[a-z]+(?:-[a-z]+)+")
_TOKEN_TAIL = re.compile(r"[0-9A-Za-z.\-–]+$")
_BRACKETS = str.maketrans({"［": "[", "］": "]", "【": "[", "】": "]",
                           "〔": "[", "〕": "]"})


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
            if dash and _DOTTED.match(low) and _DOTTED.match(high):
                lo, hi = _tuple(low), _tuple(high)
                # same depth as the range ends: 5.13.3.5.99 is not a section of 5.13.3.4-5.13.3.6
                if len(lo) == len(hi) == len(number) and lo <= number <= hi:
                    return key
    return None


class CitationFilter:
    """Streams text through, holding back any ``[...]`` until it can be validated whole.

    A bracket that cannot be parsed as a citation group (too long, unclosed, displaced by another
    ``[``, cut by a newline) is never emitted raw: every section number or slug in it that was not
    retrieved this turn is removed (fail closed).
    """

    def __init__(self, sections):
        self.sections = sections  # live reference: tools fill it during the turn
        self.cited = []
        self.text = ""
        self._held = ""
        self._stripping = False  # inside an over-long bracket: sanitise until its ] or a newline
        self._tail = ""  # possibly incomplete token at the end of the last sanitised piece

    def feed(self, delta):
        data, self._held = self._held + delta.translate(_BRACKETS), ""
        out = []
        while data:
            if self._stripping:
                data = self._strip_step(data, out)
                continue
            start = data.find("[")
            if start == -1:
                out.append(data)
                break
            out.append(data[:start])
            data = data[start:]
            end, newline, inner = data.find("]"), data.find("\n"), data.find("[", 1)
            if inner != -1 and (end == -1 or inner < end):
                out.append(self._sanitise(data[:inner]))  # displaced by a second [
                data = data[inner:]
            elif end != -1 and end < MAX_HOLD and (newline == -1 or newline > end):
                out.append(self._rewrite(data[1:end], data[:end + 1]))
                data = data[end + 1:]
            elif newline != -1 and newline < MAX_HOLD and (end == -1 or newline < end):
                out.append(self._sanitise(data[:newline + 1]))
                data = data[newline + 1:]
            elif len(data) >= MAX_HOLD:
                self._stripping = True
            else:
                self._held = data
                break
        emitted = "".join(out)
        self.text += emitted
        return emitted

    def flush(self):
        held, self._held = self._held, ""
        tail, self._tail, self._stripping = self._tail, "", False
        emitted = self._sanitise(held) + self._sanitise(tail)
        self.text += emitted
        return emitted

    def _sanitise(self, text):
        """Remove every section number or slug in ``text`` that was not retrieved this turn."""
        return _TOKEN.sub(lambda m: m.group(0) if resolve_marker(m.group(0), self.sections) else "", text)

    def _strip_step(self, data, out):
        """Consume sanitised text up to the bracket's end; hold a trailing partial token between deltas."""
        stops = [i for i in (data.find("]"), data.find("\n")) if i != -1]
        if stops:
            stop = min(stops)
            out.append(self._sanitise(self._tail + data[:stop]) + data[stop])
            self._tail, self._stripping = "", False
            return data[stop + 1:]
        text = self._tail + data
        match = _TOKEN_TAIL.search(text)
        cut = min(match.start(), len(text)) if match else len(text)
        cut = max(cut, len(text) - MAX_TAIL)  # a run this long is not a section number: bound the buffer
        out.append(self._sanitise(text[:cut]))
        self._tail = text[cut:]
        return ""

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
    if value is None:
        return ""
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
    books = {b.pk: b for b in Books.objects.filter(pk__in=ids, is_archived=False).defer("embedding")}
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
