from django.core.management.base import BaseCommand

from library.libby.books import embed_books


class Command(BaseCommand):
    help = "Embed new or changed catalog titles for Libby's book search. Writes only books.embedding*."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=100)

    def handle(self, *args, **options):
        report = embed_books(options["batch_size"])
        self.stdout.write(
            f"embedded={report.embedded} skipped={report.skipped} "
            f"batches={report.batches} tokens={report.tokens}"
        )
