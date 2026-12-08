import json
from pathlib import Path

from .exports import FIELDS
from .workbooks import m_string

SCHEMA = "https://developer.microsoft.com/json-schemas/fabric"
CHECK_QUERY = Path(__file__).with_name("power-bi-checks.m")
CHECK_COLUMNS = (
    "academic_year", "study_level", "expected_status", "expected_value", "result", "actual_value", "loaded_release",
)


def verification_query(release_id, metrics):
    records = []
    for metric in metrics:
        value = "null" if metric["value"] is None else str(metric["value"])
        fields = [m_string(metric["year"]), m_string(metric["level"]), m_string(metric["status"].lower()), value]
        records.append("{" + ", ".join(fields) + "}")
    template = CHECK_QUERY.read_text(encoding="utf-8")
    return template.replace("__EXPECTED_RELEASE__", m_string(release_id)).replace("__METRICS__", ", ".join(records))


def table(name, fields, query):
    return {
        "name": name,
        "columns": [{
            "name": field, "sourceColumn": field, "summarizeBy": "none",
            "dataType": "int64" if field in ("value", "expected_value", "actual_value") else "string",
        } for field in fields],
        "partitions": [{
            "name": name, "mode": "import", "source": {"type": "m", "expression": query.splitlines()},
        }],
    }


def schema_file(schema, **properties):
    return {"$schema": f"{SCHEMA}/{schema}/schema.json", **properties}


def report_visual():
    fields = {
        "academic_year": "Academic year", "study_level": "Level of study", "loaded_release": "Loaded release",
        "expected_status": "Expected status", "expected_value": "Expected", "actual_value": "Actual", "result": "Check",
    }
    projections = [{
        "field": {"Column": {"Expression": {"SourceRef": {"Entity": "Verification"}}, "Property": field}},
        "queryRef": f"Verification.{field}", "nativeQueryRef": label,
    } for field, label in fields.items()]
    return schema_file(
        "item/report/definition/visualContainer/2.0.0", name="verificationTable",
        position={"x": 32, "y": 32, "z": 0, "height": 350, "width": 1216, "tabOrder": 0},
        visual={"visualType": "tableEx", "query": {"queryState": {"Values": {"projections": projections}}}},
    )


def power_bi_files(release_id, metrics, source_query):
    """Build a source-controlled Power BI project using PBIR and a TMSL model."""
    report = "Enrolments.Report"
    model = "Enrolments.SemanticModel"
    definition = f"{report}/definition"
    page = f"{definition}/pages/verification"
    check_query = verification_query(release_id, metrics)
    files = {
        "Enrolments.pbip": schema_file(
            "pbip/pbipProperties/1.0.0", version="1.0",
            artifacts=[{"report": {"path": report}}], settings={"enableAutoRecovery": True},
        ),
        f"{report}/definition.pbir": schema_file(
            "item/report/definitionProperties/2.0.0", version="4.0",
            datasetReference={"byPath": {"path": f"../{model}"}},
        ),
        f"{definition}/version.json": schema_file(
            "item/report/definition/versionMetadata/1.0.0", version="2.0.0",
        ),
        f"{definition}/report.json": schema_file(
            "item/report/definition/report/3.0.0", themeCollection={},
        ),
        f"{definition}/pages/pages.json": schema_file(
            "item/report/definition/pagesMetadata/1.0.0", pageOrder=["verification"], activePageName="verification",
        ),
        f"{page}/page.json": schema_file(
            "item/report/definition/page/2.0.0", name="verification", displayName="Release verification",
            displayOption="FitToPage", height=720, width=1280,
        ),
        f"{page}/visuals/verificationTable/visual.json": report_visual(),
        f"{model}/definition.pbism": schema_file(
            "item/semanticModel/definitionProperties/1.0.0", version="4.2", settings={},
        ),
        f"{model}/model.bim": {
            "name": "Workbench Enrolments", "compatibilityLevel": 1600,
            "model": {
                "culture": "en-GB", "defaultPowerBIDataSourceVersion": "powerBI_V3",
                "tables": [table("Enrolments", FIELDS, source_query), table("Verification", CHECK_COLUMNS, check_query)],
            },
        },
    }
    return {name: json.dumps(value, ensure_ascii=False, indent=2) + "\n" for name, value in files.items()}
