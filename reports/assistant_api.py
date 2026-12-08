from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.cache import never_cache
from rest_framework.decorators import api_view, authentication_classes, permission_classes, renderer_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from .access import IMPORT_VIEWERS
from .assistant_access import AssistantAuthentication, can_prepare
from .comparisons import compare_releases
from .models import ComparisonRun, ImportJob, Report
from .review_summary import review_summary


def assistant_endpoint(methods):
    def decorate(view):
        view = authentication_classes([AssistantAuthentication])(view)
        view = permission_classes([IsAuthenticated])(view)
        view = renderer_classes([JSONRenderer])(view)
        return never_cache(api_view(methods)(view))

    return decorate


def comparison_payload(comparison, report):
    return {
        "id": comparison.pk, "kind": comparison.kind, "baseline": comparison.baseline.release_id,
        "candidate": comparison.subject.release_id, "review": review_summary(comparison, report),
        "path": reverse("comparison", args=[report.slug, comparison.pk]),
    }


@assistant_endpoint(["GET"])
def workspace_context(request):
    report = request.auth.report
    comparisons = report.comparisons.select_related("baseline", "subject__upstream_release").order_by("-pk")[:10]
    return Response({
        "report": {"id": report.slug, "title": report.title, "path": reverse("workspace-report", args=[report.slug])},
        "current_release": report.current_release.release_id if report.current_release_id else None,
        "can_prepare": request.auth.can_prepare and can_prepare(request.user, report),
        "comparisons": [comparison_payload(item, report) for item in comparisons],
    })


@assistant_endpoint(["GET"])
def recent_imports(request):
    report = request.auth.report
    if not (request.user.is_superuser or report.organisation.memberships.filter(
        user=request.user, role__in=IMPORT_VIEWERS,
    ).exists()):
        raise PermissionDenied("Your role does not have access to import jobs.")
    jobs = ImportJob.objects.filter(source__report=report).select_related("candidate").order_by("-pk")[:20]
    return Response({
        "imports": [{
            "id": job.pk, "state": job.state, "candidate_release": job.candidate.release_id if job.candidate else None,
            "path": reverse("import-job", args=[report.slug, job.pk]),
        } for job in jobs],
    })


@assistant_endpoint(["GET"])
def comparison_evidence(request, comparison_id):
    report = request.auth.report
    run = get_object_or_404(
        report.comparisons.select_related("baseline", "subject__upstream_release"), pk=comparison_id,
    )
    cursor = request.query_params.get("after", "0")
    if not cursor.isdecimal() or len(cursor) > 18:
        raise ValidationError({"after": "Enter a numeric finding ID."})
    rows = list(run.findings.filter(pk__gt=int(cursor)).order_by("pk").values(
        "id", "kind", "outcome", "academic_year", "study_level", "expected", "actual", "difference",
        "reason", "decision__pk",
    )[:41])
    for row in rows:
        row["reviewed"] = row.pop("decision__pk") is not None
    return Response(comparison_payload(run, report) | {
        "findings": rows[:40], "after": rows[39]["id"] if len(rows) > 40 else None,
    })


@assistant_endpoint(["POST"])
@transaction.atomic
def prepare_comparison(request):
    token = request.auth
    report = Report.objects.select_for_update().get(pk=token.report_id)
    if not token.can_prepare or not can_prepare(request.user, report):
        raise PermissionDenied("This token cannot prepare release comparisons.")
    release_id = request.data.get("release_id") if isinstance(request.data, dict) else None
    if not isinstance(release_id, str) or not 0 < len(release_id) <= 50:
        raise ValidationError({"release_id": "Provide a candidate release ID."})
    baseline = get_object_or_404(report.releases, pk=report.current_release_id, approved=True, withdrawn=False)
    candidate = get_object_or_404(
        report.releases, release_id=release_id, approved=False, withdrawn=False,
        import_job__state=ImportJob.State.SUCCEEDED,
    )
    run = report.comparisons.filter(
        kind=ComparisonRun.Kind.RELEASE, baseline=baseline, subject=candidate,
        baseline_version=report.publication_version,
    ).order_by("-pk").first()
    if run:
        return Response(comparison_payload(run, report))
    run = compare_releases(report, baseline, candidate, request.user)
    return Response(comparison_payload(run, report), status=201)
