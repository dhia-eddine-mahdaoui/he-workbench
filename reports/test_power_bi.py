import io
import json
from pathlib import PurePosixPath
from zipfile import ZipFile

from django.urls import reverse

from .test_imports import SEED, analyst


def read_power_bi_model(archive):
    files = set(archive.namelist())
    project_path = "power-bi/Enrolments.pbip"
    project = json.loads(archive.read(project_path))
    report = f"power-bi/{project['artifacts'][0]['report']['path']}"
    report_file = json.loads(archive.read(f"{report}/definition.pbir"))
    relative = report_file["datasetReference"]["byPath"]["path"]
    model_folder = PurePosixPath(report).parent / PurePosixPath(relative).name
    assert f"{model_folder}/definition.pbism" in files
    model = json.loads(archive.read(f"{model_folder}/model.bim"))["model"]
    tables = {table["name"]: table for table in model["tables"]}
    visual = json.loads(archive.read(
        f"{report}/definition/pages/verification/visuals/verificationTable/visual.json",
    ))
    projections = visual["visual"]["query"]["queryState"]["Values"]["projections"]
    columns = {column["name"] for column in tables["Verification"]["columns"]}
    assert {projection["field"]["Column"]["Property"] for projection in projections} <= columns
    return {
        name: "\n".join(table["partitions"][0]["source"]["expression"])
        for name, table in tables.items()
    }


def test_public_power_bi_project_uses_pinned_release_and_reference_counts(client, analyst):
    client.logout()
    response = client.get(reverse("public-package", args=[analyst.slug, SEED]))
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        queries = read_power_bi_model(archive)
        assert f"releases/{SEED}/data.csv" in queries["Enrolments"]
        assert "1920660" in queries["Verification"]
        assert SEED in queries["Verification"]
        assert "Different release" in queries["Verification"]
        assert "Duplicate observation" in queries["Verification"]


def test_workspace_power_bi_project_uses_local_file(client, analyst):
    response = client.get(reverse("member-package", args=[analyst.slug, SEED]))
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        queries = read_power_bi_model(archive)
        assert "File.Contents(CsvPath)" in queries["Enrolments"]
        assert "Web.Contents" not in queries["Enrolments"]
        assert b"Power BI" in archive.read("README.txt")
