from django.db import models


class Organisation(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=160)


class Report(models.Model):
    organisation = models.ForeignKey(Organisation, on_delete=models.PROTECT)
    slug = models.SlugField(unique=True)
    title = models.CharField(max_length=180)
    public_demo = models.BooleanField(default=False)
    current_release = models.ForeignKey(
        "DatasetRelease", on_delete=models.PROTECT, null=True, related_name="+",
    )


class DatasetRelease(models.Model):
    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="releases")
    release_id = models.SlugField()
    label = models.CharField(max_length=120)
    source_url = models.URLField()
    source_file_name = models.CharField(max_length=120)
    source_file_sha256 = models.CharField(max_length=64)
    source_notes = models.TextField()
    source_references = models.JSONField(default=list)
    contract_revision = models.CharField(max_length=32)
    mapping_revision = models.CharField(max_length=32)
    approved = models.BooleanField(default=False)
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
