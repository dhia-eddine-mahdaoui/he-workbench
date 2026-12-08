from collections import Counter

from django.db.models import Count

from .models import ComparisonRun

REVIEW = ComparisonRun.Outcome.REVIEW
BLOCKED = ComparisonRun.Outcome.BLOCKED
PASS = ComparisonRun.Outcome.PASS


def review_summary(comparison, report):
    counts = Counter()
    for row in comparison.findings.values("outcome").annotate(total=Count("pk"), decided=Count("decision")):
        counts[row["outcome"]] = row["total"]
        if row["outcome"] == REVIEW:
            counts["pending"] = row["total"] - row["decided"]

    subject = comparison.subject
    if comparison.kind != ComparisonRun.Kind.RELEASE:
        state, label = "reconciliation", comparison.get_outcome_display()
    elif subject.withdrawn:
        state, label = "withdrawn", "Withdrawn"
    elif subject.approved:
        state, label = "published", "Published"
    elif comparison.baseline_id != report.current_release_id or comparison.baseline_version != report.publication_version:
        state, label = "stale", "Compare again"
    elif subject.upstream_release_id and (
        subject.upstream_release.withdrawn or not subject.upstream_release.approved
    ):
        state, label = "source_unavailable", "Source unavailable"
    elif counts[BLOCKED]:
        state, label = "blocked", "Blocked"
    elif counts["pending"]:
        state, label = "review", "Needs review"
    else:
        state, label = "ready", "Ready to publish"
    return {
        "state": state, "label": label, "blocked": counts[BLOCKED], "pending": counts["pending"],
        "reviewed": counts[REVIEW] - counts["pending"], "passed": counts[PASS],
    }
