from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .access import PUBLISHER, workspace_report
from .comparison_views import has_role
from .models import ComparisonRun
from .publication import PublicationConflict, publish, rollback, withdraw


class PublicationForm(forms.Form):
    notes = forms.CharField(
        label="Release notes", max_length=4000, widget=forms.Textarea(attrs={"rows": 4}),
    )


class RollbackForm(forms.Form):
    reason = forms.CharField(max_length=2000)
    version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


@login_required
@never_cache
@require_safe
def releases(request, report_id):
    report = workspace_report(request.user, report_id)
    return render(request, "reports/releases.html", {
        "report": report, "section": "releases",
        "can_publish": has_role(request.user, report, (PUBLISHER,)),
        "approved": report.releases.filter(approved=True).order_by("-pk"),
        "events": report.publication_events.select_related("release", "prior", "actor").order_by("-version")[:30],
        "queue": report.comparisons.filter(
            kind=ComparisonRun.Kind.RELEASE, baseline_id=report.current_release_id,
            baseline_version=report.publication_version, subject__approved=False, subject__withdrawn=False,
        ).select_related("subject").order_by("-pk")[:30],
    })


@login_required
@never_cache
@require_POST
def publish_release(request, report_id, comparison_id):
    report = workspace_report(request.user, report_id, (PUBLISHER,))
    get_object_or_404(report.comparisons, kind=ComparisonRun.Kind.RELEASE, pk=comparison_id)
    form = PublicationForm(request.POST)
    if form.is_valid():
        try:
            event = publish(report, comparison_id, request.user, form.cleaned_data["notes"])
        except PublicationConflict as exc:
            return render(request, "reports/conflict.html", {"report": report, "error": str(exc)}, status=409)
        messages.success(request, f"{event.release.label} published.")
        return redirect("releases", report.slug)
    return render(request, "reports/conflict.html", {
        "report": report, "error": "Enter release notes of up to 4,000 characters.",
    }, status=400)


@login_required
@never_cache
@require_POST
def rollback_release(request, report_id, release_id):
    report = workspace_report(request.user, report_id, (PUBLISHER,))
    form = RollbackForm(request.POST)
    if form.is_valid():
        try:
            event = rollback(
                report, release_id, form.cleaned_data["version"], request.user, form.cleaned_data["reason"],
            )
        except PublicationConflict as exc:
            return render(request, "reports/conflict.html", {"report": report, "error": str(exc)}, status=409)
        messages.success(request, f"Current release restored to {event.release.label}.")
        return redirect("releases", report.slug)
    return render(request, "reports/conflict.html", {
        "report": report, "error": "Enter a rollback reason of up to 2,000 characters.",
    }, status=400)


@login_required
@never_cache
@require_POST
def withdraw_release(request, report_id, release_id):
    report = workspace_report(request.user, report_id, (PUBLISHER,))
    form = RollbackForm(request.POST)
    if not form.is_valid():
        return render(request, "reports/conflict.html", {
            "report": report, "error": "Enter a withdrawal reason of up to 2,000 characters.",
        }, status=400)
    try:
        event = withdraw(
            report, release_id, form.cleaned_data["version"], request.user, form.cleaned_data["reason"],
        )
    except PublicationConflict as exc:
        return render(request, "reports/conflict.html", {"report": report, "error": str(exc)}, status=409)
    messages.success(request, f"{event.release.label} withdrawn.")
    return redirect("releases", report.slug)
