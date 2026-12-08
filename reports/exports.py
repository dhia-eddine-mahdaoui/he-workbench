import csv
import io

FIELDS = ("academic_year", "study_level", "observation_status", "value", "release_id")


def export_csv(observations, release_id):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(FIELDS)
    for observation in observations:
        writer.writerow([*(getattr(observation, field) for field in FIELDS[:-1]), release_id])
    return output.getvalue().encode("utf-8")
