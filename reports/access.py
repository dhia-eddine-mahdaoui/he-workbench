from django.shortcuts import get_object_or_404

from .models import Membership, Report

ANALYST = Membership.Role.ANALYST
REVIEWER = Membership.Role.REVIEWER
PUBLISHER = Membership.Role.PUBLISHER
IMPORT_VIEWERS = (ANALYST, REVIEWER, PUBLISHER)


def workspace_report(user, report_id, roles=()):
    reports = Report.objects.select_related("organisation", "current_release")
    if not user.is_superuser:
        filters = {"organisation__memberships__user": user}
        if roles:
            filters["organisation__memberships__role__in"] = roles
        reports = reports.filter(**filters)
    return get_object_or_404(reports, slug=report_id)
