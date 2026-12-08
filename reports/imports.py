import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

import yaml
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .exports import export_csv
from .models import DatasetRelease, ImportJob, MappingRevision, Observation, Report, SourceFile

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 50_000
MAX_COLUMNS = 64
MAX_FIELD_LENGTH = 500
MAX_ATTEMPTS = 3
ACADEMIC_YEAR = re.compile(r"(20[0-9]{2})/([0-9]{2})")
COUNT = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)")


class ValidationFailure(ValueError):
    pass


@dataclass(frozen=True)
class DatasetContract:
    revision: str
    unit: str
    population: str
    key: tuple[str, ...]
    fields: dict

    @property
    def required_fields(self):
        return {key for key, field in self.fields.items() if not field.get("optional")}


DEFAULT_CONTRACT = "enrolments-v1"
PROVENANCE_FIELDS = ("source_url", "publication_id", "methodology_url")


def available_contracts():
    contracts = [load_contract(path.stem) for path in sorted(Path(__file__).with_name("contracts").glob("*.yaml"))]
    return sorted(contracts, key=lambda contract: contract.revision != DEFAULT_CONTRACT)


def load_contract(revision=DEFAULT_CONTRACT):
    if not re.fullmatch(r"[a-z0-9-]+", revision):
        raise ValidationFailure("Invalid contract revision.")
    path = Path(__file__).with_name("contracts") / f"{revision}.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValidationFailure("This contract revision is unavailable.") from exc
    contract = DatasetContract(**(data | {"key": tuple(data["key"])}))
    if contract.revision != revision:
        raise ValidationFailure("The contract file does not match the selected revision.")
    return contract


def source_contents(source):
    with storages["private"].open(source.storage_key, "rb") as stored:
        contents = stored.read(MAX_BYTES + 1)
    if sha256(contents).hexdigest() != source.sha256:
        raise ValidationFailure("The stored source file failed its SHA-256 check.")
    return contents


@transaction.atomic
def save_source(report, name, contents, public_demo_label="", *, upstream_release=None):
    if not contents or len(contents) > MAX_BYTES:
        raise ValidationFailure("Choose a non-empty CSV no larger than 5 MB.")
    Report.objects.select_for_update().get(pk=report.pk)
    digest = sha256(contents).hexdigest()
    existing = report.source_files.filter(sha256=digest).first()
    if existing:
        if upstream_release and not existing.upstream_release_id:
            existing.upstream_release = upstream_release
            existing.save(update_fields=["upstream_release"])
        return existing
    name = name.replace("\\", "/").rsplit("/", 1)[-1][:160]
    storage_key = storages["private"].save(f"{report.pk}/{digest}.csv", ContentFile(contents))
    return SourceFile.objects.create(
        report=report, original_name=name, sha256=digest, storage_key=storage_key,
        public_demo_label=public_demo_label, upstream_release=upstream_release,
    )


def csv_rows(contents):
    if not contents or len(contents) > MAX_BYTES:
        raise ValidationFailure("Choose a non-empty CSV no larger than 5 MB.")
    if contents.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    elif contents.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        encoding = "utf-8"
    try:
        text = contents.decode(encoding)
    except UnicodeDecodeError as exc:
        if encoding != "utf-8":
            raise ValidationFailure("The file has an invalid Unicode encoding.") from exc
        try:
            text, encoding = contents.decode("cp1252"), "cp1252"
        except UnicodeDecodeError as exc:
            raise ValidationFailure("Save the file as UTF-8 CSV and upload it again.") from exc
    if "\0" in text:
        raise ValidationFailure("The file contains null bytes. Save it as UTF-8 CSV.")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        headers = next(reader, [])
    except csv.Error as exc:
        raise ValidationFailure(f"Row 1: {exc}.") from exc
    if not 1 < len(headers) <= MAX_COLUMNS or any(not field.strip() or len(field) > 120 for field in headers):
        raise ValidationFailure("Row 1: use a comma-separated header with 2 to 64 non-empty column names.")
    if len({field.strip().casefold() for field in headers}) != len(headers):
        raise ValidationFailure("Row 1: column names must be unique.")
    return headers, encoding, reader


def read_row(reader, headers):
    row_number = reader.line_num + 1
    try:
        row = next(reader)
    except csv.Error as exc:
        raise ValidationFailure(f"Row {row_number}: {exc}.") from exc
    if len(row) != len(headers):
        raise ValidationFailure(f"Row {row_number}: found {len(row)} columns, expected {len(headers)}.")
    for header, value in zip(headers, row):
        if len(value) > MAX_FIELD_LENGTH:
            raise ValidationFailure(f"Row {row_number}, column {header}: value exceeds {MAX_FIELD_LENGTH} characters.")
    return row_number, row


def preview_csv(contents):
    headers, encoding, reader = csv_rows(contents)
    sample, error = [], ""
    for _ in range(5):
        try:
            _, row = read_row(reader, headers)
        except StopIteration:
            break
        except ValidationFailure as exc:
            error = str(exc)
            break
        sample.append(row)
    return headers, encoding, sample, error


def default_mapping(contract, headers):
    indexed = {name.strip().casefold(): name for name in headers}
    return {
        field: next((indexed[alias.casefold()] for alias in [field, *spec["aliases"]] if alias.casefold() in indexed), "")
        for field, spec in contract.fields.items()
    }


def check_mapping(contract, headers, mapping):
    if (
        not contract.required_fields <= mapping.keys()
        or not mapping.keys() <= contract.fields.keys()
        or not set(mapping.values()) <= set(headers)
        or len(set(mapping.values())) != len(mapping)
    ):
        raise ValidationFailure("Map each required field to a different column from this file.")


