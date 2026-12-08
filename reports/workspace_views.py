from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .access import IMPORT_VIEWERS, workspace_report
from .models import Report


@login_required
@never_cache
@require_safe
def workspace(request):
    reports = Report.objects.select_related("organisation", "current_release").order_by("title")
    if not request.user.is_superuser:
        reports = reports.filter(organisation__memberships__user=request.user)
    return render(request, "reports/workspace.html", {"reports": reports, "section": "workspace"})


@login_required
@never_cache
@require_safe
def report_overview(request, report_id):
    report = workspace_report(request.user, report_id)
    return render(request, "reports/workspace_report.html", {
        "report": report,
        "section": "report",
        "can_view_imports": request.user.is_superuser or report.organisation.memberships.filter(
            user=request.user, role__in=IMPORT_VIEWERS,
        ).exists(),
    })
