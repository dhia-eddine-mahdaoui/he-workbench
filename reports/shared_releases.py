from django.db import transaction
from django.db.models import Q

from .imports import ValidationFailure, load_contract, queue_import, save_source
from .models import DatasetRelease, Report


def visible_shared_releases(report):
    if report.data_source_report_id is None:
        return DatasetRelease.objects.none()
    return DatasetRelease.objects.filter(
        report_id=report.data_source_report_id, approved=True, withdrawn=False,
    ).filter(
        Q(report__organisation_id=report.organisation_id)
        | Q(report__public_demo=True, public_demo=True)
    )


@transaction.atomic
def queue_shared_snapshot(report, release_id, *, actor=None):
    report = Report.objects.select_for_update().get(pk=report.pk)
    release = visible_shared_releases(report).select_for_update(of=("self",)).filter(release_id=release_id).first()
    if release is None:
        raise ValidationFailure("That source release is no longer available to this report.")
    if report.releases.filter(upstream_release=release, approved=True, withdrawn=False).exists():
        raise ValidationFailure("This report already has an approved snapshot of that source release.")
    if report.source_files.filter(sha256=release.export_sha256, upstream_release__isnull=True, jobs__isnull=False).exists():
        raise ValidationFailure("These bytes were already imported directly. Review the existing import.")
    contract = load_contract(release.contract_revision)
    mapping = {field: field for field in contract.fields}
    source = save_source(
        report, f"{release_id}.csv", bytes(release.export_csv), upstream_release=release,
    )
    return queue_import(
        source, contract, mapping, "Shared normalized snapshot", release.label, actor=actor,
    )
