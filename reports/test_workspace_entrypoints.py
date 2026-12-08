from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from .models import Membership, Organisation, Report
from .test_releases import workspace  # noqa: F401


def test_workspace_navigation_exposes_private_mcp_and_upload(client, workspace):
    report, _ = workspace
    integrations = reverse("integrations")
    setup = reverse("assistant-access", args=[report.slug])
    dashboard = reverse("demo-report")
    assert b"AI &amp; MCP" in client.get(dashboard).content
    response = client.get(integrations)
    assert b"Configure MCP" in response.content
    assert setup.encode() in response.content
    guide = client.get(setup).content
    assert b"codex mcp add" in guide
    assert b"claude mcp add" in guide

    upload = reverse("new-import", args=[report.slug])
    assert upload.encode() in client.get(reverse("workspace")).content
    assert b"Upload a source file" in client.get(upload).content
    csv = SimpleUploadedFile("enrolment.csv", b"Year,Level,Value\n2024/25,First degree,14\n")
    response = client.post(upload, {"source_file": csv})
    assert response.status_code == 302
    assert response.url == reverse("map-source", args=[report.slug, report.source_files.latest("pk").pk])

    client.logout()
    assert integrations.encode() not in client.get(dashboard).content
    assert client.get(integrations).status_code == 302


def test_create_private_report_and_reject_unwritable_sources(client, workspace, django_user_model):
    report, user = workspace
    url = reverse("new-report")
    workspace_url = reverse("workspace")
    assert b"New report" in client.get(workspace_url).content
    assert b"Create report" in client.get(url).content

    organisation = Organisation.objects.create(slug="partner", name="Partner")
    creator = django_user_model.objects.create_user(username="partner-publisher")
    Membership.objects.create(user=creator, organisation=organisation, role="publisher")
    partner = Report.objects.create(
        organisation=organisation, title="Partner baseline", slug="partner-baseline",
        current_release=report.current_release,
    )
    Membership.objects.create(user=user, organisation=organisation, role="reader")
    forbidden = client.post(url, {"title": "Partner copy", "source_report": partner.pk})
    assert b"Select a valid choice" in forbidden.content
    assert not Report.objects.filter(slug="partner-copy").exists()

    response = client.post(url, {"title": "New enrolment report", "source_report": report.pk})
    created = Report.objects.get(slug="new-enrolment-report")
    assert response.url == reverse("workspace-report", args=[created.slug])
    assert created.organisation == report.organisation
    assert not created.public_demo
    assert created.current_release.upstream_release == report.current_release
    assert created.metrics.count() == report.metrics.count()
    assert bytes(created.current_release.export_csv) == bytes(report.current_release.export_csv)
    duplicate = client.post(url, {"title": "New enrolment report", "source_report": report.pk})
    assert b"already uses this URL" in duplicate.content
    assert Report.objects.filter(slug="new-enrolment-report").count() == 1

    Membership.objects.filter(user=user, organisation=report.organisation).update(role="reader")
    assert b"New report" not in client.get(workspace_url).content
    assert client.post(url, {"title": "No access", "source_report": report.pk}).status_code == 403
    assert client.get(reverse("new-import", args=[report.slug])).status_code == 404
