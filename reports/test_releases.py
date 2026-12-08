import csv
import io
from zipfile import ZipFile

import pytest
from django.core.management import call_command
from django.urls import reverse

from .comparisons import compare_releases, reconcile
from .models import (
    ComparisonRun, DatasetRelease, Finding, Membership, Observation, PublicationEvent, Report, ReviewDecision,
)

from .test_imports import SEED


@pytest.fixture
def workspace(client, db, django_user_model, settings, tmp_path):
    settings.STORAGES = settings.STORAGES | {
        "private": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {"location": tmp_path}},
    }
    call_command("seed_workbench", stdout=io.StringIO())
    call_command("queue_demo_releases", stdout=io.StringIO())
    for _ in range(3):
        call_command("work_imports", once=True)
    report = Report.objects.get()
    user = django_user_model.objects.create_user(username="publisher")
    Membership.objects.create(user=user, organisation=report.organisation, role="publisher")
    client.force_login(user)
    return report, user


def accept_changes(comparison, user):
    for finding in comparison.findings.filter(outcome=ComparisonRun.Outcome.REVIEW):
        ReviewDecision.objects.create(finding=finding, reviewer=user, reason="Verified in this synthetic fixture.")


def test_same_release_reconciliation_exposes_changed_filter(workspace):
    report, user = workspace
    release = report.current_release
    expected = [{
        "academic_year": "2024/25", "study_level": "First degree",
        "rebuilt_level": "First degree", "value": 1_920_660, "tolerance": 0,
    }]
    exact = reconcile(report, release, user, expected)
    assert exact.outcome == ComparisonRun.Outcome.PASS
    mismatch = reconcile(report, release, user, [expected[0] | {"rebuilt_level": "Postgraduate"}])
    assert mismatch.baseline_id == mismatch.subject_id
    assert mismatch.outcome == ComparisonRun.Outcome.BLOCKED
    assert mismatch.findings.get().actual == 796_550


def test_identical_totals_from_different_definitions_do_not_reconcile(client, workspace):
    report, user = workspace
    release = DatasetRelease.objects.create(
        report=report, release_id="identical-totals", label="Identical totals", approved=True,
        contract_revision="enrolments-v1", mapping_revision="fixture", export_csv=b"", export_sha256="",
    )
    Observation.objects.bulk_create(
        Observation(
            release=release, academic_year="2024/25", study_level=level, observation_status="reported", value=1_000,
        )
        for level in ("First degree", "Undergraduate")
    )
    expected = {
        "academic_year": "2024/25", "study_level": "First degree",
        "rebuilt_level": "Undergraduate", "value": 1_000, "tolerance": 0,
    }
    unexplained = reconcile(report, release, user, [expected]).findings.get()
    assert (unexplained.outcome, unexplained.difference) == ("blocked", 0)
    assert "Matching totals do not show matching definitions" in unexplained.reason
    recorded = reconcile(report, release, user, [expected | {"equivalence": "Fixture has no other undergraduate."}])
    assert recorded.outcome == ComparisonRun.Outcome.PASS
    assert recorded.findings.get().source["equivalence"] == "Fixture has no other undergraduate."

    metric = report.metrics.get(academic_year="2024/25", study_level="First degree")
    response = client.post(reverse("reconcile", args=[report.slug, release.release_id]), {
        f"value_{metric.pk}": 1_000, f"level_{metric.pk}": "Undergraduate", f"tolerance_{metric.pk}": 0,
        "verified_release": "on",
    })
    assert response.status_code == 200
    assert b"Explain why Undergraduate is equivalent to First degree" in response.content


def test_blocked_then_publish_suppression_rollback_and_package(client, workspace):
    report, user = workspace
    old = report.current_release
    csv_url = reverse("current-csv", args=[report.slug])
    pinned_url = reverse("pinned-csv", args=[report.slug, SEED])
    blocked = compare_releases(report, old, report.releases.get(label__endswith="definition"), user)
    assert blocked.findings.filter(kind=Finding.Kind.DEFINITION, outcome="blocked").exists()
    assert client.post(reverse("publish", args=[report.slug, blocked.pk]), {"notes": "Blocked"}).status_code == 409
    assert client.get(csv_url).content == bytes(old.export_csv)

    candidate = report.releases.get(label__endswith="suppression")
    compatible = compare_releases(report, old, candidate, user)
    assert compatible.findings.get(study_level="Postgraduate").difference is None
    accept_changes(compatible, user)
    publish_url = reverse("publish", args=[report.slug, compatible.pk])
    assert client.post(publish_url, {"notes": "Checked suppression."}).status_code == 302
    assert client.post(publish_url, {"notes": "Concurrent publisher"}).status_code == 409
    assert PublicationEvent.objects.get().note_revision.content["text"] == "Checked suppression."
    rows = list(csv.DictReader(io.StringIO(client.get(csv_url).content.decode())))
    assert {row["release_id"] for row in rows} == {candidate.release_id}
    assert next(row for row in rows if row["study_level"] == "Postgraduate")["observation_status"] == "suppressed"
    assert client.get(pinned_url).content == bytes(old.export_csv)
    assert client.get(reverse("releases", args=[report.slug])).status_code == 200

    package = client.get(reverse("member-package", args=[report.slug, candidate.release_id]))
    assert package.status_code == 200
    with ZipFile(io.BytesIO(package.content)) as archive:
        assert archive.testzip() is None
        assert b"File.Contents(CsvPath)" in archive.read("folder-query.m")
        assert archive.read("release-notes.txt") == b"Checked suppression."
        assert "comparison-results.json" in archive.namelist()

    rollback_url = reverse("rollback", args=[report.slug, SEED])
    assert client.post(rollback_url, {"version": 0, "reason": "Restore old release"}).status_code == 409
    assert client.post(rollback_url, {"version": 1, "reason": "Restore old release"}).status_code == 302
    assert client.get(csv_url).content == bytes(old.export_csv)
    assert client.get(reverse("pinned-csv", args=[report.slug, candidate.release_id])).status_code == 200

    withdrawn = client.post(reverse("withdraw", args=[report.slug, candidate.release_id]), {
        "version": 2, "reason": "Withdraw this completed fixture.",
    })
    assert withdrawn.status_code == 302
    assert client.get(reverse("pinned-csv", args=[report.slug, candidate.release_id])).status_code == 404


