import csv
import io
from pathlib import Path

from django.core.management.base import BaseCommand

from reports.imports import load_contract, queue_import, save_source
from reports.models import Report


class Command(BaseCommand):
    help = "Queue labelled synthetic compatible, changed-definition and suppression fixtures."

    def handle(self, *args, **options):
        report = Report.objects.get(slug="he-student-enrolments", public_demo=True)
        seed = Path(__file__).resolve().parents[2] / "data" / "sb273-figure-3-published-extract.csv"
        with seed.open(newline="", encoding="utf-8") as file:
            original = list(csv.DictReader(file))
        mapping = {"academic_year": "Year", "study_level": "Level", "value": "Enrolments"}
        fixtures = [
            ("compatible", "enrolments-v1"),
            ("definition", "enrolments-uk-domiciled-demo-v1"),
            ("suppression", "enrolments-v1"),
        ]
        for name, revision in fixtures:
            contents = io.StringIO(newline="")
            writer = csv.DictWriter(contents, fieldnames=list(original[0]))
            writer.writeheader()
            for row in original:
                value = int(row["Enrolments"])
                if name == "definition":
                    value = value * 4 // 25 * 5
                elif row["Year"] == "2024/25" and row["Level"] == "Postgraduate":
                    value = "[suppressed]" if name == "suppression" else value + 500
                writer.writerow(row | {"Enrolments": value})
            label = f"Synthetic demo · {name}"
            source = save_source(
                report, f"synthetic-{name}.csv", contents.getvalue().encode(),
                public_demo_label=f"{label}. Values are for workflow demonstration.",
            )
            job = queue_import(source, load_contract(revision), mapping, "", label)
            self.stdout.write(f"Import {job.pk}: {label} ({job.get_state_display()}).")
