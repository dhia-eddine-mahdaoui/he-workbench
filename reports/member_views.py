import logging
import subprocess

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .access import ANALYST, PUBLISHER, REVIEWER, workspace_report
from .imports import source_contents
from .packages import migration_package
from .views import csv_response, feed_route, public_release, release_manifest
from .workbooks import power_query

logger = logging.getLogger(__name__)


def member_release(user, report_id, release_id=None):
    report = workspace_report(user, report_id)
    eligible = report.releases.filter(approved=True, withdrawn=False)
    if release_id is None:
        return get_object_or_404(eligible, pk=report.current_release_id)
    return get_object_or_404(eligible, release_id=release_id)


@login_required
@never_cache
@require_safe
def member_csv(request, report_id, release_id=None):
    release = member_release(request.user, report_id, release_id)
    return csv_response(request, release, "private, no-store")


@login_required
@never_cache
@require_safe
def member_manifest(request, report_id, release_id):
    return JsonResponse(release_manifest(member_release(request.user, report_id, release_id)))


def package_response(release, workspace, public_query=None):
    try:
        return migration_package(release, workspace, public_query)
    except (OSError, subprocess.SubprocessError):
        logger.exception("Migration package generation failed for release %s", release.release_id)
        return HttpResponse("Migration package generation is temporarily unavailable.", status=503)


@login_required
@never_cache
@require_safe
def member_package(request, report_id, release_id):
    return package_response(member_release(request.user, report_id, release_id), True)


@require_safe
def public_package(request, report_id, release_id):
    release = public_release(report_id, release_id)
    origin = settings.PUBLIC_BASE_URL or request.build_absolute_uri("/").rstrip("/")
    query = power_query(origin, feed_route(report_id, release.release_id))
    return package_response(release, False, query)


@login_required
@never_cache
@require_safe
def member_source(request, report_id, source_id):
    report = workspace_report(request.user, report_id, (ANALYST, REVIEWER, PUBLISHER))
    source = get_object_or_404(report.source_files, pk=source_id)
    return HttpResponse(source_contents(source), content_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="source-{source.pk}.csv"',
    })
