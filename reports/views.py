import logging
import subprocess
from math import ceil

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.cache import get_conditional_response
from django.views.decorators.http import require_safe
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import DatasetRelease, Report
from .workbooks import connected_workbook, power_query, release_rows, report_metrics

logger = logging.getLogger(__name__)
DEMO_REPORT = "he-student-enrolments"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def public_release(report_id, release_id=None):
    releases = DatasetRelease.objects.select_related("report").filter(
        report__slug=report_id, report__public_demo=True, approved=True, public_demo=True, withdrawn=False,
    )
    if release_id is None:
        report = get_object_or_404(Report, slug=report_id, public_demo=True)
        return get_object_or_404(releases, pk=report.public_current_release_id)
    return get_object_or_404(releases, release_id=release_id)


def feed_route(report_id, release_id):
    if release_id:
        return reverse("pinned-csv", args=[report_id, release_id])
    return reverse("current-csv", args=[report_id])


@require_safe
def report_page(request, dashboard_view="overview"):
    release = public_release(DEMO_REPORT)
    rows = release_rows(release)
    metrics = report_metrics(release.report, rows)
    total_levels = {metric["level"] for metric in metrics if metric["is_total"]}
    trend = sorted(
        (row["academic_year"], int(row["value"]))
        for row in rows
        if row["study_level"] in total_levels and row["observation_status"] == "reported"
    )[-8:]
    tick = max(1, ceil(max((value for _, value in trend), default=0) / 3_000_000))
    chart_max = tick * 3_000_000
    year_change = None
    if len(trend) >= 2:
        (previous_year, previous), (latest_year, latest) = trend[-2:]
        if previous and int(latest_year[:4]) - int(previous_year[:4]) == 1:
            year_change = (latest - previous) * 100 / previous
    by_year = dict(trend)
    for metric in metrics:
        total = by_year.get(metric["year"])
        value = metric["value"]
        metric["share"] = 100 * value / total if total and value is not None and value <= total else None
    latest_total = next((metric for metric in metrics if metric["is_total"]), None)
    if latest_total and latest_total["value"] is not None:
        latest_total["bar_percent"] = 100 * latest_total["value"] / chart_max
    points = [
        {"year": year, "value": value, "x": (index + 0.5) * 100 / len(trend), "y": 100 - value * 100 / chart_max}
        for index, (year, value) in enumerate(trend)
    ]
    coordinates = [f"{point['x']:.3f}% {point['y']:.3f}%" for point in points]
    lower_edge = [f"{point['x']:.3f}% calc({point['y']:.3f}% + 2px)" for point in reversed(points)]
    area = [f"{points[0]['x']:.3f}% 100%", *coordinates, f"{points[-1]['x']:.3f}% 100%"] if points else []
    return render(request, "reports/report.html", {
        "report": release.report,
        "dashboard_view": dashboard_view,
        "release": release,
        "metrics": [metric for metric in metrics if not metric["is_total"]],
        "totals": [metric for metric in metrics if metric["is_total"]],
        "headline_total": latest_total,
        "chart_limit": f"{3 * tick:,}m",
        "row_count": len(rows),
        "trend": points,
        "trend_area": f"polygon({', '.join(area)})" if len(points) > 1 else "none",
        "trend_line": f"polygon({', '.join(coordinates + lower_edge)})" if len(points) > 1 else "none",
        "chart_ticks": [f"{amount * tick}m" for amount in (3, 2, 1)] + ["0"],
        "year_change": year_change,
    })


def csv_response(request, release, cache_control):
    response = HttpResponse(bytes(release.export_csv), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{release.release_id}.csv"'
    response["Cache-Control"] = cache_control
    response["ETag"] = f'"{release.export_sha256}"'
    return get_conditional_response(request, etag=response["ETag"], response=response)


@require_safe
def current_csv(request, report_id):
    return csv_response(request, public_release(report_id), "public, no-cache")


@require_safe
def pinned_csv(request, report_id, release_id):
    return csv_response(request, public_release(report_id, release_id), "public, no-cache, immutable")


@api_view(["GET", "HEAD"])
@authentication_classes([])
@permission_classes([AllowAny])
def manifest(request, report_id, release_id):
    release = public_release(report_id, release_id)
    return Response(release_manifest(release))


def release_manifest(release):
    manifest = {
        "release_id": release.release_id,
        "label": release.label,
        "source_url": release.source_url,
        "source_file_name": release.source_file_name,
        "source_file_sha256": release.source_file_sha256,
        "source_notes": release.source_notes,
        "source_references": release.source_references,
        "contract_revision": release.contract_revision,
        "mapping_revision": release.mapping_revision,
        "export_sha256": release.export_sha256,
        "synthetic_demo": release.public_demo and not release.source_url,
    }
    if release.upstream_release_id:
        upstream = release.upstream_release
        manifest["upstream_release"] = {
            "report": upstream.report.slug, "release_id": upstream.release_id,
            "export_sha256": upstream.export_sha256,
        }
    return manifest


def download_context(request, report_id):
    selection = request.GET.get("release")
    if selection == "":
        raise Http404("Release is missing.")
    release = public_release(report_id, selection)
    base_url = settings.PUBLIC_BASE_URL or request.build_absolute_uri("/").rstrip("/")
    manifest_prefix, manifest_suffix = reverse("manifest", args=[report_id, "release-id"]).split("release-id")
    manifest_url = base_url + manifest_prefix, manifest_suffix
    return release, power_query(base_url, feed_route(report_id, selection)), manifest_url


@require_safe
def query_download(request, report_id):
    _, query, _ = download_context(request, report_id)
    return HttpResponse(query, content_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{report_id}.m"',
        "Cache-Control": "private, no-store",
    })


@require_safe
def workbook_download(request, report_id):
    release, query, manifest_url = download_context(request, report_id)
    rows = release_rows(release)
    try:
        workbook = connected_workbook(
            query, release.report, release, rows, report_metrics(release.report, rows), manifest_url,
        )
    except (OSError, subprocess.SubprocessError):
        logger.exception("Workbook generation failed for release %s", release.release_id)
        return HttpResponse("Workbook generation is temporarily unavailable.", status=503)
    return HttpResponse(workbook, content_type=XLSX_TYPE, headers={
        "Content-Disposition": f'attachment; filename="{report_id}.xlsx"',
        "Cache-Control": "private, no-store",
    })
