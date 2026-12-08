import re
from hashlib import sha256
from pathlib import Path

import yaml
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from reports.exports import export_csv
from reports.models import DatasetRelease, MetricDefinition, Observation, Organisation, Report, ReportInventory


class Command(BaseCommand):
    help = "Create a report and its first approved workspace snapshot from a published source and YAML definition."

    def add_arguments(self, parser):
        parser.add_argument("config", type=Path)

    @transaction.atomic
    def handle(self, *args, config, **options):
        try:
            data = yaml.safe_load(config.read_text(encoding="utf-8"))
            slug = data["slug"]
            if not re.fullmatch(r"[a-z0-9-]{1,50}", slug):
                raise CommandError("Use a report slug of up to 50 lowercase letters, numbers and hyphens.")
            organisation = Organisation.objects.get(slug=data["organisation"])
            source = DatasetRelease.objects.get(
                report__slug=data["source_report"], release_id=data["source_release"],
                approved=True, withdrawn=False,
            )
            definitions = data["metrics"]
            title = data["title"]
        except (KeyError, TypeError, OSError, Organisation.DoesNotExist, DatasetRelease.DoesNotExist, yaml.YAMLError) as exc:
            raise CommandError("Configure an existing organisation and an approved source release.") from exc
        if source.report.organisation_id != organisation.pk and not (source.public_demo and source.report.public_demo):
            raise CommandError("This organisation cannot reuse a private release from another workspace.")
        if Report.objects.filter(slug=slug).exists():
            raise CommandError("This report slug already exists. Report definitions are created once.")
        expected = {(row.academic_year, row.study_level) for row in source.observations.all()}
        keys = [(item["academic_year"], item["study_level"]) for item in definitions]
        if not keys or len(set(keys)) != len(keys) or not set(keys) <= expected:
            raise CommandError("Each metric must identify a distinct observation in the source snapshot.")
        report = Report.objects.create(
            organisation=organisation, slug=slug, title=title, data_source_report=source.report,
        )
        rows = [Observation(
            academic_year=row.academic_year, study_level=row.study_level,
            observation_status=row.observation_status, value=row.value,
        ) for row in source.observations.order_by("pk")]
        release_id = source.release_id
        contents = export_csv(rows, release_id)
        release = DatasetRelease.objects.create(
            report=report, release_id=release_id, label=source.label, approved=True, upstream_release=source,
            source_url=source.source_url, source_file_name=source.source_file_name,
            source_file_sha256=source.source_file_sha256, source_notes=source.source_notes,
            source_references=source.source_references, contract_revision=source.contract_revision,
            mapping_revision=source.mapping_revision, export_csv=contents,
            export_sha256=sha256(contents).hexdigest(),
        )
        for row in rows:
            row.release = release
        Observation.objects.bulk_create(rows, batch_size=1000)
        MetricDefinition.objects.bulk_create([
            MetricDefinition(report=report, position=position, **fields)
            for position, fields in enumerate(definitions, 1)
        ])
        ReportInventory.objects.create(
            report=report, owner=data.get("owner", organisation.name),
            source=f"{source.report.title} · {source.release_id}",
            refresh_process="Review the next approved source snapshot before publishing.",
            filters=data.get("filters", "Exact published rows from the configured metrics."),
        )
        report.current_release = release
        report.save(update_fields=["current_release"])
        self.stdout.write(f"Created report {report.slug} from {source.release_id}.")
