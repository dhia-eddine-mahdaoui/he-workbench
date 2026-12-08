from django.db import transaction

from .imports import load_contract
from .models import ComparisonRun, Finding, Observation

PASS = ComparisonRun.Outcome.PASS
REVIEW = ComparisonRun.Outcome.REVIEW
BLOCKED = ComparisonRun.Outcome.BLOCKED
REPORTED = Observation.Status.REPORTED


def observation_rows(release):
    return {
        (row.academic_year, row.study_level): {"value": row.value, "status": row.observation_status}
        for row in release.observations.all()
    }


def snapshot(row, release):
    return (row | {"release_id": release.release_id}) if row is not None else None


@transaction.atomic
def reconcile(report, release, user, expected):
    source_rows = observation_rows(release)
    findings = []
    for item in expected:
        key = item["academic_year"], item["study_level"]
        lookup_key = item["academic_year"], item.get("rebuilt_level") or item["study_level"]
        row = source_rows.get(lookup_key)
        actual = row["value"] if row and row["status"] == REPORTED else None
        difference = actual - item["value"] if actual is not None else None
        redefined = lookup_key != key
        equivalence = item.get("equivalence", "").strip() if redefined else ""
        if redefined and not equivalence:
            outcome, reason = BLOCKED, (
                f"The rebuilt figure uses {lookup_key[1]} instead of {key[1]}. Matching totals do not show "
                "matching definitions. Rebuild the original filter or record why the definitions are equivalent."
            )
        elif row is None:
            outcome, reason = BLOCKED, "The rebuilt lookup found no observation for the selected filter."
        elif difference is None:
            outcome, reason = BLOCKED, f"The rebuilt observation is {row['status']}."
        elif abs(difference) > item["tolerance"]:
            outcome, reason = BLOCKED, "The figure differs from the original workflow beyond the agreed tolerance."
        elif equivalence:
            outcome, reason = PASS, "The value is within the agreed tolerance under a recorded definition equivalence."
        else:
            outcome, reason = PASS, "The value is within the agreed tolerance."
        findings.append(Finding(
            kind=Finding.Kind.METRIC, outcome=outcome, academic_year=key[0], study_level=key[1],
            expected=item["value"], actual=actual, difference=difference,
            source={
                "baseline": {"release_id": release.release_id, "value": item["value"], "status": "original workflow"},
                "subject": snapshot(row, release),
                "rebuilt_level": lookup_key[1], "tolerance": item["tolerance"], "unit": "enrolments",
                **({"equivalence": equivalence} if equivalence else {}),
                **({"baseline_file": item["baseline_file"]} if "baseline_file" in item else {}),
            },
            reason=reason,
        ))
    return record(report, ComparisonRun.Kind.MIGRATION, release, release, user, findings, expected)


