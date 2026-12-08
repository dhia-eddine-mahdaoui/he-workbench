"""First-release migration of a real public export.

The CSVs are StatsWales dataset 4d24e840-4587-4054-bceb-3dc91da10ff9 (HESA student record, published by
Medr, Open Government Licence v3.0), filtered to all providers, addresses, sexes and enrolments. The
expected figures are Table 1 of Medr's Sta/Medr/01/2026 bulletin, published separately from the dataset.
"""
import io
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from .comparisons import reconcile
from .models import ComparisonRun, ImportJob, Membership, Report

DATA = Path(__file__).with_name("data")
SLUG = "wales-he-enrolments"
EXPORT_URL = (
    "https://api.stats.gov.wales/v1/4d24e840-4587-4054-bceb-3dc91da10ff9/download/csv?filter="
    + "%5B%7B%22columnName%22%3A%22Mode%20of%20study%22%2C%22values%22%3A%5B%22All%20modes%22%5D%7D%5D" * 6
)
MEDR_TABLE_1 = [
    ("2024/25", "All levels", 143_825), ("2024/25", "Undergraduate", 111_755), ("2024/25", "Postgraduate", 32_070),
    ("2023/24", "All levels", 150_680), ("2023/24", "Undergraduate", 111_320), ("2023/24", "Postgraduate", 39_360),
    ("2016/17", "All levels", 129_395),
]


@pytest.fixture
def trial(db, django_user_model, settings, tmp_path):
    settings.STORAGES = settings.STORAGES | {
        "private": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {"location": tmp_path}},
    }
    call_command("configure_report", DATA / "wales-enrolments-report.yaml", stdout=io.StringIO())
    report = Report.objects.get(slug=SLUG)
    for role in ("analyst", "publisher"):
        user = django_user_model.objects.create_user(username=role)
        Membership.objects.create(user=user, organisation=report.organisation, role=role)
    return report


def import_export(client, name, label):
    upload = client.post(reverse("imports", args=[SLUG]), {
        "source_file": SimpleUploadedFile(name, (DATA / name).read_bytes(), content_type="text/csv"),
    })
    queued = client.post(upload.url, {
        "contract": "enrolments-wales-providers-v1", "academic_year": "Academic year",
        "study_level": "Level of study", "value": "Data values", "release_label": label,
        "source_url": EXPORT_URL, "publication_id": "Sta/Medr/01/2026",
    })
    assert queued.status_code == 302, queued.content
    call_command("work_imports", once=True)
    job = ImportJob.objects.latest("pk")
    assert job.state == ImportJob.State.SUCCEEDED, job.error
    return job.candidate


def baseline(release_id, figures):
    rows = [f'{release_id},{year},{level},"{value:,}"' for year, level, value in figures]
    return "\n".join(["release_id,academic_year,study_level,value", *rows]).encode()


def test_real_export_reconciles_with_independent_figures_before_first_publication(client, trial, django_user_model):
    client.force_login(django_user_model.objects.get(username="analyst"))
    candidate = import_export(client, "statswales-wales-enrolments-by-level.csv", "All modes")
    assert candidate.observations.count() == 63
    assert candidate.source_url == EXPORT_URL
    assert b"Reconcile with original report" in client.get(reverse("releases", args=[SLUG])).content

    def reconcile_csv(figures):
        contents = baseline(candidate.release_id, figures)
        client.post(reverse("reconcile", args=[SLUG, candidate.release_id]), {
            "mode": "csv", "baseline": SimpleUploadedFile("medr.csv", contents),
        })
        return trial.comparisons.latest("pk")

    # A 20-enrolment transcription error in the original 2024/25 undergraduate figure.
    typo = reconcile_csv([("2024/25", "Undergraduate", 111_775) if row[:2] == ("2024/25", "Undergraduate") else row
                          for row in MEDR_TABLE_1])
    assert typo.outcome == ComparisonRun.Outcome.BLOCKED
    assert typo.findings.get(outcome="blocked").difference == -20
    exact = reconcile_csv(MEDR_TABLE_1)
    assert exact.outcome == ComparisonRun.Outcome.PASS

    client.force_login(django_user_model.objects.get(username="publisher"))
    assert client.post(reverse("publish", args=[SLUG, typo.pk]), {"notes": "Typo"}).status_code == 409
    assert client.post(reverse("publish", args=[SLUG, exact.pk]), {"notes": "Matches Medr Table 1."}).status_code == 302
    trial.refresh_from_db()
    assert trial.current_release == candidate
    event = trial.publication_events.get()
    assert (event.prior, event.comparison) == (None, exact)
    assert client.post(reverse("publish", args=[SLUG, exact.pk]), {"notes": "Again"}).status_code == 409

    wrong_filter = import_export(client, "statswales-wales-enrolments-full-time.csv", "Full-time only")
    client.post(reverse("compare-candidate", args=[SLUG, wrong_filter.release_id]))
    review = trial.comparisons.latest("pk")
    assert review.findings.filter(outcome="review").count() == 63
    assert review.findings.get(academic_year="2024/25", study_level="All levels").difference == 102_430 - 143_825


def test_first_publication_requires_every_configured_figure(client, trial, django_user_model):
    client.force_login(django_user_model.objects.get(username="publisher"))
    candidate = import_export(client, "statswales-wales-enrolments-by-level.csv", "All modes")
    partial = reconcile(trial, candidate, django_user_model.objects.get(username="publisher"), [
        {"academic_year": year, "study_level": level, "value": value, "tolerance": 0}
        for year, level, value in MEDR_TABLE_1[:3]
    ])
    assert partial.outcome == ComparisonRun.Outcome.PASS
    response = client.post(reverse("publish", args=[SLUG, partial.pk]), {"notes": "Partial"})
    assert response.status_code == 409
    assert b"Reconcile every configured figure" in response.content
