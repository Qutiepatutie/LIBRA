from pathlib import Path

from django.core.management.base import BaseCommand

from library.libby.policies import POLICY_PATH, ingest_policies


class Command(BaseCommand):
    help = "Chunk the LRC policy file and embed new or changed chunks for Libby's policy search."

    def add_arguments(self, parser):
        parser.add_argument("--path", type=Path, default=POLICY_PATH)

    def handle(self, *args, **options):
        report = ingest_policies(options["path"])
        self.stdout.write(
            f"created={report.created} updated={report.updated} unchanged={report.unchanged} "
            f"deleted={report.deleted} embed_calls={report.embed_calls}"
        )
