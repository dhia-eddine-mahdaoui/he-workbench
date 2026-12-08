import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from .models import DatasetRelease, ImportJob, Membership, Report

SEED = "sb273-figure-3-extract-v1"
VALID = b"Year,Level,Enrolments\n2024/25,First degree,0\n2024/25,Postgraduate,[suppressed]\n"


@pytest.fixture
def analyst(client, db, django_user_model, settings, tmp_path):
    settings.STORAGES = settings.STORAGES | {
        "private": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {"location": tmp_path}},
    }
    call_command("seed_workbench", stdout=io.StringIO())
    report = Report.objects.get()
    user = django_user_model.objects.create_user(username="analyst")
    Membership.objects.create(user=user, organisation=report.organisation, role="analyst")
    client.force_login(user)
    return report


def upload(client, report, contents):
    return client.post(reverse("imports", args=[report.slug]), {
        "source_file": SimpleUploadedFile("source.csv", contents, content_type="text/csv"),
    })


def submit_mapping(client, url, study_level="Level"):
    return client.post(url, {
        "academic_year": "Year", "study_level": study_level, "value": "Enrolments",
        "release_label": "Candidate label", "profile_name": "Reusable mapping",
    })


def test_import_preview_idempotence_and_candidate_isolation(client, analyst):
    preview = upload(client, analyst, VALID)
    assert preview.status_code == 302
    assert b"Detected encoding UTF-8" in client.get(preview.url).content
    job_status = submit_mapping(client, preview.url)
    assert job_status.status_code == 302
    assert submit_mapping(client, preview.url).url == job_status.url
    call_command("work_imports", once=True)
    job = ImportJob.objects.get()
    assert job.state == ImportJob.State.SUCCEEDED
    assert job.candidate.observations.get(study_level="First degree").value == 0
    assert job.candidate.observations.get(study_level="Postgraduate").value is None
    assert client.get(reverse("pinned-csv", args=[analyst.slug, job.candidate.release_id])).status_code == 404
    assert client.get(reverse("pinned-csv", args=[analyst.slug, SEED])).status_code == 200
    assert DatasetRelease.objects.get(release_id=SEED).approved


def test_invalid_values_and_renamed_columns(client, analyst):
    wrong = upload(client, analyst, VALID.replace(b",0", b",oops"))
    result = submit_mapping(client, wrong.url)
    call_command("work_imports", once=True)
    assert b"Row 2, column Enrolments:" in client.get(result.url).content
    renamed = upload(client, analyst, VALID.replace(b"Year,Level,", b"Year,Qualification,"))
    assert b"Qualification" in client.get(renamed.url).content
    assert submit_mapping(client, renamed.url).status_code == 200
    job_status = submit_mapping(client, renamed.url, "Qualification")
    call_command("work_imports", once=True)
    assert b"Candidate release" in client.get(job_status.url).content


def test_import_routes_are_tenant_scoped(client, analyst, django_user_model):
    preview = upload(client, analyst, VALID)
    client.force_login(django_user_model.objects.create_user(username="outsider"))
    assert client.get(preview.url).status_code == 404
    assert upload(client, analyst, VALID).status_code == 404


def test_session_api_upload_and_private_status(client, analyst):
    result = client.post(reverse("api-create-import", args=[analyst.slug]), {
        "source_file": SimpleUploadedFile("api-source.csv", VALID, content_type="text/csv"),
        "label": "API upload",
    })
    assert result.status_code == 202, result.content
    assert result.json()["state"] == "queued"
    call_command("work_imports", once=True)
    assert client.get(result["Location"]).json()["state"] == "succeeded"
    client.logout()
    assert client.get(result["Location"]).status_code in (401, 403)


def test_import_provenance_and_contract_reach_the_candidate_manifest(client, analyst):
    preview = upload(client, analyst, VALID)
    assert b"enrolments-uk-domiciled-demo-v1" in client.get(preview.url).content
    job_status = client.post(preview.url, {
        "academic_year": "Year", "study_level": "Level", "value": "Enrolments", "release_label": "Legacy export",
        "contract": "enrolments-uk-domiciled-demo-v1", "source_url": "https://example.ac.uk/exports/enrolments.csv",
        "publication_id": "LEGACY-42", "methodology_url": "https://example.ac.uk/methodology",
    })
    assert job_status.status_code == 302
    call_command("work_imports", once=True)
    candidate = ImportJob.objects.get().candidate
    assert candidate.contract_revision == "enrolments-uk-domiciled-demo-v1"
    assert candidate.source_url == "https://example.ac.uk/exports/enrolments.csv"
    assert candidate.source_references == [
        {"label": "Publication identifier", "identifier": "LEGACY-42"},
        {"label": "Methodology", "url": "https://example.ac.uk/methodology"},
    ]
    assert b"LEGACY-42" in client.get(job_status.url).content


def test_session_api_records_provenance_and_rejects_invalid_urls(client, analyst):
    url = reverse("api-create-import", args=[analyst.slug])
    invalid = client.post(url, {
        "source_file": SimpleUploadedFile("api-source.csv", VALID, content_type="text/csv"),
        "label": "API upload", "methodology_url": "not a url",
    })
    assert invalid.status_code == 400
    result = client.post(url, {
        "source_file": SimpleUploadedFile("api-source.csv", VALID, content_type="text/csv"),
        "label": "API upload", "contract_revision": "enrolments-uk-domiciled-demo-v1",
        "source_url": "https://example.ac.uk/export.csv", "publication_id": "LEGACY-42",
    })
    assert result.status_code == 202, result.content
    assert result.json()["contract_revision"] == "enrolments-uk-domiciled-demo-v1"
    assert result.json()["publication_id"] == "LEGACY-42"
