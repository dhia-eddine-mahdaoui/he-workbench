import io
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from .comparisons import compare_releases, dependent_report_impacts
from .models import ImportJob, Membership, Organisation, Report, TableauInventory
from .publication import publish
from .test_imports import SEED, VALID, analyst, submit_mapping, upload
from .test_releases import accept_changes, workspace


def test_tableau_inventory_persists_and_review_is_single_write(client, analyst, django_user_model):
    upload_url = reverse("tableau-inventory", args=[analyst.slug])
    contents = b"""<workbook><worksheets><worksheet name="Enrolments"/></worksheets>
        <datasources><datasource name="Students"><connection class="postgres" password="not-logged"/>
        <column name="[Derived]"><calculation formula="do-not-save"/></column></datasource></datasources></workbook>"""
    def submit_workbook():
        return client.post(upload_url, {"workbook": SimpleUploadedFile("report.twb", contents)})

    result = submit_workbook()
    entry = TableauInventory.objects.get()
    assert result.status_code == 302
    assert submit_workbook().url == result.url
    assert TableauInventory.objects.count() == 1
    assert b"Calculated field requires manual review" in client.get(result.url).content
    assert "not-logged" not in str(entry.extracted) and "do-not-save" not in str(entry.extracted)

    review_url = reverse("review-tableau-entry", args=[analyst.slug, entry.pk])
    assert client.post(review_url, {"notes": "Compare the calculation in Desktop."}).status_code == 302
    client.post(review_url, {"notes": "Attempt to overwrite a recorded review."})
    entry.refresh_from_db()
    assert entry.review_notes == "Compare the calculation in Desktop."
    assert entry.reviewed_at and entry.reviewed_by == entry.captured_by
    assert b"Latest Tableau review" in client.get(reverse("comparisons", args=[analyst.slug])).content

    remote_organisation = Organisation.objects.create(slug="other-metadata", name="Another workspace")
    outsider = django_user_model.objects.create_user(username="metadata-outsider")
    Membership.objects.create(organisation=remote_organisation, user=outsider, role="publisher")
    client.force_login(outsider)
    assert client.get(result.url).status_code == 404
    assert client.post(review_url, {"notes": "External overwrite"}).status_code == 404


def test_import_mapping_records_acceptance_and_submission(client, analyst):
    response = submit_mapping(client, upload(client, analyst, VALID).url)
    assert response.status_code == 302
    job = ImportJob.objects.select_related("submitted_by", "mapping__accepted_by").get()
    assert job.submitted_by.get_username() == "analyst"
    assert job.mapping.accepted_by_id == job.submitted_by_id
    assert b"Mapping accepted by" in client.get(response.url).content


def test_dependent_impact_and_queue_preserve_independent_current_release(client, workspace, tmp_path):
    source, publisher = workspace
    config = Path(__file__).with_name("data") / "first-degree-report.yaml"
    config_path = tmp_path / "postgraduate-report.yaml"
    config_path.write_text(
        config.read_text().replace("uk-first-degree-enrolments", "postgraduate-figures")
        .replace("study_level: First degree", "study_level: Postgraduate", 1),
    )
    call_command("configure_report", config_path, stdout=io.StringIO())
    dependent = Report.objects.get(slug="postgraduate-figures")
    starting_release = dependent.current_release
    assert starting_release.upstream_release == source.current_release

    next_release = source.releases.get(label__endswith="compatible")
    report_impacts = dependent_report_impacts(source, next_release)
    changed = next(row for row in report_impacts[0]["figures"] if row["metric"].study_level == "Postgraduate")
    assert changed["difference"] == 500
    comparison = compare_releases(source, source.current_release, next_release, publisher)
    detail = client.get(reverse("comparison", args=[source.slug, comparison.pk]))
    assert b"Dependent report impact" in detail.content
    assert b"797,050" in detail.content

    queue_url = reverse("queue-shared-release", args=[dependent.slug])
    client.post(queue_url, {"release_id": next_release.release_id})
    assert not dependent.source_files.exists()
    accept_changes(comparison, publisher)
    publish(source, comparison.pk, publisher, "Review complete.")
    assert next_release.release_id.encode() in client.get(reverse("releases", args=[dependent.slug])).content
    queued = client.post(queue_url, {"release_id": next_release.release_id})
    assert queued.status_code == 302
    assert client.post(queue_url, {"release_id": next_release.release_id}).url == queued.url
    assert dependent.current_release_id == starting_release.pk
    call_command("work_imports", once=True)

    imported = ImportJob.objects.get(source__report=dependent)
    assert imported.state == "succeeded"
    assert imported.submitted_by == publisher
    assert imported.candidate.upstream_release == next_release
    assert imported.candidate.approved is False
    assert dependent.releases.get(release_id=SEED).approved
    dependent.refresh_from_db()
    assert dependent.current_release_id == starting_release.pk


def test_csv_reconciliation_requires_the_same_release_and_records_evidence(client, analyst):
    from hashlib import sha256

    from .models import ComparisonRun

    url = reverse("reconcile", args=[analyst.slug, SEED])
    template = client.get(url, {"template": "csv"})
    assert template.status_code == 200
    assert template.content.startswith(b"release_id,academic_year,study_level,value\r\n")
    baseline = template.content.decode().splitlines()
    values = (1_920_660, 1_897_635, 796_550, 2_863_180)
    upload_contents = ("\n".join([baseline[0], *(row + str(value) for row, value in zip(baseline[1:], values))]) + "\n").encode()

    def reconcile_csv(data):
        return client.post(url, {"mode": "csv", "baseline": SimpleUploadedFile("baseline.csv", data)})

    wrong_release = upload_contents.replace(SEED.encode(), b"different-release", 1)
    assert b"Row 2, column release_id" in reconcile_csv(wrong_release).content
    assert ComparisonRun.objects.count() == 0

    result = reconcile_csv(upload_contents)
    assert result.status_code == 302
    run = ComparisonRun.objects.get()
    assert run.outcome == ComparisonRun.Outcome.PASS
    finding = run.findings.first()
    assert finding.source["baseline_file"] == {
        "filename": "baseline.csv", "sha256": sha256(upload_contents).hexdigest(),
    }
    assert b"Baseline CSV: baseline.csv" in client.get(result.url).content

    changed = upload_contents.replace(b"1920660", b"1920661")
    assert reconcile_csv(changed).status_code == 302
    assert ComparisonRun.objects.latest("pk").outcome == ComparisonRun.Outcome.BLOCKED
