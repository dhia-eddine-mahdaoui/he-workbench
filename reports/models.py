from django.conf import settings
from django.db import models
from wagtail.admin.panels import FieldPanel
from wagtail.models import RevisionMixin
from wagtail.snippets.models import register_snippet


class Organisation(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=160)


class Report(models.Model):
    organisation = models.ForeignKey(Organisation, on_delete=models.PROTECT)
    slug = models.SlugField(unique=True)
    title = models.CharField(max_length=180)
    public_demo = models.BooleanField(default=False)
    public_current_release = models.ForeignKey(
        "DatasetRelease", on_delete=models.PROTECT, null=True, related_name="+",
    )
    publication_version = models.PositiveBigIntegerField(default=0)
    data_source_report = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="dependent_reports",
    )
    current_release = models.ForeignKey(
        "DatasetRelease", on_delete=models.PROTECT, null=True, related_name="+",
    )


class DatasetRelease(models.Model):
    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="releases")
    release_id = models.SlugField()
    label = models.CharField(max_length=120)
    source_url = models.URLField(max_length=2000)
    source_file_name = models.CharField(max_length=120)
    source_file_sha256 = models.CharField(max_length=64)
    source_notes = models.TextField()
    source_references = models.JSONField(default=list)
    upstream_release = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="downstream_releases",
    )
    contract_revision = models.CharField(max_length=32)
    mapping_revision = models.CharField(max_length=64)
    approved = models.BooleanField(default=False)
    public_demo = models.BooleanField(default=False)
    withdrawn = models.BooleanField(default=False)
    export_csv = models.BinaryField()
    export_sha256 = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["report", "release_id"], name="unique_report_release"),
        ]


class Observation(models.Model):
    class Status(models.TextChoices):
        REPORTED = "reported", "Reported"
        SUPPRESSED = "suppressed", "Suppressed"
        UNAVAILABLE = "unavailable", "Unavailable"

    release = models.ForeignKey(DatasetRelease, on_delete=models.CASCADE, related_name="observations")
    academic_year = models.CharField(max_length=7)
    study_level = models.CharField(max_length=80)
    observation_status = models.CharField(max_length=16, choices=Status.choices)
    value = models.PositiveBigIntegerField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["release", "academic_year", "study_level"], name="unique_observation_key",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(observation_status="reported", value__isnull=False)
                    | models.Q(observation_status__in=["suppressed", "unavailable"], value__isnull=True)
                ),
                name="value_matches_observation_status",
            ),
        ]


class MetricDefinition(models.Model):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="metrics")
    academic_year = models.CharField(max_length=7)
    study_level = models.CharField(max_length=80)
    is_published_total = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["report", "position"], name="unique_metric_position"),
        ]


class Membership(models.Model):
    class Role(models.TextChoices):
        ANALYST = "analyst", "Analyst"
        REVIEWER = "reviewer", "Reviewer"
        PUBLISHER = "publisher", "Publisher"
        READER = "reader", "Reader"

    organisation = models.ForeignKey(Organisation, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=12, choices=Role.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organisation", "user"], name="unique_org_member")]


class SourceFile(models.Model):
    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="source_files")
    original_name = models.CharField(max_length=160)
    sha256 = models.CharField(max_length=64)
    storage_key = models.CharField(max_length=240)
    created_at = models.DateTimeField(auto_now_add=True)
    public_demo_label = models.CharField(max_length=160, blank=True)
    upstream_release = models.ForeignKey(
        DatasetRelease, on_delete=models.PROTECT, null=True, blank=True, related_name="downstream_files",
    )

    class Meta:
        constraints = [models.UniqueConstraint(fields=["report", "sha256"], name="one_source_per_report_hash")]


class MappingRevision(models.Model):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="mapping_revisions")
    label = models.CharField(max_length=80, blank=True)
    contract_revision = models.CharField(max_length=32)
    revision = models.CharField(max_length=64)
    fields = models.JSONField()
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["report", "contract_revision", "revision"], name="unique_mapping_revision"),
        ]


class ImportJob(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    source = models.ForeignKey(SourceFile, on_delete=models.PROTECT, related_name="jobs")
    mapping = models.ForeignKey(MappingRevision, on_delete=models.PROTECT)
    contract_revision = models.CharField(max_length=32)
    label = models.CharField(max_length=120)
    source_url = models.URLField(max_length=2000, blank=True)
    publication_id = models.CharField(max_length=120, blank=True)
    methodology_url = models.URLField(max_length=2000, blank=True)
    state = models.CharField(max_length=12, choices=State.choices, default=State.QUEUED)
    candidate = models.OneToOneField(DatasetRelease, on_delete=models.PROTECT, null=True, related_name="import_job")
    error = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "contract_revision", "mapping"], name="unique_import_revision"),
        ]
        indexes = [models.Index(fields=["state", "created_at"], name="jobs_state_created_idx")]


