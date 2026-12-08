from django import template

from reports.access import IMPORT_VIEWERS

register = template.Library()


@register.inclusion_tag("reports/report_navigation.html", takes_context=True)
def report_navigation(context):
    report = context.get("report")
    section = context.get("section")
    user = context["request"].user
    if not report or not user.is_authenticated:
        return {}
    role = None if user.is_superuser else report.organisation.memberships.filter(
        user=user,
    ).values_list("role", flat=True).first()
    if not user.is_superuser and not role:
        return {}
    return {
        "report": report,
        "section": section,
        "can_view_imports": user.is_superuser or role in IMPORT_VIEWERS,
    }
