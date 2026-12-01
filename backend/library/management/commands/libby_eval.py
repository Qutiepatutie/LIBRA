import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from library.libby import config
from library.libby.books import find_similar_books, search_books
from library.libby.policies import search_policies

EVAL_DIR = Path(__file__).resolve().parents[2] / "libby" / "eval"
TOP_K = 5
GOOD_STATES = ("available", "room_use")
CSV_COLUMNS = ["id", "request", "rank", "book_id", "title", "state", "relevant"]
YES = ("y", "yes", "1", "true")
NO = ("n", "no", "0", "false")


def _load(name):
    return json.loads((EVAL_DIR / name).read_text(encoding="utf-8"))


def _cell(value):
    """Stop a spreadsheet reading a title or request as a formula."""
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


class Command(BaseCommand):
    help = (
        "Manual evaluation with the real OpenAI key: 'policies' (retrieval pass/fail) or 'books' "
        "(--out writes the CSV for the team, --score reads it back and prints precision@5)."
    )

    def add_arguments(self, parser):
        parser.add_argument("target", choices=["policies", "books"])
        parser.add_argument("--out", help="books: write the CSV for judging to this path.")
        parser.add_argument("--score", help="books: score a CSV the team has filled in (needs no API key).")

    def handle(self, *args, **options):
        if options["target"] == "books" and options["score"]:
            if options["out"]:
                raise CommandError("Use either --out or --score, not both.")
            return self._score(options["score"])
        if not config.get_config().openai_api_key:
            raise CommandError("libby_eval failed: OPENAI_API_KEY is not set")
        if options["target"] == "policies":
            return self._policies()
        if not options["out"]:
            raise CommandError("libby_eval books needs --out <csv path> or --score <csv path>")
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

    @staticmethod
    def _candidates(item):
        """Route a request to the tool it is meant to exercise (optional fields in book_requests.json)."""
        if item.get("tool") == "find_similar_books":
            return find_similar_books(item.get("title") or item["request"])["candidates"]
        rows, _ = search_books(item["request"], include_theses=bool(item.get("include_theses")))
        return rows

    def _books(self, out_path):
        total = good = 0
        with open(out_path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_COLUMNS)
            for item in _load("book_requests.json"):
                for rank, row in enumerate(self._candidates(item)[:TOP_K], start=1):
                    state = row["status"]["state"]
                    total += 1
                    good += state in GOOD_STATES
                    writer.writerow([item["id"], _cell(item["request"]), rank, row["id"], _cell(row["title"]), state, ""])
        self.stdout.write(f"available_share={good / total if total else 0:.2f}")

    def _score(self, path):
        """precision@5 per request and overall from the judged CSV; blank `relevant` cells are not judged."""
        try:
            with open(path, encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                if not set(CSV_COLUMNS) <= set(reader.fieldnames or []):
                    raise CommandError(f"The CSV needs the columns: {', '.join(CSV_COLUMNS)}")
                rows = list(reader)
        except OSError as exc:
            raise CommandError(f"Cannot read {path}: {exc.strerror}") from None

        per_request = {}
        available = 0
        for line, row in enumerate(rows, start=2):
            available += row["state"] in GOOD_STATES
            verdict = (row["relevant"] or "").strip().lower()
            if not verdict:
                continue
            if verdict not in YES + NO:
                raise CommandError(f"Line {line}: 'relevant' must be y or n, got {row['relevant']!r}")
            judged, relevant = per_request.get(row["id"], (0, 0))
            per_request[row["id"]] = (judged + 1, relevant + (verdict in YES))

        for request_id in sorted(per_request):
            judged, relevant = per_request[request_id]
            self.stdout.write(f"{request_id} precision_at_5={relevant / judged:.2f} judged={judged}")
        judged = sum(j for j, _ in per_request.values())
        relevant = sum(r for _, r in per_request.values())
        precision = relevant / judged if judged else 0
        share = available / len(rows) if rows else 0
        self.stdout.write(f"precision_at_5={precision:.2f} judged={judged} available_share={share:.2f}")
