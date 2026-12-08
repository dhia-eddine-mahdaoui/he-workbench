from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .access import ANALYST, PUBLISHER, REVIEWER, workspace_report
from .comparisons import compare_releases, reconcile
from .models import ComparisonRun, DatasetRelease, Finding, ReportInventory, ReviewDecision

EDITORS = (ANALYST, REVIEWER, PUBLISHER)
DECIDERS = (REVIEWER, PUBLISHER)


def has_role(user, report, roles):
    return user.is_superuser or report.organisation.memberships.filter(user=user, role__in=roles).exists()


class InventoryForm(forms.ModelForm):
    class Meta:
        model = ReportInventory
        fields = ["owner", "source", "refresh_process", "filters"]


class ReviewForm(forms.Form):
    reason = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def comparisons(request, report_id):
    report = workspace_report(request.user, report_id)
    editable = has_role(request.user, report, EDITORS)
    inventory = ReportInventory.objects.filter(report=report).first()
    form = InventoryForm(request.POST or None, instance=inventory)
    if request.method == "POST":
        workspace_report(request.user, report_id, EDITORS)
        if form.is_valid():
            inventory = form.save(commit=False)
            inventory.report = report
            inventory.save()
            messages.success(request, "Report inventory saved.")
            return redirect("comparisons", report.slug)
    return render(request, "reports/comparisons.html", {
        "report": report, "inventory": inventory, "inventory_form": form, "editable": editable,
        "comparisons": report.comparisons.select_related("baseline", "subject").order_by("-pk")[:30],
        "section": "comparisons",
    })


class BaselineForm(forms.Form):
    verified_release = forms.BooleanField(label="The original workflow used the same release shown above.")

    def __init__(self, metrics, levels, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.metrics = metrics
        field_order = []
        for metric in metrics:
            value_key, level_key, tolerance_key = (f"{field}_{metric.pk}" for field in ("value", "level", "tolerance"))
            label = f"{metric.study_level} · {metric.academic_year}"
            self.fields[value_key] = forms.IntegerField(
                min_value=0, max_value=999_999_999_999, label=f"Original value for {label}",
            )
            self.fields[level_key] = forms.ChoiceField(
                label=f"Rebuilt level for {label}", initial=metric.study_level,
                choices=[(level, level) for level in sorted(set(levels) | {metric.study_level})],
            )
            self.fields[tolerance_key] = forms.IntegerField(
                min_value=0, max_value=999_999_999_999, initial=0, label=f"Tolerance for {label}",
            )
            field_order.extend((value_key, level_key, tolerance_key))
        self.order_fields([*field_order, "verified_release"])

    def expected(self):
        return [{
            "academic_year": metric.academic_year, "study_level": metric.study_level,
            "value": self.cleaned_data[f"value_{metric.pk}"],
            "rebuilt_level": self.cleaned_data[f"level_{metric.pk}"],
            "tolerance": self.cleaned_data[f"tolerance_{metric.pk}"],
        } for metric in self.metrics]


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def reconcile_report(request, report_id, release_id):
    report = workspace_report(request.user, report_id, EDITORS)
    release = get_object_or_404(report.releases, release_id=release_id, approved=True)
    levels = list(release.observations.order_by().values_list("study_level", flat=True).distinct())
    metrics = list(report.metrics.all())
    form = BaselineForm(metrics, levels, request.POST or None)
    if request.method == "POST" and form.is_valid() and metrics:
        comparison = reconcile(report, release, request.user, form.expected())
        return redirect("comparison", report.slug, comparison.pk)
    return render(request, "reports/reconcile.html", {
        "report": report, "release": release, "form": form, "section": "comparisons",
    })


@login_required
@never_cache
@require_POST
def compare_candidate(request, report_id, release_id):
    report = workspace_report(request.user, report_id, EDITORS)
    baseline = get_object_or_404(report.releases, pk=report.current_release_id, approved=True)
    candidate = get_object_or_404(report.releases, release_id=release_id, approved=False, import_job__isnull=False)
    comparison = compare_releases(report, baseline, candidate, request.user)
    return redirect("comparison", report.slug, comparison.pk)


@login_required
@never_cache
@require_safe
def comparison_detail(request, report_id, comparison_id):
    report = workspace_report(request.user, report_id)
    comparison = get_object_or_404(
        report.comparisons.select_related("baseline", "subject", "created_by"), pk=comparison_id,
    )
    findings = comparison.findings.select_related("decision").order_by("pk")
    kind = request.GET.get("kind", "")
    outcome = request.GET.get("outcome", "")
    if kind in Finding.Kind.values:
        findings = findings.filter(Q(kind=kind) | Q(source__change_kind=kind))
    if outcome in ComparisonRun.Outcome.values:
        findings = findings.filter(outcome=outcome)
    return render(request, "reports/comparison.html", {
        "report": report, "comparison": comparison, "section": "comparisons",
        "findings": Paginator(findings, 25).get_page(request.GET.get("page")),
        "kind": kind, "outcome": outcome, "kinds": Finding.Kind.choices,
        "outcomes": ComparisonRun.Outcome.choices,
        "can_review": has_role(request.user, report, DECIDERS),
        "can_publish": has_role(request.user, report, (PUBLISHER,)),
        "dependent_reports": report.dependent_reports.filter(organisation=report.organisation).order_by("title"),
        "blocking": comparison.findings.filter(outcome=ComparisonRun.Outcome.BLOCKED).exists(),
        "unreviewed": comparison.findings.filter(outcome=ComparisonRun.Outcome.REVIEW, decision__isnull=True).exists(),
    })


@login_required
@never_cache
@require_POST
@transaction.atomic
def accept_finding(request, report_id, comparison_id, finding_id):
    report = workspace_report(request.user, report_id, DECIDERS)
    comparison = get_object_or_404(report.comparisons, pk=comparison_id, kind=ComparisonRun.Kind.RELEASE)
    finding = get_object_or_404(
        comparison.findings.select_for_update(), pk=finding_id, outcome=ComparisonRun.Outcome.REVIEW,
    )
    if comparison.subject.approved:
        return HttpResponse("This comparison has already been published.", status=409)
    form = ReviewForm(request.POST)
    if form.is_valid():
        ReviewDecision.objects.get_or_create(
            finding=finding, defaults={"reviewer": request.user, "reason": form.cleaned_data["reason"]},
        )
        messages.success(request, "Review decision saved.")
    else:
        messages.error(request, "Enter a review reason of up to 2,000 characters.")
    return redirect("comparison", report.slug, comparison.pk)
