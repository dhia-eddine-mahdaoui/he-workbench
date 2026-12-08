import json
from functools import wraps

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import reverse
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .access import ANALYST, PUBLISHER, REVIEWER, workspace_report
from .comparison_views import BaselineForm, ReviewForm, reconcilable
from .comparisons import compare_releases, reconcile
from .import_views import ProvenanceForm, UploadForm
from .imports import (
    DEFAULT_CONTRACT, MAX_BYTES, PROVENANCE_FIELDS, ValidationFailure, check_mapping, csv_rows,
    default_mapping, load_contract, queue_import, save_source,
)
from .models import ComparisonRun, ImportJob, ReviewDecision
from .publication import PublicationConflict, publish, rollback
from .publication_views import PublicationForm, RollbackForm

EDITORS = (ANALYST, PUBLISHER)
REVIEWERS = (REVIEWER, PUBLISHER)


def workflow_endpoint(methods, parsers=None):
    def decorate(function):
        @wraps(function)
        def checked(request, *args, **kwargs):
            try:
                return function(request, *args, **kwargs)
            except ValidationFailure as exc:
                raise ValidationError({"detail": str(exc)}) from exc
            except PublicationConflict as exc:
                return Response({"detail": str(exc)}, status=409)

        if parsers:
            checked = parser_classes(parsers)(checked)
        return api_view(methods)(permission_classes([IsAuthenticated])(checked))

    return decorate


def import_record(job):
    return {
        "id": job.pk, "state": job.state, "attempts": job.attempts, "label": job.label,
        "error": job.error, "candidate_release": job.candidate.release_id if job.candidate else None,
        "source_sha256": job.source.sha256, "contract_revision": job.contract_revision,
        "mapping_revision": job.mapping.revision,
        **{name: getattr(job, name) for name in PROVENANCE_FIELDS},
        "submitted_by": job.submitted_by.get_username() if job.submitted_by else None,
    }


def comparison_record(run):
    return {
        "id": run.pk, "kind": run.kind, "outcome": run.outcome,
        "baseline": run.baseline.release_id, "subject": run.subject.release_id,
    }


@workflow_endpoint(["POST"], [MultiPartParser])
def create_import(request, report_id):
    report = workspace_report(request.user, report_id, EDITORS)
    form = UploadForm(request.data, request.FILES)
    if not form.is_valid():
        raise ValidationError(form.errors)
    label = request.data.get("label", "").strip()
    if not 0 < len(label) <= 120:
        raise ValidationError({"label": "Enter a release label up to 120 characters."})
    upload = form.cleaned_data["source_file"]
    contents = upload.read(MAX_BYTES + 1)
    headers, _, _ = csv_rows(contents)
    contract = load_contract(request.data.get("contract_revision") or DEFAULT_CONTRACT)
    provenance = ProvenanceForm(request.data)
    if not provenance.is_valid():
        raise ValidationError(provenance.errors)
    mapping = {field: header for field, header in default_mapping(contract, headers).items() if header}
    if request.data.get("mapping"):
        try:
            mapping = json.loads(request.data["mapping"])
        except ValueError as exc:
            raise ValidationError({"mapping": "Send a JSON object of field and header names."}) from exc
        if not isinstance(mapping, dict) or not all(isinstance(value, str) for value in mapping.values()):
            raise ValidationError({"mapping": "Send a JSON object of field and header names."})
    check_mapping(contract, headers, mapping)
    source = save_source(report, upload.name, contents)
    job = queue_import(source, contract, mapping, "", label, actor=request.user, provenance=provenance.cleaned_data)
    return Response(
        import_record(job), status=202,
        headers={"Location": reverse("api-import", args=[job.pk]), "Cache-Control": "private, no-store"},
    )


@workflow_endpoint(["GET"])
def get_import(request, job_id):
    job = get_object_or_404(
        ImportJob.objects.select_related("source__report", "mapping", "candidate", "submitted_by"), pk=job_id,
    )
    workspace_report(request.user, job.source.report.slug, (ANALYST, REVIEWER, PUBLISHER))
    return Response(import_record(job), headers={"Cache-Control": "private, no-store"})


