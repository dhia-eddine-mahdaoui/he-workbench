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
from .baselines import MAX_BASELINE_BYTES, baseline_csv, baseline_template
from .comparisons import compare_releases, dependent_report_impacts, reconcile
from .imports import ValidationFailure
from .review_brief import ai_available
from .review_summary import review_summary
from .models import ComparisonRun, Finding, ImportJob, ReportInventory, ReviewDecision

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
        "tableau_inventory": report.tableau_inventories.filter(
            reviewed_at__isnull=False,
        ).select_related("reviewed_by").order_by("-reviewed_at").first() if editable else None,
        "section": "comparisons",
    })


class BaselineForm(forms.Form):
    verified_release = forms.BooleanField(label="The original workflow used the same release shown above.")

    def __init__(self, metrics, levels, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.metrics = metrics
        field_order = []
        for metric in metrics:
            value_key, level_key, tolerance_key, equivalence_key = (
                f"{field}_{metric.pk}" for field in ("value", "level", "tolerance", "equivalence")
            )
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
            self.fields[equivalence_key] = forms.CharField(
                max_length=2000, required=False, widget=forms.Textarea(attrs={"rows": 2}),
                label=f"Definition equivalence for {label}",
                help_text="Required only when the rebuilt level differs. "
                "Explain why both definitions count the same population.",
            )
            field_order.extend((value_key, level_key, tolerance_key, equivalence_key))
        self.order_fields([*field_order, "verified_release"])

    def clean(self):
        cleaned = super().clean()
        for metric in self.metrics:
            level = cleaned.get(f"level_{metric.pk}")
            if level and level != metric.study_level and not cleaned.get(f"equivalence_{metric.pk}", "").strip():
                self.add_error(
                    f"equivalence_{metric.pk}",
                    f"Explain why {level} is equivalent to {metric.study_level}, or select {metric.study_level}.",
                )
        return cleaned

    def expected(self):
        return [{
            "academic_year": metric.academic_year, "study_level": metric.study_level,
            "value": self.cleaned_data[f"value_{metric.pk}"],
            "rebuilt_level": self.cleaned_data[f"level_{metric.pk}"],
            "tolerance": self.cleaned_data[f"tolerance_{metric.pk}"],
            "equivalence": self.cleaned_data[f"equivalence_{metric.pk}"].strip(),
        } for metric in self.metrics]


def reconcilable(report):
    """Approved releases, and imported candidates that can be checked before their first review."""
    return report.releases.filter(withdrawn=False).filter(
        Q(approved=True) | Q(import_job__state=ImportJob.State.SUCCEEDED),
    )


class BaselineUploadForm(forms.Form):
    baseline = forms.FileField(
        label="Original report CSV", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}),
        help_text="Use the template’s four columns. Comparisons use exact equality.",
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def reconcile_report(request, report_id, release_id):
    report = workspace_report(request.user, report_id, EDITORS)
    release = get_object_or_404(reconcilable(report), release_id=release_id)
    metrics = list(report.metrics.all())
    if request.method == "GET" and request.GET.get("template") == "csv":
        return HttpResponse(baseline_template(release.release_id, metrics), content_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{report.slug}-baseline.csv"',
        })
    levels = list(release.observations.order_by().values_list("study_level", flat=True).distinct())
    uploading = request.method == "POST" and request.POST.get("mode") == "csv"
    form = BaselineForm(metrics, levels, request.POST if request.method == "POST" and not uploading else None)
    upload_form = BaselineUploadForm(request.POST if uploading else None, request.FILES if uploading else None)
    expected = None
    if uploading and upload_form.is_valid() and metrics:
        baseline = upload_form.cleaned_data["baseline"]
        try:
            expected = baseline_csv(
                baseline.read(MAX_BASELINE_BYTES + 1), baseline.name, release.release_id, metrics,
            )
        except ValidationFailure as exc:
            upload_form.add_error("baseline", str(exc))
    elif request.method == "POST" and not uploading and form.is_valid() and metrics:
        expected = form.expected()
    if expected:
        comparison = reconcile(report, release, request.user, expected)
        return redirect("comparison", report.slug, comparison.pk)
    return render(request, "reports/reconcile.html", {
        "report": report, "release": release, "form": form, "upload_form": upload_form,
        "section": "comparisons",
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
    summary = review_summary(comparison, report)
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
        "dependent_impacts": dependent_report_impacts(report, comparison.subject)
        if comparison.kind == ComparisonRun.Kind.RELEASE else [],
        "review": summary,
        "review_open": summary["state"] in {"review", "blocked"},
        "can_prepare": has_role(request.user, report, EDITORS),
        "ai_available": ai_available() and has_role(request.user, report, EDITORS),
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
