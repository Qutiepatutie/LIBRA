import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from library.libby import config
from library.libby.books import search_books
from library.libby.policies import search_policies

EVAL_DIR = Path(__file__).resolve().parents[2] / "libby" / "eval"
TOP_K = 5
GOOD_STATES = ("available", "room_use")
CSV_COLUMNS = ["id", "request", "rank", "book_id", "title", "state", "relevant"]


def _load(name):
    return json.loads((EVAL_DIR / name).read_text(encoding="utf-8"))


def _cell(value):
    """Stop a spreadsheet reading a title or request as a formula."""
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


class Command(BaseCommand):
    help = "Manual evaluation with the real OpenAI key: 'policies' (retrieval pass/fail) or 'books' (CSV for the team)."

    def add_arguments(self, parser):
        parser.add_argument("target", choices=["policies", "books"])
        parser.add_argument("--out", help="CSV path (books only).")

    def handle(self, *args, **options):
        if not config.get_config().openai_api_key:
            raise CommandError("libby_eval failed: OPENAI_API_KEY is not set")
        if options["target"] == "policies":
            return self._policies()
        if not options["out"]:
            raise CommandError("libby_eval books needs --out <csv path>")
        self._books(options["out"])

    def _policies(self):
        passed = answerable = 0
        for item in _load("policy_questions.json"):
            rows, _ = search_policies(item["question"], k=TOP_K)
            sections = [row["section"] for row in rows]
            if item["answerable"]:
                answerable += 1
                ok = any(section in sections for section in item["expected_sections"])
                passed += ok
                self.stdout.write(f"{'PASS' if ok else 'FAIL'} {item['id']} {','.join(sections) or '-'}")
            else:
                self.stdout.write(f"REVIEW {item['id']} {sections[0] if sections else '-'}")
        self.stdout.write(f"passed={passed}/{answerable}")
        if passed < answerable:
            raise CommandError(f"{answerable - passed} answerable question(s) did not retrieve an expected section")

    def _books(self, out_path):
        total = good = 0
        with open(out_path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_COLUMNS)
            for item in _load("book_requests.json"):
                rows, _ = search_books(item["request"])
                for rank, row in enumerate(rows[:TOP_K], start=1):
                    state = row["status"]["state"]
                    total += 1
                    good += state in GOOD_STATES
                    writer.writerow([item["id"], _cell(item["request"]), rank, row["id"], _cell(row["title"]), state, ""])
        self.stdout.write(f"available_share={good / total if total else 0:.2f}")
