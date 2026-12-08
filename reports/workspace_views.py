from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .models import Report


@login_required
@never_cache
@require_safe
def workspace(request):
    reports = Report.objects.select_related("organisation", "current_release").order_by("title")
    if not request.user.is_superuser:
        reports = reports.filter(organisation__memberships__user=request.user)
    return render(request, "reports/workspace.html", {"reports": reports, "section": "workspace"})
