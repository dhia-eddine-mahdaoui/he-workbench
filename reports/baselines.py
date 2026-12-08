import csv
import io
from hashlib import sha256

from .imports import COUNT, ValidationFailure, csv_rows, read_row

BASELINE_HEADERS = ("release_id", "academic_year", "study_level", "value")
MAX_BASELINE_BYTES = 256 * 1024


def baseline_template(release_id, metrics):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(BASELINE_HEADERS)
    writer.writerows((release_id, metric.academic_year, metric.study_level, "") for metric in metrics)
    return output.getvalue()


def baseline_csv(contents, filename, release_id, metrics):
    if len(contents) > MAX_BASELINE_BYTES:
        raise ValidationFailure("Choose a baseline CSV up to 256 KB.")
    headers, _, reader = csv_rows(contents)
    if set(headers) != set(BASELINE_HEADERS):
        raise ValidationFailure("Row 1: use the release_id, academic_year, study_level and value columns from the baseline template.")
    configured = {(metric.academic_year, metric.study_level) for metric in metrics}
    values = {}
    while True:
        try:
            number, fields = read_row(reader, headers)
        except StopIteration:
            break
        row = dict(zip(headers, fields))
        if row["release_id"] != release_id:
            raise ValidationFailure(f"Row {number}, column release_id: expected {release_id}.")
        if not COUNT.fullmatch(row["value"]) or len(row["value"].replace(",", "")) > 12:
            raise ValidationFailure(f"Row {number}, column value: enter a non-negative whole count.")
        key = row["academic_year"], row["study_level"]
        if key not in configured:
            raise ValidationFailure(f"Row {number}, columns academic_year and study_level: figure is outside this report.")
        if key in values:
            raise ValidationFailure(f"Row {number}, columns academic_year and study_level: duplicate figure.")
        values[key] = int(row["value"].replace(",", ""))
    if missing := configured - values.keys():
        year, level = min(missing)
        raise ValidationFailure(f"The baseline is missing {level} for {year}.")
    evidence = {"filename": filename, "sha256": sha256(contents).hexdigest()}
    return [{
        "academic_year": metric.academic_year, "study_level": metric.study_level,
        "value": values[(metric.academic_year, metric.study_level)], "tolerance": 0, "baseline_file": evidence,
    } for metric in metrics]
