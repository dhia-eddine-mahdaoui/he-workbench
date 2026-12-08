from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .access import ANALYST, IMPORT_VIEWERS, PUBLISHER, workspace_report
from .models import Report
from .report_creation import ReportCreationError, create_report_from_release

REPORT_CREATORS = (ANALYST, PUBLISHER)


def visible_reports(user, roles=()):
    reports = Report.objects.select_related("organisation", "current_release").order_by("title")
    if user.is_superuser:
        return reports
    filters = {"organisation__memberships__user": user}
    if roles:
        filters["organisation__memberships__role__in"] = roles
    return reports.filter(**filters)


def writable_reports(user):
    return visible_reports(user, REPORT_CREATORS)


class SourceReportChoice(forms.ModelChoiceField):
    def label_from_instance(self, report):
        return f"{report.title} · {report.organisation.name} · {report.current_release.label}"


class NewReportForm(forms.Form):
    title = forms.CharField(label="Report name", max_length=180)
    source_report = SourceReportChoice(label="Start from a report", queryset=Report.objects.none())

    def __init__(self, reports, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["source_report"].queryset = reports

    def clean_title(self):
        title = self.cleaned_data["title"]
        if not slugify(title)[:50].strip("-"):
            raise forms.ValidationError("Include a letter or number that can be used in the report URL.")
        return title


@login_required
@never_cache
@require_safe
def workspace(request):
    return render(request, "reports/workspace.html", {
        "reports": visible_reports(request.user), "section": "workspace",
        "writable_report_ids": set(writable_reports(request.user).values_list("pk", flat=True)),
    })


@login_required
@never_cache
@require_safe
def integrations(request):
    return render(request, "reports/integrations.html", {
        "reports": visible_reports(request.user), "section": "integrations",
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def new_report(request):
    writable = writable_reports(request.user)
    if not request.user.is_superuser and not writable.exists():
        raise PermissionDenied
    sources = writable.filter(current_release__approved=True, current_release__withdrawn=False)
    form = NewReportForm(sources, request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        source = form.cleaned_data["source_report"]
        title = form.cleaned_data["title"]
        try:
            report = create_report_from_release(
                source.current_release, slugify(title)[:50].strip("-"), title, source.organisation,
                list(source.metrics.values("academic_year", "study_level", "is_published_total")),
            )
        except ReportCreationError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Report created. You can now add an import.")
            return redirect("workspace-report", report.slug)
    return render(request, "reports/new_report.html", {
        "form": form, "has_sources": sources.exists(), "section": "workspace",
    })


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
        "can_upload": writable_reports(request.user).filter(pk=report.pk).exists(),
    })
