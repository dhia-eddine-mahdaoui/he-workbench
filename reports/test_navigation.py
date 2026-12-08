from django.urls import reverse

from .models import Membership
from .test_imports import analyst


def test_dashboard_navigation_opens_distinct_views(client, analyst):
    client.logout()
    tabs = {
        "demo-report": ("Dashboard", "Share of enrolments"),
        "demo-verification": ("Verification", "Figures to verify"),
        "demo-downloads": ("Downloads", "Excel and Power BI package"),
    }
    for page, (heading, marker) in tabs.items():
        response = client.get(reverse(page))
        body = response.content.decode()
        assert response.status_code == 200
        assert f"<h1>{heading}</h1>" in body
        assert marker in body
        assert f'href="{reverse(page)}" aria-current="page"' in body
        assert 'href="#figures"' not in body and 'href="#downloads"' not in body
        assert all(other_marker not in body for other, (_, other_marker) in tabs.items() if other != page)


def test_report_menu_shows_only_accessible_actions(client, analyst, django_user_model):
    report = analyst
    overview = reverse("workspace-report", args=[report.slug])
    imports = reverse("imports", args=[report.slug])
    assert imports in client.get(overview).content.decode()

    reader = django_user_model.objects.create_user(username="report-reader")
    Membership.objects.create(organisation=report.organisation, user=reader, role=Membership.Role.READER)
    client.force_login(reader)
    content = client.get(overview).content.decode()
    assert f'href="{imports}"' not in content
    for route in ("comparisons", "releases"):
        assert reverse(route, args=[report.slug]) in content

    outsider = django_user_model.objects.create_user(username="outside-reader")
    client.force_login(outsider)
    assert client.get(overview).status_code == 404
