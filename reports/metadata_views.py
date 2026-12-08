from hashlib import sha256

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .access import ANALYST, PUBLISHER, REVIEWER, workspace_report
from .imports import ValidationFailure
from .models import TableauInventory
from .tableau import MAX_TWB_SIZE, inspect_workbook

INVENTORY_ROLES = (ANALYST, REVIEWER, PUBLISHER)


class TableauForm(forms.Form):
    workbook = forms.FileField(
        label="Tableau workbook (.twb)", widget=forms.ClearableFileInput(attrs={"accept": ".twb"}),
        help_text="Upload the uncompressed workbook definition. Maximum 2 MB.",
    )


class TableauReviewForm(forms.Form):
    notes = forms.CharField(
        label="Review notes", max_length=2000, widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Record the fields or calculations that still need to be rebuilt or reconciled.",
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def tableau_inventory(request, report_id):
    report = workspace_report(request.user, report_id, INVENTORY_ROLES)
    form = TableauForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        workbook = form.cleaned_data["workbook"]
        contents = workbook.read(MAX_TWB_SIZE + 1)
        try:
            extracted = inspect_workbook(contents)
        except ValidationFailure as exc:
            form.add_error("workbook", str(exc))
        else:
            entry, _ = report.tableau_inventories.get_or_create(
                workbook_sha256=sha256(contents).hexdigest(),
                defaults={
                    "workbook_name": workbook.name[:160], "extracted": extracted, "captured_by": request.user,
                },
            )
            return redirect("tableau-entry", report.slug, entry.pk)
    return render(request, "reports/tableau.html", {
        "report": report, "form": form, "entries": report.tableau_inventories.order_by("-pk")[:20],
        "section": "comparisons",
    })


def render_tableau_entry(request, report, entry, review_form=None):
    return render(request, "reports/tableau_entry.html", {
        "report": report, "entry": entry, "section": "comparisons",
        "result": entry.extracted, "review_form": review_form or TableauReviewForm(),
    })


@login_required
@never_cache
@require_safe
def tableau_entry(request, report_id, entry_id):
    report = workspace_report(request.user, report_id, INVENTORY_ROLES)
    entry = get_object_or_404(report.tableau_inventories.select_related("captured_by", "reviewed_by"), pk=entry_id)
    return render_tableau_entry(request, report, entry)


@login_required
@never_cache
@require_POST
def review_tableau_entry(request, report_id, entry_id):
    report = workspace_report(request.user, report_id, INVENTORY_ROLES)
    entry = get_object_or_404(report.tableau_inventories, pk=entry_id)
    if entry.reviewed_at:
        return redirect("tableau-entry", report.slug, entry.pk)
    form = TableauReviewForm(request.POST)
    if not form.is_valid():
        return render_tableau_entry(request, report, entry, form)
    changed = TableauInventory.objects.filter(pk=entry.pk, reviewed_at__isnull=True).update(
        reviewed_at=timezone.now(), reviewed_by=request.user, review_notes=form.cleaned_data["notes"],
    )
    if changed:
        messages.success(request, "Tableau inventory reviewed.")
    return redirect("tableau-entry", report.slug, entry.pk)
