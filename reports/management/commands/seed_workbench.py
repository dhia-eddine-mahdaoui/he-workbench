import csv
import io
from hashlib import sha256
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from reports.exports import export_csv
from reports.models import DatasetRelease, MetricDefinition, Observation, Organisation, Report

RELEASE_ID = "sb273-figure-3-extract-v1"
REPORT_SLUG = "he-student-enrolments"
SOURCE_URL = "https://www.hesa.ac.uk/data-and-analysis/sb273/figure-3"
SOURCE_REFERENCES = [
    {"label": "HESA Figure 3", "url": SOURCE_URL},
    {
        "label": "SB273 student numbers and characteristics",
        "url": "https://www.hesa.ac.uk/news/27-01-2026/sb273-higher-education-student-statistics/numbers",
    },
    {
        "label": "HESA release summary",
        "url": "https://www.hesa.ac.uk/news/27-01-2026/uk-he-student-numbers-fall-second-year-in-a-row",
    },
]
SOURCE_NOTES = (
    "Published extract of eight UK counts transcribed from HESA’s Figure 3 metadata and the "
    "accompanying SB273 bulletin and release summary. The raw Figure 3 CSV was inaccessible during implementation. "
    "The source hash identifies the bundled transcription. HESA’s rounded totals are "
    "published observations and may differ from the sum of component rows. Adapted from "
    "HESA (part of Jisc), CC BY 4.0."
)
METRICS = [
    ("2024/25", "First degree", False, 1_920_660),
    ("2023/24", "First degree", False, 1_897_635),
    ("2024/25", "Postgraduate", False, 796_550),
    ("2024/25", "All levels of study", True, 2_863_180),
]


class Command(BaseCommand):
    help = "Seed the public HESA SB273 Figure 3 published extract and approved export."

    @transaction.atomic
    def handle(self, *args, **options):
        source = Path(__file__).resolve().parents[2] / "data" / "sb273-figure-3-published-extract.csv"
        contents = source.read_bytes()
        reader = csv.DictReader(io.StringIO(contents.decode("utf-8"), newline=""))
        if reader.fieldnames != ["Year", "Level", "Enrolments"]:
            raise CommandError("Unexpected headers in the bundled published extract.")
        observations = [
            Observation(
                academic_year=row["Year"], study_level=row["Level"],
                observation_status=Observation.Status.REPORTED, value=int(row["Enrolments"]),
            )
            for row in reader
        ]
        values = {(row.academic_year, row.study_level): row.value for row in observations}
        if len(values) != len(observations) or any(
            values.get((year, level)) != expected for year, level, _, expected in METRICS
        ):
            raise CommandError("Published extract does not match the reference figures or contains duplicate keys.")

        organisation, _ = Organisation.objects.get_or_create(
            slug="public-demo", defaults={"name": "Public demo"},
        )
        Report.objects.get_or_create(
            slug=REPORT_SLUG,
            defaults={
                "organisation": organisation, "public_demo": True,
                "title": "HE student enrolments by level of study",
            },
        )
        report = Report.objects.select_for_update().get(slug=REPORT_SLUG, organisation=organisation)
        data = export_csv(observations, RELEASE_ID)
        release, created = DatasetRelease.objects.get_or_create(
            report=report, release_id=RELEASE_ID,
            defaults={
                "label": "SB273 · 2024/25",
                "source_url": SOURCE_URL,
                "source_file_name": source.name,
                "source_file_sha256": sha256(contents).hexdigest(),
                "source_notes": SOURCE_NOTES,
                "source_references": SOURCE_REFERENCES,
                "contract_revision": "enrolments-v1",
                "mapping_revision": "published-extract-v1",
                "approved": True,
                "public_demo": True,
                "export_csv": data,
                "export_sha256": sha256(data).hexdigest(),
            },
        )
        if (
            not release.approved
            or release.source_file_sha256 != sha256(contents).hexdigest()
            or bytes(release.export_csv) != data
            or release.export_sha256 != sha256(data).hexdigest()
        ):
            raise CommandError("Existing release differs from the approved seed. Use a new release ID for changes.")
        if created:
            for observation in observations:
                observation.release = release
            Observation.objects.bulk_create(observations)
        for position, (year, level, is_total, _) in enumerate(METRICS, 1):
            MetricDefinition.objects.get_or_create(
                report=report, position=position,
                defaults={"academic_year": year, "study_level": level, "is_published_total": is_total},
            )
        if report.current_release_id is None:
            report.current_release = release
            report.public_current_release = release
            report.save(update_fields=["current_release", "public_current_release"])
        self.stdout.write(self.style.SUCCESS(f"Seeded {release.release_id} ({len(observations)} observations)."))
