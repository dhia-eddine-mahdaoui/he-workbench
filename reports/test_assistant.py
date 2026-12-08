import asyncio
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .assistant_access import issue_token
from .comparisons import compare_releases
from .models import AssistantToken, Membership, Report
from .test_releases import accept_changes, workspace  # noqa: F401


def test_mcp_reads_structured_evidence_over_stdio(workspace, live_server, tmp_path):
    report, user = workspace
    candidate = report.releases.get(label__endswith="compatible")
    comparison = compare_releases(report, report.current_release, candidate, user)
    token_file = tmp_path / "assistant-token"
    token_file.touch(mode=0o600)
    token_file.write_text(issue_token(user, report, "MCP protocol test", False))
    params = StdioServerParameters(command=sys.executable, args=[
        "-m", "workbench.mcp_server", "--url", live_server.url, "--token-file", str(token_file),
    ])

    async def read_evidence():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("get_comparison_evidence", {"comparison_id": comparison.pk})
            assert not result.isError
            assert result.structuredContent["id"] == comparison.pk
            assert result.structuredContent["review"]["pending"] > 0

    asyncio.run(asyncio.wait_for(read_evidence(), timeout=15))


def test_assistant_access_is_private_scoped_and_revocable(client, workspace, django_user_model):
    report, user = workspace
    token_page = reverse("assistant-access", args=[report.slug])
    endpoint = reverse("assistant-report")
    assert client.get(endpoint).status_code == 401

    issued = client.post(token_page, {"label": "Local review"})
    secret = re.search(rb"hew_[a-zA-Z0-9_-]{43}", issued.content).group().decode()
    headers = {"HTTP_AUTHORIZATION": f"Bearer {secret}"}
    entry = AssistantToken.objects.get()
    assert secret not in entry.digest
    assert secret.encode() not in client.get(token_page).content
    assert "no-store" in issued.headers["Cache-Control"]

    client.logout()
    assert client.get(token_page).status_code == 302
    assert client.get(endpoint).status_code == 401
    context = client.get(endpoint, **headers)
    assert context.json()["report"]["id"] == report.slug
    assert context.json()["can_prepare"] is False
    assert "no-store" in context.headers["Cache-Control"]

    call_command("configure_report", Path(__file__).with_name("data") / "first-degree-report.yaml")
    other = Report.objects.exclude(pk=report.pk).get()
    foreign = compare_releases(other, other.current_release, other.current_release, user)
    assert client.get(reverse("assistant-evidence", args=[foreign.pk]), **headers).status_code == 404

    teammate = django_user_model.objects.create_user(username="teammate")
    Membership.objects.create(user=teammate, organisation=report.organisation, role="publisher")
    revoke = reverse("revoke-assistant-token", args=[report.slug, entry.pk])
    client.force_login(teammate)
    assert client.post(revoke).status_code == 404
    client.force_login(user)
    assert client.post(revoke).status_code == 302
    assert client.get(endpoint, **headers).status_code == 401


def test_assistant_prepares_draft_only_with_current_permission(client, workspace):
    report, user = workspace
    client.logout()
    candidate = report.releases.get(label__endswith="compatible")
    payload = {"release_id": candidate.release_id}
    url = reverse("assistant-prepare")
    read_only = issue_token(user, report, "Read only", False)
    assert client.post(url, payload, HTTP_AUTHORIZATION=f"Bearer {read_only}").status_code == 403

    secret = issue_token(user, report, "Drafts", True)
    auth = {"HTTP_AUTHORIZATION": f"Bearer {secret}"}
    result = client.post(url, payload, **auth)
    assert result.status_code == 201
    comparison_id = result.json()["id"]
    repeated = client.post(url, payload, **auth)
    assert repeated.status_code == 200
    assert repeated.json()["id"] == comparison_id
    evidence = client.get(reverse("assistant-evidence", args=[comparison_id]), **auth).json()
    assert evidence["findings"]
    assert evidence["review"]["pending"] >= 1
    assert client.post(reverse("publish", args=[report.slug, comparison_id]), {"notes": "Publish"}, **auth).status_code == 302
    assert not report.publication_events.exists()

    Membership.objects.filter(user=user).update(role="reader")
    assert client.get(reverse("assistant-report"), **auth).json()["can_prepare"] is False
    assert client.get(reverse("assistant-imports"), **auth).status_code == 403
    assert client.post(url, payload, **auth).status_code == 403
    AssistantToken.objects.filter(label="Drafts").update(expires_at=timezone.now() - timedelta(seconds=1))
    assert client.get(reverse("assistant-report"), **auth).status_code == 401
    Membership.objects.filter(user=user).delete()
    assert client.get(reverse("assistant-report"), HTTP_AUTHORIZATION=f"Bearer {read_only}").status_code == 401


def test_publisher_queue_and_optional_ai_brief(client, workspace, settings):
    report, user = workspace
    queue = reverse("releases", args=[report.slug])
    assert b"Compare candidate" in client.get(queue).content
    candidate = report.releases.get(label__endswith="compatible")
    run = compare_releases(report, report.current_release, candidate, user)
    assert b"Needs review" in client.get(queue).content
    accept_changes(run, user)
    assert b"Open publish review" in client.get(queue).content

    url = reverse("comparison-brief", args=[report.slug, run.pk])
    settings.REVIEW_AI_MODEL = ""
    settings.REVIEW_AI_API_KEY = ""
    assert client.post(url).status_code == 503
    settings.REVIEW_AI_MODEL = "test-model"
    settings.REVIEW_AI_API_KEY = "test-key"
    result = {"summary": "Review decisions are recorded.", "next_check": "Read the release notes."}
    response = Mock()
    response.json.return_value = {"status": "completed", "output": [{
        "type": "message", "content": [{"type": "output_text", "text": json.dumps(result)}],
    }]}
    with patch("reports.review_brief.requests.post", return_value=response) as send:
        brief = client.post(url)
        assert brief.status_code == 200
        assert result["next_check"].encode() in brief.content
        model_request = send.call_args.kwargs["json"]
    assert model_request["store"] is False
    data = json.loads(model_request["input"])
    assert set(data) == {"state", "comparison_kind", "pending", "blocked", "reviewed", "passed"}
    assert data["state"] == "ready"
    assert not report.publication_events.exists()
