from hashlib import sha256

from django.db import transaction

from .exports import export_csv
from .models import DatasetRelease, MetricDefinition, Observation, Report, ReportInventory


class ReportCreationError(ValueError):
    pass


@transaction.atomic
def create_empty_report(slug, title, organisation, definitions, *, owner=None, filters=None, source=None):
    keys = [(item["academic_year"], item["study_level"]) for item in definitions]
    if not keys or len(set(keys)) != len(keys):
        raise ReportCreationError("Configure at least one distinct metric.")
    report, created = Report.objects.get_or_create(slug=slug, defaults={"organisation": organisation, "title": title})
    if not created:
        raise ReportCreationError("A report already uses this URL. Choose a different name.")
    MetricDefinition.objects.bulk_create([
        MetricDefinition(report=report, position=position, **fields)
        for position, fields in enumerate(definitions, 1)
    ])
    ReportInventory.objects.create(
        report=report, owner=owner or organisation.name, source=source or "Original report export",
        refresh_process="Import the original export and reconcile it before the first publication.",
        filters=filters or "Exact published rows from the configured metrics.",
    )
    return report


@transaction.atomic
def create_report_from_release(source, slug, title, organisation, definitions, *, owner=None, filters=None):
    source = DatasetRelease.objects.select_for_update().filter(pk=source.pk, approved=True, withdrawn=False).first()
    if source is None:
        raise ReportCreationError("Choose a release that is still approved.")
    if source.report.organisation_id != organisation.pk and not (source.public_demo and source.report.public_demo):
        raise ReportCreationError("This organisation cannot reuse a private release from another workspace.")

    expected = {(row.academic_year, row.study_level) for row in source.observations.all()}
    keys = [(item["academic_year"], item["study_level"]) for item in definitions]
    if not keys or len(set(keys)) != len(keys) or not set(keys) <= expected:
        raise ReportCreationError("Each metric must identify a distinct observation in the source snapshot.")
    report, created = Report.objects.get_or_create(
        slug=slug, defaults={"organisation": organisation, "title": title, "data_source_report": source.report},
    )
    if not created:
        raise ReportCreationError("A report already uses this URL. Choose a different name.")
    rows = [Observation(
        academic_year=row.academic_year, study_level=row.study_level,
        observation_status=row.observation_status, value=row.value,
    ) for row in source.observations.order_by("pk")]
    release_id = source.release_id
    contents = export_csv(rows, release_id)
    release = DatasetRelease.objects.create(
        report=report, release_id=release_id, label=source.label, approved=True, upstream_release=source,
        source_url=source.source_url, source_file_name=source.source_file_name,
        source_file_sha256=source.source_file_sha256, source_notes=source.source_notes,
        source_references=source.source_references, contract_revision=source.contract_revision,
        mapping_revision=source.mapping_revision, export_csv=contents,
        export_sha256=sha256(contents).hexdigest(),
    )
    for row in rows:
        row.release = release
    Observation.objects.bulk_create(rows, batch_size=1000)
    MetricDefinition.objects.bulk_create([
        MetricDefinition(report=report, position=position, **fields)
        for position, fields in enumerate(definitions, 1)
    ])
    ReportInventory.objects.create(
        report=report, owner=owner or organisation.name,
        source=f"{source.report.title} · {source.release_id}",
        refresh_process="Review the next approved source snapshot before publishing.",
        filters=filters or "Exact published rows from the configured metrics.",
    )
    report.current_release = release
    report.save(update_fields=["current_release"])
    return report
