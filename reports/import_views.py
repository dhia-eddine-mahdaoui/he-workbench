import requests
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .access import ANALYST, IMPORT_VIEWERS, PUBLISHER, workspace_report
from .imports import (
    MAX_ATTEMPTS, MAX_BYTES, PROVENANCE_FIELDS, ValidationFailure, available_contracts, check_mapping,
    default_mapping, load_contract, preview_csv, queue_import, save_source, source_contents,
)
from .models import ImportJob
from .mapping_suggestions import DEFINITIONS, ai_enabled, suggest_mapping

EDITORS = (ANALYST, PUBLISHER)
FIELD_LABELS = {
    "academic_year": "Academic year", "study_level": "Level of study",
    "value": "Enrolment count", "observation_status": "Observation status",
}


class UploadForm(forms.Form):
    source_file = forms.FileField(
        label="CSV file", help_text="A comma-separated file up to 5 MB.",
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}),
    )

    def clean_source_file(self):
        upload = self.cleaned_data["source_file"]
        if upload.size > MAX_BYTES:
            raise forms.ValidationError("Choose a CSV no larger than 5 MB.")
        return upload


class ProvenanceForm(forms.Form):
    source_url = forms.URLField(
        label="Source URL", max_length=2000, required=False, assume_scheme="https",
        help_text="Where the original export was published or downloaded.",
    )
    publication_id = forms.CharField(
        label="Publication identifier", max_length=120, required=False,
        help_text="Example: SB273 Figure 3, or the legacy report’s ID.",
    )
    methodology_url = forms.URLField(
        label="Methodology reference", max_length=2000, required=False, assume_scheme="https",
        help_text="Definitions, filters or quality notes that affect how the figures are read.",
    )