@transaction.atomic
def queue_import(source, contract, mapping, profile, label, *, actor=None, provenance=None):
    serialized = json.dumps(mapping, sort_keys=True)
    digest = sha256(serialized.encode()).hexdigest()
    revision, _ = MappingRevision.objects.get_or_create(
        report=source.report, contract_revision=contract.revision, revision=digest,
        defaults={"fields": mapping, "label": profile, "accepted_by": actor},
    )
    if profile and not revision.label:
        MappingRevision.objects.filter(pk=revision.pk, label="").update(label=profile)
    job, _ = ImportJob.objects.get_or_create(
        source=source, mapping=revision, contract_revision=contract.revision,
        defaults={"label": label, "submitted_by": actor, **(provenance or {})},
    )
    return job


def source_references(job):
    references = []
    if job.publication_id:
        references.append({"label": "Publication identifier", "identifier": job.publication_id})
    if job.methodology_url:
        references.append({"label": "Methodology", "url": job.methodology_url})
    return references


def convert_row(contract, mapping, columns, row_number):
    values = {field: columns[header].strip() for field, header in mapping.items()}

    def fail(field, message):
        raise ValidationFailure(f"Row {row_number}, column {mapping[field]}: {message}")

    year = values["academic_year"]
    match = ACADEMIC_YEAR.fullmatch(year)
    if not match or (int(match[1]) + 1) % 100 != int(match[2]):
        fail("academic_year", "enter an academic year such as 2024/25.")
    level = values["study_level"]
    if level not in contract.fields["study_level"]["categories"]:
        fail("study_level", f"{level!r} is outside this contract's study levels.")

    raw = values["value"]
    supplied = values.get("observation_status", "").lower()
    markers = contract.fields["value"]["missing"]
    if supplied and supplied not in Observation.Status.values:
        fail("observation_status", "use reported, suppressed, or unavailable.")
    if raw in markers["suppressed"] or (not raw and supplied == Observation.Status.SUPPRESSED):
        status, count = Observation.Status.SUPPRESSED, None
    elif raw in markers["unavailable"]:
        status, count = Observation.Status.UNAVAILABLE, None
    elif COUNT.fullmatch(raw) and len(raw.replace(",", "")) <= 12:
        status, count = Observation.Status.REPORTED, int(raw.replace(",", ""))
    else:
        fail("value", "enter a non-negative whole count or an accepted missing-value marker.")
    if supplied and supplied != status:
        fail("observation_status", "the status disagrees with the value in this row.")
    return Observation(academic_year=year, study_level=level, observation_status=status, value=count)


def validate_contents(contents, contract, mapping):
    headers, encoding, reader = csv_rows(contents)
    check_mapping(contract, headers, mapping)
    observations = []
    seen = set()
    while True:
        try:
            row_number, row = read_row(reader, headers)
        except StopIteration:
            break
        if len(observations) >= MAX_ROWS:
            raise ValidationFailure(f"Row {row_number}: the file exceeds {MAX_ROWS:,} data rows.")
        observation = convert_row(contract, mapping, dict(zip(headers, row)), row_number)
        key = tuple(getattr(observation, name) for name in contract.key)
        if key in seen:
            key_columns = ", ".join(mapping[name] for name in contract.key)
            raise ValidationFailure(f"Row {row_number}, columns {key_columns}: duplicate observation key.")
        seen.add(key)
        observations.append(observation)
    if not observations:
        raise ValidationFailure("The file has a header and no data rows.")
    return observations, encoding


@transaction.atomic
def claim_job():
    stale = timezone.now() - timedelta(minutes=10)
    ImportJob.objects.filter(
        state=ImportJob.State.RUNNING, started_at__lt=stale, attempts__gte=MAX_ATTEMPTS,
    ).update(state=ImportJob.State.FAILED, error="The worker timed out.", finished_at=timezone.now())
    job = (
        ImportJob.objects.select_for_update(skip_locked=True)
        .filter(Q(state=ImportJob.State.QUEUED) | Q(state=ImportJob.State.RUNNING, started_at__lt=stale))
        .order_by("created_at", "pk").first()
    )
    if job:
        job.state = ImportJob.State.RUNNING
        job.started_at = timezone.now()
        job.attempts += 1
        job.save(update_fields=["state", "started_at", "attempts"])
    return job


@transaction.atomic
def finish_job(job, observations=None, error=""):
    active = ImportJob.objects.select_for_update().get(pk=job.pk)
    if active.attempts != job.attempts or active.state != ImportJob.State.RUNNING:
        return
    if error:
        active.error = error
        active.state = ImportJob.State.FAILED
    else:
        source = active.source
        upstream = source.upstream_release
        release_id = f"candidate-{job.pk}"
        data = export_csv(observations, release_id)
        candidate = DatasetRelease.objects.create(
            report=source.report, release_id=release_id, label=job.label,
            source_file_name=source.original_name, source_file_sha256=source.sha256,
            source_url=upstream.source_url if upstream else active.source_url,
            source_notes=(
                f"Normalized snapshot from {upstream.report.slug}/{upstream.release_id}."
                if upstream else source.public_demo_label or "Uploaded analyst source."
            ),
            source_references=upstream.source_references if upstream else source_references(active),
            upstream_release=upstream,
            contract_revision=job.contract_revision, mapping_revision=job.mapping.revision,
            export_csv=data, export_sha256=sha256(data).hexdigest(), public_demo=bool(source.public_demo_label),
        )
        for observation in observations:
            observation.release = candidate
        Observation.objects.bulk_create(observations, batch_size=2000)
        active.candidate = candidate
        active.state = ImportJob.State.SUCCEEDED
    active.finished_at = timezone.now()
    active.save(update_fields=["candidate", "error", "state", "finished_at"])