@transaction.atomic
def compare_releases(report, baseline, candidate, user):
    findings = []
    old, new = observation_rows(baseline), observation_rows(candidate)
    old_contract = load_contract(baseline.contract_revision)
    new_contract = load_contract(candidate.contract_revision)
    definition_changes = [
        field for field in ("unit", "population", "key")
        if getattr(old_contract, field) != getattr(new_contract, field)
    ]
    if definition_changes:
        findings.append(Finding(
            kind=Finding.Kind.DEFINITION, outcome=BLOCKED,
            reason="The " + ", ".join(definition_changes) + " changed. Review the report definition before proceeding.",
            source={
                "baseline": {field: getattr(old_contract, field) for field in definition_changes},
                "subject": {field: getattr(new_contract, field) for field in definition_changes},
            },
        ))

    metric_keys = {(metric.academic_year, metric.study_level) for metric in report.metrics.all()}
    for key in sorted(old.keys() | new.keys() | metric_keys):
        previous, current = old.get(key), new.get(key)
        is_metric = key in metric_keys
        if previous == current and not is_metric:
            continue
        if previous is None:
            kind, reason = Finding.Kind.ADDED, "Observation added in the candidate release."
        elif current is None:
            kind, reason = Finding.Kind.REMOVED, "Observation removed in the candidate release."
        elif previous == current:
            kind, reason = Finding.Kind.METRIC, "Observation matches the approved release."
        else:
            kind, reason = Finding.Kind.CHANGED, "Published value or observation status changed."
        change_kind = kind
        previous_value = previous["value"] if previous else None
        current_value = current["value"] if current else None
        comparable = (
            not definition_changes and previous_value is not None and current_value is not None
        )
        outcome = REVIEW if kind != Finding.Kind.METRIC else PASS
        if is_metric:
            if definition_changes or current is None:
                outcome, reason = BLOCKED, "The figure is missing from the candidate or its definition changed."
            elif current["status"] != REPORTED:
                outcome, reason = REVIEW, f"The figure is {current['status']} in the candidate release."
            kind = Finding.Kind.METRIC
        findings.append(Finding(
            kind=kind, outcome=outcome, academic_year=key[0], study_level=key[1],
            expected=previous_value, actual=current_value,
            difference=current_value - previous_value if comparable else None,
            source={"baseline": snapshot(previous, baseline), "subject": snapshot(current, candidate), "change_kind": change_kind},
            reason=reason,
        ))
    return record(report, ComparisonRun.Kind.RELEASE, baseline, candidate, user, findings, [])


def record(report, kind, baseline, subject, user, findings, expected):
    outcomes = {finding.outcome for finding in findings}
    result = BLOCKED if BLOCKED in outcomes else REVIEW if REVIEW in outcomes else PASS
    comparison = ComparisonRun.objects.create(
        report=report, kind=kind, baseline=baseline, subject=subject, created_by=user,
        outcome=result, expected=expected, baseline_version=report.publication_version,
    )
    for finding in findings:
        finding.comparison = comparison
    Finding.objects.bulk_create(findings, batch_size=1000)
    return comparison


def dependent_report_impacts(source_report, candidate):
    dependents = list(
        source_report.dependent_reports.filter(organisation_id=source_report.organisation_id)
        .select_related("current_release").prefetch_related("metrics").order_by("title")
    )
    if not dependents:
        return []
    candidate_rows = observation_rows(candidate)
    candidate_contract = load_contract(candidate.contract_revision)
    baselines = {
        (row.release_id, row.academic_year, row.study_level): {"value": row.value, "status": row.observation_status}
        for row in Observation.objects.filter(
            release_id__in={report.current_release_id for report in dependents if report.current_release_id},
            academic_year__in={metric.academic_year for report in dependents for metric in report.metrics.all()},
            study_level__in={metric.study_level for report in dependents for metric in report.metrics.all()},
        )
    }
    impacts = []
    for report in dependents:
        baseline = report.current_release
        comparable = baseline is not None and definition_matches(load_contract(baseline.contract_revision), candidate_contract)
        figures = []
        for metric in report.metrics.all():
            key = metric.academic_year, metric.study_level
            previous = baselines.get((report.current_release_id, *key))
            current = candidate_rows.get(key)
            if not comparable:
                outcome = "Definition or baseline unavailable for comparison"
            elif not current:
                outcome = "Missing from source candidate"
            elif previous == current:
                outcome = "Unchanged"
            else:
                outcome = "Review required"
            before = previous["value"] if previous else None
            after = current["value"] if current else None
            figures.append({
                "metric": metric, "before": before, "after": after, "before_status": status_label(previous),
                "after_status": status_label(current), "outcome": outcome,
                "difference": after - before if comparable and before is not None and after is not None else None,
            })
        impacts.append({"report": report, "figures": figures})
    return impacts


def status_label(row):
    return Observation.Status(row["status"]).label if row else "Missing"


def definition_matches(first, second):
    return (first.unit, first.population, first.key) == (second.unit, second.population, second.key)
