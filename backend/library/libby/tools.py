"""The six read-only tools Libby may call.

The caller's profile is closed over by ``build_tools``; no tool schema or function takes a user,
id_number or email. Tool output is JSON wrapped in a delimiter tag in which every ``<`` and ``>``
inside the data has been replaced, so retrieved text can never close its own tag.
"""
import json
import time
from dataclasses import dataclass, field

from django.db.models import F, Q
from django.utils import timezone

from library.models import BorrowRecords, LoanFine, StatusChoices
from library.user_analytics import OPEN_STATUSES, library_timezone

from . import books as book_search
from .text import clean_text
from . import grounding, llm, policies

TOOL_NAMES = ("search_policies", "search_books", "find_similar_books", "get_book_status", "get_my_loans",
              "show_books")

MAX_TEXT_ARG = 300
MAX_EMBED_WAIT = 10.0
INVALID = '{"error": "invalid_arguments"}'
UNKNOWN = '{"error": "unknown_tool"}'
TIMEOUT = '{"error": "timeout"}'
UNAVAILABLE = '{"error": "unavailable"}'


def _tool(name, description, properties):
    return {
        "type": "function", "name": name, "description": description, "strict": True,
        "parameters": {"type": "object", "properties": properties, "required": list(properties),
                       "additionalProperties": False},
    }


_TEXT = {"type": "string", "maxLength": MAX_TEXT_ARG}

SCHEMAS = [
    _tool("search_policies",
          "Look up Learning Resource Center rules: borrowing limits, loan periods, fines, conduct, services. "
          "Use it before answering any question about library rules, and cite the section numbers you used.",
          {"query": {**_TEXT, "description": "The rule question, in English."}}),
    _tool("search_books",
          "Search the catalog for books by topic, title or author. Returns candidates with availability. "
          "Set include_theses true only when the student asks about research or theses.",
          {"query": {**_TEXT, "description": "Topic, title or author."},
           "include_theses": {"type": "boolean", "description": "Include student theses (room use only)."}}),
    _tool("find_similar_books",
          "Find books similar to a title the student names.",
          {"title": {**_TEXT, "description": "The title the student mentioned."}}),
    _tool("get_book_status",
          "Check whether a specific title is available, with the date it is due back when all copies are out.",
          {"title": {**_TEXT, "description": "The title to check."}}),
    _tool("get_my_loans",
          "The signed-in student's own current loans, requests and unpaid fines. Takes no arguments.",
          {}),
    _tool("show_books",
          "The only way to show book cards to the student. Pass up to 5 books from the candidates you retrieved "
          "that fit the request, each with a short reason. Do not call it when no candidate is related. "
          "Books not returned by a search tool this turn are ignored.",
          {"books": {"type": "array", "maxItems": 5, "items": {
              "type": "object",
              "properties": {"id": {"type": "integer"}, "reason": {"type": "string", "maxLength": 120}},
              "required": ["id", "reason"], "additionalProperties": False}}}),
]
_SCHEMA_BY_NAME = {s["name"]: s for s in SCHEMAS}


@dataclass
class TurnState:
    candidate_ids: set = field(default_factory=set)
    sections: dict = field(default_factory=dict)
    shown: list = field(default_factory=list)
    excluded_ids: set = field(default_factory=set)  # never carded this turn (the title a similar-books search was about)
    embed_tokens: int = 0
    records: list = field(default_factory=list)


def wrap_rows(tag, data):
    """JSON in a delimiter tag; every < and > in the data is replaced so it cannot close or fake a tag."""
    body = json.dumps(data, ensure_ascii=False, default=str).replace("<", "‹").replace(">", "›")
    return f"<{tag}>{body}</{tag}>"


def _validate(name, raw):
    """Parse and check top-level arguments against the tool's schema subset; None when invalid."""
    try:
        args = json.loads(raw)
    except (ValueError, RecursionError, TypeError):
        return None
    if not isinstance(args, dict):
        return None
    properties = _SCHEMA_BY_NAME[name]["parameters"]["properties"]
    if set(args) != set(properties):  # all properties are required; no extras
        return None
    clean = {}
    for key, spec in properties.items():
        value, kind = args[key], spec["type"]
        if kind == "string":
            if not isinstance(value, str) or len(value) > spec.get("maxLength", MAX_TEXT_ARG):
                return None
            value = clean_text(value, newlines="space")
            if not value.strip():
                return None
        elif kind == "boolean":
            if not isinstance(value, bool):
                return None
        elif kind == "integer":
            if not isinstance(value, int) or isinstance(value, bool):
                return None
        elif kind == "array":
            if not isinstance(value, list):  # items are cleaned by grounding.clean_show_books
                return None
        clean[key] = value
    return clean


def _money(value):
    return f"{value:.2f}"


def _iso(value):
    if value is None:
        return None
    if hasattr(value, "tzinfo") and timezone.is_aware(value):
        value = timezone.localtime(value, library_timezone())
    return (value.date() if hasattr(value, "date") else value).isoformat()