def test_workspace_download_and_sources_reject_other_org(client, workspace, django_user_model):
    report, _ = workspace
    source = report.source_files.first()
    reader = django_user_model.objects.create_user(username="outsider")
    client.force_login(reader)
    assert client.get(reverse("member-current-csv", args=[report.slug])).status_code == 404
    assert client.get(reverse("member-source", args=[report.slug, source.pk])).status_code == 404
    assert client.get(reverse("member-package", args=[report.slug, SEED])).status_code == 404


def test_configured_second_report_uses_approved_source_and_is_tenant_scoped(client, workspace, django_user_model):
    from pathlib import Path

    from .models import Organisation

    source_report, _ = workspace
    config = Path(__file__).with_name("data") / "first-degree-report.yaml"
    call_command("configure_report", config, stdout=io.StringIO())
    report = Report.objects.get(slug="uk-first-degree-enrolments")
    assert report.data_source_report == source_report
    assert report.current_release.release_id == SEED
    assert report.metrics.count() == 2
    assert client.get(reverse("workspace")).status_code == 200
    assert client.get(reverse("member-current-csv", args=[report.slug])).content == bytes(report.current_release.export_csv)
    other = Organisation.objects.create(slug="other-campus", name="Other campus")
    reader = django_user_model.objects.create_user(username="other-reader")
    Membership.objects.create(organisation=other, user=reader, role="reader")
    client.force_login(reader)
    assert report.title.encode() not in client.get(reverse("workspace")).content
    assert client.get(reverse("member-current-csv", args=[report.slug])).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_concurrent_publishers_cannot_overwrite_each_other(django_user_model, settings, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections

    from .publication import PublicationConflict, publish

    settings.STORAGES = settings.STORAGES | {
        "private": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {"location": tmp_path}},
    }
    call_command("seed_workbench", stdout=io.StringIO())
    call_command("queue_demo_releases", stdout=io.StringIO())
    for _ in range(3):
        call_command("work_imports", once=True)
    report = Report.objects.get()
    contenders = []
    for index, suffix in enumerate(("compatible", "suppression")):
        user = django_user_model.objects.create_user(username=f"publisher-{index}")
        Membership.objects.create(user=user, organisation=report.organisation, role="publisher")
        run = compare_releases(report, report.current_release, report.releases.get(label__endswith=suffix), user)
        accept_changes(run, user)
        contenders.append((run.pk, user))

    barrier = Barrier(2)

    def attempt(contender):
        try:
            barrier.wait(timeout=10)
            publish(report, contender[0], contender[1], "Approve synthetic fixture.")
        except PublicationConflict:
            return False
        finally:
            close_old_connections()
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, contenders)) == [False, True]
    assert report.publication_events.count() == 1


def test_session_api_comparison_decision_and_publish(client, workspace):
    report, _ = workspace
    candidate = report.releases.get(label__endswith="compatible")
    response = client.post(reverse("api-create-comparison", args=[report.slug]), {
        "kind": "release", "release_id": candidate.release_id,
    }, content_type="application/json")
    assert response.status_code == 201, response.content
    run = client.get(response["Location"]).json()
    changed = next(finding for finding in run["findings"] if finding["outcome"] == "review")
    decision = client.post(reverse("api-decision", args=[run["id"]]), {
        "finding_id": changed["id"], "reason": "Confirmed the test input.",
    }, content_type="application/json")
    assert decision.status_code == 201, decision.content
    published = client.post(reverse("api-publish", args=[report.slug]), {
        "comparison_id": run["id"], "notes": "Checked the API fixture.",
    }, content_type="application/json")
    assert published.status_code == 201, published.content
    assert published.json()["release_id"] == candidate.release_id
