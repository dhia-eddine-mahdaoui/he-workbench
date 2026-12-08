import io
import json
from zipfile import ZIP_DEFLATED, ZipFile

from django.http import HttpResponse

from .models import PublicationEvent
from .power_bi import power_bi_files
from .views import release_manifest
from .workbooks import connected_workbook, folder_query, release_rows, report_metrics


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n"


def migration_package(release, workspace=False, public_query=None):
    report = release.report
    rows = release_rows(release)
    local_query = folder_query()
    metrics = report_metrics(report, rows)
    workbook = connected_workbook(local_query, report, release, rows, metrics)
    power_bi = power_bi_files(release.release_id, metrics, public_query or local_query)
    publish = release.publication_events.filter(action=PublicationEvent.Action.PUBLISH).first()
    result = io.BytesIO()
    with ZipFile(result, "w", ZIP_DEFLATED) as archive:
        archive.writestr("report.xlsx", workbook)
        archive.writestr("data.csv", bytes(release.export_csv))
        archive.writestr("folder-query.m", local_query)
        for path, content in power_bi.items():
            archive.writestr(f"power-bi/{path}", content)
        archive.writestr("manifest.json", json_text(release_manifest(release)))
        archive.writestr("release-notes.txt", (
            publish.note_revision.content["text"] if workspace and publish else release.source_notes
        ))
        if hasattr(release, "import_job") and (workspace or release.public_demo):
            archive.writestr("mapping.json", json_text(release.import_job.mapping.fields))
        elif release.contract_revision == "enrolments-v1":
            archive.writestr("mapping.json", json_text({
                "academic_year": "Year", "study_level": "Level", "value": "Enrolments",
                "observation_status": "reported (transcription contains published counts)",
            }))
        if workspace:
            runs = release.report.comparisons.filter(subject=release).prefetch_related("findings").order_by("pk")
            archive.writestr("comparison-results.json", json_text([{
                "kind": run.kind, "result": run.outcome, "baseline": run.baseline.release_id,
                "subject": release.release_id, "findings": list(run.findings.values(
                    "kind", "outcome", "academic_year", "study_level", "expected", "actual",
                    "difference", "source", "reason",
                )),
            } for run in runs]))
        archive.writestr("README.txt", (
            "HE Data Migration Workbench\n"
            f"Approved snapshot: {release.release_id}\n\n"
            "Extract this archive into an approved local or shared folder.\n"
            "Open report.xlsx in Excel Desktop and edit the Enrolments query. In Advanced Editor,\n"
            "set CsvPath to the absolute path of the included data.csv. Preserve the double quotes.\n"
            "Choose Close & Load, then Data > Refresh All. Check Loaded release on the Report sheet.\n"
            "The included folder-query.m contains the same query for a new workbook.\n"
            "For private releases, use a current authenticated CSV download to update your approved folder.\n\n"
            "Power BI Desktop\n"
            "Open power-bi/Enrolments.pbip in Power BI Desktop. Enable the Power BI Project and PBIR\n"
            "features if your version requires them. The project contains no preloaded data.\n"
            + ("The Enrolments query points to this release's pinned public CSV. Choose Anonymous if prompted.\n"
               if public_query else
               "Edit CsvPath in Advanced Editor for the Enrolments query to point to the extracted data.csv.\n")
            + "Refresh and check that every row on Release verification says Matches. Compare Actual\n"
              "and Loaded release with the Excel Report sheet. Use File > Export > Power BI template\n"
              "in Power BI Desktop if you need a .pbit file.\n"
        ))
    return HttpResponse(result.getvalue(), content_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{release.release_id}-migration.zip"',
        "Cache-Control": "private, no-store",
    })
