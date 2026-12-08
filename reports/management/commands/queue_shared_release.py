from django.core.management.base import BaseCommand, CommandError

from reports.imports import ValidationFailure
from reports.models import Report
from reports.shared_releases import queue_shared_snapshot


class Command(BaseCommand):
    help = "Queue an approved shared-source snapshot as a candidate for a dependent report."

    def add_arguments(self, parser):
        parser.add_argument("report")
        parser.add_argument("source_release")

    def handle(self, *args, report, source_release, **options):
        target = Report.objects.filter(slug=report).first()
        if target is None:
            raise CommandError("Configure the dependent report first.")
        try:
            job = queue_shared_snapshot(target, source_release)
        except ValidationFailure as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Import {job.pk}: {job.get_state_display()}")
