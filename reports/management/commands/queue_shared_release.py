from django.core.management.base import BaseCommand, CommandError

from reports.imports import load_contract, queue_import, save_source
from reports.models import Report


class Command(BaseCommand):
    help = "Queue an approved shared-source snapshot as a candidate for a dependent report."

    def add_arguments(self, parser):
        parser.add_argument("report")
        parser.add_argument("source_release")

    def handle(self, *args, report, source_release, **options):
        target = Report.objects.select_related("data_source_report").filter(slug=report).first()
        if target is None or target.data_source_report is None:
            raise CommandError("Configure a dependent report and its shared source first.")
        release = target.data_source_report.releases.filter(
            release_id=source_release, approved=True, withdrawn=False,
        ).first()
        if release is None or (
            release.report.organisation_id != target.organisation_id and not release.public_demo
        ):
            raise CommandError("The shared source release is unavailable to this report.")
        source = save_source(target, f"{source_release}.csv", bytes(release.export_csv))
        contract = load_contract(release.contract_revision)
        mapping = {field: field for field in contract.fields}
        job = queue_import(source, contract, mapping, "Shared normalized snapshot", release.label)
        self.stdout.write(f"Import {job.pk}: {job.get_state_display()}")
