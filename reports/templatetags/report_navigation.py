from django import template

from reports.access import IMPORT_VIEWERS

register = template.Library()


@register.inclusion_tag("reports/report_navigation.html", takes_context=True)
def report_navigation(context):
    report = context.get("report")
    section = context.get("section")
    user = context["request"].user
    if not report or not section or not user.is_authenticated:
        return {}
    return {
        "report": report,
        "section": section,
        "can_view_imports": user.is_superuser or report.organisation.memberships.filter(
            user=user, role__in=IMPORT_VIEWERS,
        ).exists(),
    }
