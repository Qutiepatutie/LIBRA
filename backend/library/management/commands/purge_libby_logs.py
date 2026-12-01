from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.models import UserProfile
from library.libby import config
from library.models import LibbyDailyUsage, LibbyMessageLog
from library.user_analytics import library_today

USAGE_KEEP_DAYS = 7
CHECK_SLACK_DAYS = 2


class Command(BaseCommand):
    # Libby's config checks must never stop the retention job from running (SEC-27); it validates its own variable.
    requires_system_checks = []
    help = "Delete Libby chat logs past retention (SEC-27), one user's data (--user/--id-number), or --check the purge ran."

    def add_arguments(self, parser):
        parser.add_argument("--user", help="Delete all Libby data of this profile pk.")
        parser.add_argument("--id-number", dest="id_number", help="Delete all Libby data of this id_number.")
        parser.add_argument("--check", action="store_true", help="Delete nothing; fail if logs outlived retention.")

    def handle(self, *args, **options):
        if options["user"] and options["id_number"]:
            raise CommandError("Use either --user or --id-number, not both.")
        if options["check"] and (options["user"] or options["id_number"]):
            raise CommandError("--check cannot be combined with --user or --id-number.")

        if options["user"] or options["id_number"]:
            return self._purge_user(options)

        # An invalid retention must stop the purge, not silently purge with the 90-day fallback.
        if "LIBBY_LOG_RETENTION_DAYS" in config.invalid_numeric_vars():
            raise CommandError("LIBBY_LOG_RETENTION_DAYS is invalid; nothing was deleted.")
        retention = config.get_config().log_retention_days

        if options["check"]:
            return self._check(retention)

        cutoff = timezone.now() - timedelta(days=retention)
        deleted_logs, _ = LibbyMessageLog.objects.filter(created_at__lt=cutoff).delete()
        deleted_usage, _ = LibbyDailyUsage.objects.filter(day__lt=library_today() - timedelta(days=USAGE_KEEP_DAYS)).delete()
        self._report(deleted_logs, deleted_usage)

    def _purge_user(self, options):
        if options["user"]:
            lookup = {"pk": options["user"]}
        else:
            lookup = {"id_number": options["id_number"]}
        try:
            profile = UserProfile.objects.get(**lookup)
        except (UserProfile.DoesNotExist, ValueError):
            raise CommandError("No such user; nothing was deleted.") from None

        deleted_logs, _ = LibbyMessageLog.objects.filter(user=profile).delete()
        deleted_usage, _ = LibbyDailyUsage.objects.filter(user=profile).delete()
        self._report(deleted_logs, deleted_usage)

    def _check(self, retention):
        cutoff = timezone.now() - timedelta(days=retention + CHECK_SLACK_DAYS)
        stale = LibbyMessageLog.objects.filter(created_at__lt=cutoff).count()
        if stale:
            raise CommandError(f"stale_logs={stale}: the purge has not been running.")
        self.stdout.write("stale_logs=0")

    def _report(self, deleted_logs, deleted_usage):
        self.stdout.write(f"deleted_logs={deleted_logs} deleted_usage={deleted_usage}")