class MappingForm(ProvenanceForm):
    release_label = forms.CharField(max_length=120, help_text="Example: HE enrolments 2025/26")
    profile_name = forms.CharField(
        max_length=80, required=False, help_text="Save this mapping under this name for future files.",
    )

    def __init__(self, headers, contract, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.headers = headers
        self.contract = contract
        for field in contract.fields:
            self.fields[field] = forms.ChoiceField(
                label=FIELD_LABELS[field], choices=[("", "Choose a column"), *((header, header) for header in headers)],
                required=field in contract.required_fields,
            )
        self.order_fields([*contract.fields, "release_label", "profile_name", *PROVENANCE_FIELDS])

    def clean(self):
        cleaned = super().clean()
        if not self.errors:
            mapping = {name: cleaned[name] for name in self.contract.fields if cleaned.get(name)}
            try:
                check_mapping(self.contract, self.headers, mapping)
            except ValidationFailure as exc:
                raise forms.ValidationError(str(exc)) from exc
        return cleaned


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def imports(request, report_id, new_import=False):
    uploading = new_import or request.method == "POST"
    report = workspace_report(request.user, report_id, EDITORS if uploading else IMPORT_VIEWERS)
    can_upload = request.user.is_superuser or report.organisation.memberships.filter(
        user=request.user, role__in=EDITORS,
    ).exists()
    form = UploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if form.is_valid():
            upload = form.cleaned_data["source_file"]
            try:
                source = save_source(report, upload.name, upload.read(MAX_BYTES + 1))
            except ValidationFailure as exc:
                form.add_error("source_file", str(exc))
            else:
                return redirect("map-source", report.slug, source.pk)
    if uploading:
        return render(request, "reports/new_import.html", {
            "report": report, "form": form, "section": "imports",
        })
    jobs = ImportJob.objects.filter(source__report=report).select_related("source", "candidate").order_by("-pk")[:30]
    return render(request, "reports/imports.html", {
        "report": report, "jobs": jobs, "can_upload": can_upload, "section": "imports",
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def map_source(request, report_id, source_id):
    report = workspace_report(request.user, report_id, EDITORS)
    source = get_object_or_404(report.source_files, pk=source_id)
    contracts = available_contracts()
    selected = request.POST.get("contract") or request.GET.get("contract")
    contract = next((option for option in contracts if option.revision == selected), contracts[0])
    try:
        headers, encoding, sample, error = preview_csv(source_contents(source))
    except ValidationFailure as exc:
        return render(request, "reports/map_source.html", {
            "report": report, "source": source, "fatal_error": str(exc), "section": "imports",
        })
    profiles = report.mapping_revisions.filter(contract_revision=contract.revision).exclude(label="").order_by("-pk")
    profile = profiles.filter(pk=request.GET["profile"]).first() if request.GET.get("profile", "").isdigit() else None
    initial = default_mapping(contract, headers)
    if profile:
        initial.update({field: name for field, name in profile.fields.items() if name in headers})
    action = request.POST.get("suggestion_field")
    suggestion = None
    if action in contract.fields and ai_enabled() and not request.POST.get(action):
        choices = {name: request.POST.get(name, "") for name in contract.fields}
        available = [header for header in headers if header not in choices.values()]
        try:
            suggested_header = suggest_mapping(contract, action, available)
        except (ValueError, requests.RequestException):
            messages.error(request, "The mapping service is temporarily unavailable.")
        else:
            if suggested_header:
                suggestion = {"field": FIELD_LABELS[action], "header": suggested_header, "definition": DEFINITIONS[action]}
            else:
                messages.info(request, "No unambiguous mapping was suggested.")
        initial.update(choices)
        initial.update({
            name: request.POST.get(name, "") for name in ("release_label", "profile_name", *PROVENANCE_FIELDS)
        })
    form = MappingForm(
        headers, contract, request.POST if request.method == "POST" and not action else None, initial=initial,
    )
    if request.method == "POST" and not action and form.is_valid():
        mapping = {name: form.cleaned_data[name] for name in contract.fields if form.cleaned_data.get(name)}
        job = queue_import(
            source, contract, mapping, form.cleaned_data["profile_name"], form.cleaned_data["release_label"],
            actor=request.user, provenance={name: form.cleaned_data[name] for name in PROVENANCE_FIELDS},
        )
        return redirect("import-job", report.slug, job.pk)
    return render(request, "reports/map_source.html", {
        "report": report, "source": source, "headers": headers, "encoding": encoding.upper(),
        "sample": sample, "preview_error": error, "profiles": profiles, "form": form, "section": "imports",
        "suggestion": suggestion, "ai_enabled": ai_enabled(), "contract_fields": contract.fields,
        "contract": contract, "contracts": contracts,
    })


@login_required
@never_cache
@require_http_methods(["GET", "HEAD"])
def import_job(request, report_id, job_id):
    report = workspace_report(request.user, report_id, IMPORT_VIEWERS)
    job = get_object_or_404(
        ImportJob.objects.select_related("source", "candidate", "mapping__accepted_by", "submitted_by"), pk=job_id, source__report=report,
    )
    can_edit = request.user.is_superuser or report.organisation.memberships.filter(
        user=request.user, role__in=EDITORS,
    ).exists()
    return render(request, "reports/import_job.html", {
        "report": report, "job": job, "section": "imports",
        "can_retry": can_edit and job.state == ImportJob.State.FAILED and job.attempts < MAX_ATTEMPTS,
        "can_edit": can_edit,
    })


@login_required
@never_cache
@require_POST
def retry_import(request, report_id, job_id):
    report = workspace_report(request.user, report_id, EDITORS)
    get_object_or_404(ImportJob, pk=job_id, source__report=report)
    changed = ImportJob.objects.filter(
        pk=job_id, state=ImportJob.State.FAILED, attempts__lt=MAX_ATTEMPTS,
    ).update(state=ImportJob.State.QUEUED, error="", started_at=None, finished_at=None)
    if changed:
        messages.success(request, "Import queued for retry.")
    return redirect("import-job", report.slug, job_id)
