from hashlib import sha256

from django.db import transaction

from .exports import export_csv
from .models import ComparisonRun, DatasetRelease, Finding, Membership, PublicationEvent, ReleaseNote, Report


class PublicationConflict(ValueError):
    pass


def verify_export(release):
    rows = release.observations.order_by("pk")
    data = bytes(release.export_csv)
    if (
        not rows.exists()
        or sha256(data).hexdigest() != release.export_sha256
        or data != export_csv(rows, release.release_id)
    ):
        raise PublicationConflict("The materialised export failed verification.")


def lock_report(report, actor):
    locked = Report.objects.select_for_update().get(pk=report.pk)
    if not actor.is_superuser and not Membership.objects.filter(
        user=actor, organisation=locked.organisation, role=Membership.Role.PUBLISHER,
    ).exists():
        raise PublicationConflict("Publishing requires a current publisher membership.")
    return locked


def publication_event(report, release, revision, actor, reason, action, comparison=None):
    event = PublicationEvent.objects.create(
        report=report, action=action, prior_id=report.current_release_id, release=release,
        comparison=comparison, note_revision=revision, actor=actor, reason=reason,
        version=report.publication_version + 1,
    )
    report.current_release = release
    report.publication_version = event.version
    if report.public_demo and release.public_demo:
        report.public_current_release = release
    report.save(update_fields=["current_release", "public_current_release", "publication_version"])
    return event


@transaction.atomic
def publish(report, comparison_id, actor, note_text):
    report = lock_report(report, actor)
    comparison = report.comparisons.filter(pk=comparison_id).first()
    if comparison and comparison.kind == ComparisonRun.Kind.MIGRATION:
        # A report's first release has nothing to compare against, so it is approved from a
        # reconciliation of every configured figure against the original workflow.
        if report.current_release_id is not None or comparison.baseline_id != comparison.subject_id:
            raise PublicationConflict("Compare the candidate with the current release before publication.")
        reconciled = {
            (row.academic_year, row.study_level) for row in comparison.findings.filter(kind=Finding.Kind.METRIC)
        }
        configured = {(metric.academic_year, metric.study_level) for metric in report.metrics.all()}
        if not configured or reconciled != configured:
            raise PublicationConflict("Reconcile every configured figure before the first publication.")
    elif comparison is None or comparison.baseline_id != report.current_release_id:
        raise PublicationConflict("The current release changed. Compare again before publication.")
    if comparison.baseline_version != report.publication_version:
        raise PublicationConflict("The current release changed. Compare again before publication.")
    release = report.releases.select_for_update().filter(pk=comparison.subject_id).exclude(import_job__isnull=True).first()
    if release is None or release.approved or release.withdrawn:
        raise PublicationConflict("This candidate is no longer eligible for publication.")
    if release.upstream_release_id and not DatasetRelease.objects.select_for_update().filter(
        pk=release.upstream_release_id, approved=True, withdrawn=False,
    ).exists():
        raise PublicationConflict("The upstream release was withdrawn. Select an eligible source snapshot.")
    if comparison.findings.filter(outcome=ComparisonRun.Outcome.BLOCKED).exists():
        raise PublicationConflict("Resolve the blocked findings before publication.")
    if comparison.findings.filter(outcome=ComparisonRun.Outcome.REVIEW, decision__isnull=True).exists():
        raise PublicationConflict("Review each changed finding before publication.")
    verify_export(release)
    note = ReleaseNote.objects.create(release=release, text=note_text)
    revision = note.save_revision(user=actor)
    release.approved = True
    release.save(update_fields=["approved"])
    return publication_event(
        report, release, revision, actor, note_text, PublicationEvent.Action.PUBLISH, comparison,
    )


@transaction.atomic
def rollback(report, release_id, expected_version, actor, reason):
    report = lock_report(report, actor)
    if report.publication_version != expected_version:
        raise PublicationConflict("The current release changed. Reload the release history.")
    release = report.releases.select_for_update().filter(
        release_id=release_id, approved=True, withdrawn=False,
    ).exclude(pk=report.current_release_id).first()
    if release is None:
        raise PublicationConflict("The selected release is unavailable for rollback.")
    public_is_current = report.public_current_release_id == report.current_release_id
    if public_is_current and not release.public_demo:
        raise PublicationConflict("Roll back the public release to an eligible public snapshot.")
    verify_export(release)
    original = release.publication_events.filter(action=PublicationEvent.Action.PUBLISH).first()
    if original:
        revision = original.note_revision
    else:
        note, _ = ReleaseNote.objects.get_or_create(release=release, defaults={"text": release.source_notes})
        revision = note.save_revision(user=actor)
    return publication_event(report, release, revision, actor, reason, PublicationEvent.Action.ROLLBACK)


@transaction.atomic
def withdraw(report, release_id, expected_version, actor, reason):
    report = lock_report(report, actor)
    if report.publication_version != expected_version:
        raise PublicationConflict("The release history changed. Reload it before withdrawing.")
    release = report.releases.select_for_update().filter(
        release_id=release_id, approved=True, withdrawn=False,
    ).first()
    if release is None or release.pk in (report.current_release_id, report.public_current_release_id):
        raise PublicationConflict("Restore an eligible snapshot before withdrawing an active release.")
    original = release.publication_events.filter(action=PublicationEvent.Action.PUBLISH).first()
    if original:
        revision = original.note_revision
    else:
        note, _ = ReleaseNote.objects.get_or_create(release=release, defaults={"text": release.source_notes})
        revision = note.save_revision(user=actor)
    event = PublicationEvent.objects.create(
        report=report, action=PublicationEvent.Action.WITHDRAW, prior_id=report.current_release_id,
        release=release, note_revision=revision, actor=actor, reason=reason,
        version=report.publication_version + 1,
    )
    release.withdrawn = True
    release.save(update_fields=["withdrawn"])
    report.publication_version = event.version
    report.save(update_fields=["publication_version"])
    return event