@workflow_endpoint(["POST"])
def create_comparison(request, report_id):
    report = workspace_report(request.user, report_id, (ANALYST, REVIEWER, PUBLISHER))
    release_id = request.data.get("release_id")
    kind = request.data.get("kind")
    if not isinstance(release_id, str):
        raise ValidationError({"release_id": "Provide the release ID."})
    if kind == ComparisonRun.Kind.RELEASE:
        baseline = get_object_or_404(report.releases, pk=report.current_release_id, approved=True)
        candidate = get_object_or_404(
            report.releases, release_id=release_id, approved=False, withdrawn=False, import_job__isnull=False,
        )
        run = compare_releases(report, baseline, candidate, request.user)
    elif kind == ComparisonRun.Kind.MIGRATION:
        release = get_object_or_404(reconcilable(report), release_id=release_id)
        levels = list(release.observations.order_by().values_list("study_level", flat=True).distinct())
        metrics = list(report.metrics.all())
        original = request.data.get("expected")
        if not metrics or not isinstance(original, list) or not all(isinstance(item, dict) for item in original):
            raise ValidationError({"expected": "Provide original values for the report's metric IDs."})
        indexed = {str(item.get("metric_id")): item for item in original}
        form_data = {"verified_release": request.data.get("verified_release") is True}
        for metric in metrics:
            item = indexed.get(str(metric.pk), {})
            form_data.update({
                f"value_{metric.pk}": item.get("value"),
                f"level_{metric.pk}": item.get("rebuilt_level") or metric.study_level,
                f"tolerance_{metric.pk}": item.get("tolerance", 0),
                f"equivalence_{metric.pk}": item.get("equivalence", ""),
            })
        form = BaselineForm(metrics, levels, form_data)
        if not form.is_valid():
            raise ValidationError(form.errors)
        run = reconcile(report, release, request.user, form.expected())
    else:
        raise ValidationError({"kind": "Choose migration or release."})
    return Response(
        comparison_record(run), status=201,
        headers={"Location": reverse("api-comparison", args=[run.pk]), "Cache-Control": "private, no-store"},
    )


def authorised_comparison(user, comparison_id, roles=()):
    run = get_object_or_404(ComparisonRun.objects.select_related("report", "baseline", "subject"), pk=comparison_id)
    workspace_report(user, run.report.slug, roles)
    return run


@workflow_endpoint(["GET"])
def get_comparison(request, comparison_id):
    run = authorised_comparison(request.user, comparison_id)
    last_id = request.query_params.get("after", "0")
    if not last_id.isdecimal() or len(last_id) > 18:
        raise ValidationError({"after": "Provide a numeric finding ID."})
    rows = list(run.findings.filter(pk__gt=int(last_id)).order_by("pk").values(
        "id", "kind", "outcome", "academic_year", "study_level", "expected", "actual", "difference",
        "source", "reason", "decision__reason",
    )[:101])
    return Response(comparison_record(run) | {
        "findings": rows[:100], "after": rows[99]["id"] if len(rows) > 100 else None,
    }, headers={"Cache-Control": "private, no-store"})


@workflow_endpoint(["POST"])
@transaction.atomic
def create_decision(request, comparison_id):
    run = authorised_comparison(request.user, comparison_id, REVIEWERS)
    if run.kind != ComparisonRun.Kind.RELEASE or run.subject.approved:
        raise PublicationConflict("Only pending release comparisons accept decisions.")
    finding_id = request.data.get("finding_id")
    if not isinstance(finding_id, int):
        raise ValidationError({"finding_id": "Provide an integer finding ID."})
    finding = get_object_or_404(run.findings.select_for_update(), pk=finding_id, outcome=ComparisonRun.Outcome.REVIEW)
    form = ReviewForm(request.data)
    if not form.is_valid():
        raise ValidationError(form.errors)
    decision, created = ReviewDecision.objects.get_or_create(
        finding=finding, defaults={"reviewer": request.user, "reason": form.cleaned_data["reason"]},
    )
    return Response({"id": decision.pk, "reason": decision.reason}, status=201 if created else 200)


def publication_record(event):
    return {"id": event.pk, "release_id": event.release.release_id, "version": event.version, "action": event.action}


@workflow_endpoint(["POST"])
def publish_release(request, report_id):
    report = workspace_report(request.user, report_id, (PUBLISHER,))
    comparison_id = request.data.get("comparison_id")
    if not isinstance(comparison_id, int):
        raise ValidationError({"comparison_id": "Provide an integer comparison ID."})
    form = PublicationForm(request.data)
    if not form.is_valid():
        raise ValidationError(form.errors)
    return Response(publication_record(publish(report, comparison_id, request.user, form.cleaned_data["notes"])), status=201)


@workflow_endpoint(["POST"])
def rollback_release(request, report_id):
    report = workspace_report(request.user, report_id, (PUBLISHER,))
    release_id = request.data.get("release_id")
    if not isinstance(release_id, str):
        raise ValidationError({"release_id": "Provide the release ID."})
    form = RollbackForm(request.data)
    if not form.is_valid():
        raise ValidationError(form.errors)
    event = rollback(report, release_id, form.cleaned_data["version"], request.user, form.cleaned_data["reason"])
    return Response(publication_record(event), status=201)
