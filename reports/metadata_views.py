from django import forms
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .access import ANALYST, PUBLISHER, REVIEWER, workspace_report
from .imports import ValidationFailure
from .tableau import MAX_TWB_SIZE, inspect_workbook


class TableauForm(forms.Form):
    workbook = forms.FileField(
        label="Tableau workbook (.twb)", widget=forms.ClearableFileInput(attrs={"accept": ".twb"}),
        help_text="Upload the uncompressed workbook definition. Maximum 2 MB.",
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def tableau_inventory(request, report_id):
    report = workspace_report(request.user, report_id, (ANALYST, REVIEWER, PUBLISHER))
    form = TableauForm(request.POST or None, request.FILES or None)
    result = None
    if request.method == "POST" and form.is_valid():
        try:
            result = inspect_workbook(form.cleaned_data["workbook"].read(MAX_TWB_SIZE + 1))
        except ValidationFailure as exc:
            form.add_error("workbook", str(exc))
    return render(request, "reports/tableau.html", {"report": report, "form": form, "result": result})