class ReportInventory(models.Model):
    report = models.OneToOneField(Report, on_delete=models.CASCADE, related_name="inventory")
    owner = models.CharField(max_length=160)
    refresh_process = models.TextField()
    filters = models.TextField()
    source = models.CharField(max_length=200)


class ComparisonRun(models.Model):
    class Kind(models.TextChoices):
        MIGRATION = "migration", "Migration reconciliation"
        RELEASE = "release", "Release comparison"

    class Outcome(models.TextChoices):
        PASS = "pass", "Pass"
        REVIEW = "review", "Review required"
        BLOCKED = "blocked", "Blocked"

    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="comparisons")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    baseline = models.ForeignKey(DatasetRelease, on_delete=models.PROTECT, related_name="+")
    subject = models.ForeignKey(DatasetRelease, on_delete=models.PROTECT, related_name="+")
    expected = models.JSONField(default=list)
    baseline_version = models.PositiveBigIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    outcome = models.CharField(max_length=8, choices=Outcome.choices)


class Finding(models.Model):
    class Kind(models.TextChoices):
        METRIC = "metric", "Report figure"
        ADDED = "added", "Added row"
        REMOVED = "removed", "Removed row"
        CHANGED = "changed", "Changed value or status"
        DEFINITION = "definition", "Changed definition"

    comparison = models.ForeignKey(ComparisonRun, on_delete=models.CASCADE, related_name="findings")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    outcome = models.CharField(max_length=8, choices=ComparisonRun.Outcome.choices)
    academic_year = models.CharField(max_length=7, blank=True)
    study_level = models.CharField(max_length=80, blank=True)
    expected = models.BigIntegerField(null=True)
    actual = models.BigIntegerField(null=True)
    difference = models.BigIntegerField(null=True)
    source = models.JSONField(default=dict)
    reason = models.TextField()


class ReviewDecision(models.Model):
    finding = models.OneToOneField(Finding, on_delete=models.PROTECT, related_name="decision")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


@register_snippet
class ReleaseNote(RevisionMixin, models.Model):
    release = models.OneToOneField(DatasetRelease, on_delete=models.PROTECT, related_name="note")
    text = models.TextField()
    panels = [FieldPanel("release", read_only=True), FieldPanel("text")]

    def __str__(self):
        return self.release.label


class PublicationEvent(models.Model):
    class Action(models.TextChoices):
        PUBLISH = "publish", "Published"
        ROLLBACK = "rollback", "Rolled back"
        WITHDRAW = "withdraw", "Withdrawn"

    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="publication_events")
    action = models.CharField(max_length=10, choices=Action.choices)
    prior = models.ForeignKey(DatasetRelease, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    release = models.ForeignKey(DatasetRelease, on_delete=models.PROTECT, related_name="publication_events")
    comparison = models.ForeignKey(ComparisonRun, on_delete=models.PROTECT, null=True, blank=True)
    note_revision = models.ForeignKey("wagtailcore.Revision", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.TextField()
    version = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["report", "version"], name="unique_publication_version")]


class InstitutionalIdentity(models.Model):
    issuer = models.URLField()
    subject = models.CharField(max_length=255)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["issuer", "subject"], name="unique_institutional_identity")]


class TableauInventory(models.Model):
    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="tableau_inventories")
    workbook_name = models.CharField(max_length=160)
    workbook_sha256 = models.CharField(max_length=64)
    extracted = models.JSONField()
    captured_at = models.DateTimeField(auto_now_add=True)
    captured_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
    )
    review_notes = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["report", "workbook_sha256"], name="one_tableau_inventory_per_workbook"),
            models.CheckConstraint(
                condition=models.Q(reviewed_at__isnull=True, reviewed_by__isnull=True)
                | models.Q(reviewed_at__isnull=False, reviewed_by__isnull=False),
                name="tableau_review_requires_reviewer_and_date",
            ),
        ]


class AssistantToken(models.Model):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="assistant_tokens")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="workbench_assistant_tokens")
    label = models.CharField(max_length=80)
    prefix = models.CharField(max_length=14)
    digest = models.CharField(max_length=64, unique=True)
    can_prepare = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
