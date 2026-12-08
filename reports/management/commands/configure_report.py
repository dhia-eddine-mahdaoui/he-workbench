import re
from pathlib import Path

import yaml
from django.core.management.base import BaseCommand, CommandError

from reports.models import DatasetRelease, Organisation
from reports.report_creation import ReportCreationError, create_empty_report, create_report_from_release


class Command(BaseCommand):
    help = (
        "Create a report from a YAML definition, either from an approved source release or empty, "
        "awaiting its first reconciled import."
    )

    def add_arguments(self, parser):
        parser.add_argument("config", type=Path)

    def handle(self, *args, config, **options):
        try:
            data = yaml.safe_load(config.read_text(encoding="utf-8"))
            slug = data["slug"]
            if not re.fullmatch(r"[a-z0-9-]{1,50}", slug):
                raise CommandError("Use a report slug of up to 50 lowercase letters, numbers and hyphens.")
            if "source_report" in data:
                organisation = Organisation.objects.get(slug=data["organisation"])
                source = DatasetRelease.objects.get(
                    report__slug=data["source_report"], release_id=data["source_release"],
                    approved=True, withdrawn=False,
                )
            else:
                organisation, _ = Organisation.objects.get_or_create(
                    slug=data["organisation"], defaults={"name": data.get("organisation_name", data["organisation"])},
                )
                source = None
            definitions = data["metrics"]
            title = data["title"]
        except (KeyError, TypeError, OSError, Organisation.DoesNotExist, DatasetRelease.DoesNotExist, yaml.YAMLError) as exc:
            raise CommandError("Configure an existing organisation and an approved source release.") from exc
        options = {"owner": data.get("owner"), "filters": data.get("filters")}
        try:
            if source:
                report = create_report_from_release(source, slug, title, organisation, definitions, **options)
            else:
                report = create_empty_report(
                    slug, title, organisation, definitions, source=data.get("source"), **options,
                )
        except ReportCreationError as exc:
            raise CommandError(str(exc)) from exc
        if source:
            self.stdout.write(f"Created report {report.slug} from {source.release_id}.")
        else:
            self.stdout.write(f"Created empty report {report.slug}. Import and reconcile its first release.")