def _my_loans(profile, today):
    unpaid = Q(fine__amount_assessed__gt=F("fine__amount_paid"))
    rows = (BorrowRecords.objects.filter(user=profile)
            .filter(Q(status__in=(StatusChoices.PENDING, *OPEN_STATUSES))
                    | (Q(status__in=(StatusChoices.RETURNED, StatusChoices.COMPLETED)) & unpaid))
            .select_related("copy__book").defer("copy__book__embedding"))
    loans = []
    for loan in rows:
        overdue = 0
        if loan.status in OPEN_STATUSES and loan.due_date:
            overdue = max(0, (today - loan.due_date).days)
        loans.append({"title": loan.copy.book.title, "status": loan.status, "borrow_date": _iso(loan.borrow_date),
                      "due_date": _iso(loan.due_date), "days_overdue": overdue})
    loans.sort(key=lambda l: (l["due_date"] is None, l["due_date"] or "", l["title"]))
    fines = (LoanFine.objects.filter(loan__user=profile)
             .filter(Q(amount_assessed__gt=F("amount_paid")) | Q(loan__status__in=OPEN_STATUSES))
             .select_related("loan__copy__book").defer("loan__copy__book__embedding").order_by("loan__due_date", "id"))
    return {
        "loans": loans,
        "fines": [{"title": f.loan.copy.book.title, "assessed": _money(f.amount_assessed),
                   "paid": _money(f.amount_paid), "balance": _money(f.amount_assessed - f.amount_paid)}
                  for f in fines],
    }


class Toolbox:
    def __init__(self, handlers, state):
        self.schemas = SCHEMAS
        self.state = state
        self._handlers = handlers

    def dispatch(self, name, arguments):
        handler = self._handlers.get(name)
        if handler is None:
            return UNKNOWN
        args = _validate(name, arguments) if name != "show_books" else self._validate_show(arguments)
        if args is None:
            # Recorded so an argument error is not mistaken for "no results"; the input itself is never logged.
            self.state.records.append({"name": name, "args": {}, "refs": {"error": "invalid_arguments"}, "ms": 0})
            return INVALID
        started = time.monotonic()
        output, log_args, refs = handler(args)
        self.state.records.append({"name": name, "args": log_args, "refs": refs,
                                   "ms": int((time.monotonic() - started) * 1000)})
        return output

    @staticmethod
    def _validate_show(raw):
        try:
            args = json.loads(raw)
        except (ValueError, RecursionError, TypeError):
            return None
        if not isinstance(args, dict) or set(args) != {"books"} or not isinstance(args["books"], list):
            return None
        return args


def build_tools(profile, role, today, deadline=None, clock=time.monotonic):
    """Tools for one turn, bound to ``profile``. Embedding calls get at most half the time left.

    ``role`` is accepted for symmetry with the agent; the view's role allowlist is what gates access.
    """
    state = TurnState()

    def embed_budget():
        if deadline is None:
            return MAX_EMBED_WAIT
        return min(MAX_EMBED_WAIT, (deadline - clock()) / 2)

    def add_books(ids):
        state.candidate_ids.update(ids)

    def search_policies(args):
        budget = embed_budget()
        if budget <= 0:
            return TIMEOUT, args, {"sections": [], "error": "timeout"}
        try:
            chunks, tokens = policies.search_policies(args["query"], embed_timeout=budget)
        except llm.LLMError:
            return UNAVAILABLE, args, {"sections": [], "error": "unavailable"}
        state.embed_tokens += tokens
        out = []
        for chunk in chunks:
            item = {"section": chunk["section"], "title": chunk["title"], "text": chunk["text"]}
            state.sections[chunk["section"]] = item
            out.append(item)
        return wrap_rows("policy_text", out), args, {"sections": [c["section"] for c in out]}

    def search_books(args):
        rows, tokens = book_search.search_books(args["query"], args["include_theses"], embed_timeout=embed_budget())
        state.embed_tokens += tokens
        ids = [r["id"] for r in rows]
        add_books(ids)
        return wrap_rows("catalog_rows", rows), args, {"ids": ids}

    def find_similar_books(args):
        result = book_search.find_similar_books(args["title"])
        ids = [r["id"] for r in result["candidates"]]
        if result["matched"]:
            ids.append(result["matched"]["id"])
            # The book the student named, and its other records, are not "similar to" themselves.
            state.excluded_ids |= book_search.same_work_ids(result["matched"]["id"])
        add_books(ids)
        return wrap_rows("catalog_rows", result), args, {"ids": ids}

    def get_book_status(args):
        rows = book_search.status_matches(args["title"])
        ids = [r["id"] for r in rows]
        add_books(ids)
        return wrap_rows("catalog_rows", rows), args, {"ids": ids}

    def get_my_loans(args):
        data = _my_loans(profile, today)
        return wrap_rows("my_loans", data), {}, {"loans": len(data["loans"]), "fines": len(data["fines"])}

    def show_books(args):
        state.shown = grounding.clean_show_books(args["books"], state.candidate_ids - state.excluded_ids)
        ids = [b["id"] for b in state.shown]
        return json.dumps({"shown": ids}), {"books": ids}, {"shown": ids}

    handlers = {"search_policies": search_policies, "search_books": search_books,
                "find_similar_books": find_similar_books, "get_book_status": get_book_status,
                "get_my_loans": get_my_loans, "show_books": show_books}
    assert tuple(handlers) == TOOL_NAMES
    return Toolbox(handlers, state)
