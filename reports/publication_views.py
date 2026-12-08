from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .access import ANALYST, PUBLISHER, REVIEWER, workspace_report
from .comparison_views import has_role
from .imports import ValidationFailure
from .models import ComparisonRun, ImportJob
from .review_summary import review_summary
from .publication import PublicationConflict, publish, rollback, withdraw
from .shared_releases import queue_shared_snapshot, visible_shared_releases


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
    can_queue = has_role(request.user, report, (ANALYST, PUBLISHER))
    shared = visible_shared_releases(report).exclude(
        downstream_releases__in=report.releases.filter(approved=True, withdrawn=False),
    )
    candidates = list(report.releases.filter(
        approved=False, withdrawn=False, import_job__state=ImportJob.State.SUCCEEDED,
    ).order_by("-pk")[:30])
    current_runs = report.comparisons.filter(
        baseline_version=report.publication_version, subject__in=candidates,
    ).filter(
        Q(kind=ComparisonRun.Kind.RELEASE, baseline_id=report.current_release_id)
        if report.current_release_id else Q(kind=ComparisonRun.Kind.MIGRATION),
    ).select_related("subject__upstream_release").order_by("-pk")
    latest = {}
    for run in current_runs:
        latest.setdefault(run.subject_id, run)
    queue = []
    for candidate in candidates:
        run = latest.get(candidate.pk)
        queue.append({
            "candidate": candidate, "run": run,
            "review": review_summary(run, report) if run else None,
        })
    return render(request, "reports/releases.html", {
        "report": report, "section": "releases",
        "can_publish": has_role(request.user, report, (PUBLISHER,)),
        "approved": report.releases.filter(approved=True).select_related("upstream_release__report").order_by("-pk"),
        "shared_releases": shared.order_by("-pk")[:20] if can_queue else [],
        "can_queue": can_queue,
        "events": report.publication_events.select_related("release", "prior", "actor").order_by("-version")[:30],
        "queue": queue,
        "can_compare": has_role(request.user, report, (ANALYST, REVIEWER, PUBLISHER)),
        "workspace_is_public": bool(report.current_release_id and report.public_current_release_id == report.current_release_id),
    })


@login_required
@never_cache
@require_POST
def publish_release(request, report_id, comparison_id):
    report = workspace_report(request.user, report_id, (PUBLISHER,))
    get_object_or_404(report.comparisons, pk=comparison_id)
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


@login_required
@never_cache
@require_POST
def queue_shared_release(request, report_id):
    report = workspace_report(request.user, report_id, (ANALYST, PUBLISHER))
    release_id = request.POST.get("release_id", "")
    if not 0 < len(release_id) <= 50:
        messages.error(request, "Choose an approved source release.")
        return redirect("releases", report.slug)
    try:
        job = queue_shared_snapshot(report, release_id, actor=request.user)
    except ValidationFailure as exc:
        messages.error(request, str(exc))
        return redirect("releases", report.slug)
    return redirect("import-job", report.slug, job.pk)
