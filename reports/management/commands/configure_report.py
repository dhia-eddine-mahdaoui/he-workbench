import re
from pathlib import Path

import yaml
from django.core.management.base import BaseCommand, CommandError

from reports.models import DatasetRelease, Organisation
from reports.report_creation import ReportCreationError, create_report_from_release


class Command(BaseCommand):
    help = "Create a report and its first approved workspace snapshot from a published source and YAML definition."

    def add_arguments(self, parser):
        parser.add_argument("config", type=Path)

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
        try:
            report = create_report_from_release(
                source, slug, title, organisation, definitions, owner=data.get("owner"), filters=data.get("filters"),
            )
        except ReportCreationError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Created report {report.slug} from {source.release_id}.")
