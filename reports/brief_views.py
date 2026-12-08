import requests
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .access import IMPORT_VIEWERS, workspace_report
from .review_brief import ai_available, draft_review_brief


@login_required
@never_cache
@require_POST
def comparison_brief(request, report_id, comparison_id):
    report = workspace_report(request.user, report_id, IMPORT_VIEWERS)
    run = get_object_or_404(report.comparisons.select_related("subject__upstream_release"), pk=comparison_id)
    brief = None
    if ai_available():
        try:
            brief = draft_review_brief(run, report)
        except (ValueError, requests.RequestException):
            pass
    return render(request, "reports/review_brief.html", {
        "report": report, "comparison": run, "brief": brief, "section": "comparisons",
    }, status=200 if brief else 503)
