import base64
import csv
import io
import struct
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from django.core.management import call_command
from django.urls import reverse
from openpyxl import load_workbook

from reports.exports import FIELDS
from reports.models import DatasetRelease, Observation, Organisation, Report

REPORT = "he-student-enrolments"
RELEASE = "sb273-figure-3-extract-v1"
EXPECTED = [1_920_660, 1_897_635, 796_550, 2_863_180]
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


@pytest.fixture
def seeded(db):
    call_command("seed_workbench", stdout=io.StringIO())


def test_approved_release_and_provenance(client, seeded):
    call_command("seed_workbench", stdout=io.StringIO())
    assert Organisation.objects.count() == Report.objects.count() == DatasetRelease.objects.count() == 1
    assert Observation.objects.count() == 8
    current_url = reverse("current-csv", args=[REPORT])
    current = client.get(current_url)
    pinned = client.get(reverse("pinned-csv", args=[REPORT, RELEASE]))
    assert current.status_code == pinned.status_code == 200
    assert current.content == pinned.content
    assert current["Cache-Control"] == "public, no-cache"
    assert "immutable" in pinned["Cache-Control"]
    assert client.get(current_url, HTTP_IF_NONE_MATCH=current["ETag"]).status_code == 304

    reader = csv.DictReader(io.StringIO(current.content.decode()))
    rows = list(reader)
    assert tuple(reader.fieldnames) == FIELDS
    assert len({(row["academic_year"], row["study_level"]) for row in rows}) == len(rows) == 8
    assert {row["release_id"] for row in rows} == {RELEASE}
    manifest = client.get(reverse("manifest", args=[REPORT, RELEASE])).json()
    source = Path(__file__).with_name("data") / manifest["source_file_name"]
    assert manifest["source_file_sha256"] == sha256(source.read_bytes()).hexdigest()
    assert manifest["export_sha256"] == sha256(current.content).hexdigest()

    DatasetRelease.objects.update(approved=False)
    assert client.get(current_url).status_code == 404
    assert client.get(reverse("pinned-csv", args=[REPORT, RELEASE])).status_code == 404


@pytest.mark.parametrize("pinned", [False, True])
def test_download_embeds_refreshable_query_and_exact_figures(client, seeded, pinned):
    params = {"release": RELEASE} if pinned else {}
    expected_url = reverse("pinned-csv", args=[REPORT, RELEASE]) if pinned else reverse("current-csv", args=[REPORT])
    query = client.get(reverse("query", args=[REPORT]), params).content.decode()
    response = client.get(reverse("workbook", args=[REPORT]), params)
    assert response.status_code == 200
    assert expected_url.lstrip("/") in query

    with ZipFile(io.BytesIO(response.content)) as package:
        assert package.testzip() is None
        connection = ET.fromstring(package.read("xl/connections.xml")).find(SHEET + "connection")
        assert connection.get("id") == "1"
        assert "Microsoft.Mashup.OleDb.1" in connection.find(SHEET + "dbPr").get("connection")
        query_table = ET.fromstring(package.read("xl/queryTables/queryTable1.xml"))
        assert query_table.get("connectionId") == connection.get("id")
        mashup = next(
            element for name in ("customXml/item1.xml", "customXml/item2.xml")
            if (element := ET.fromstring(package.read(name))).tag.endswith("}DataMashup")
        )
        binary = base64.b64decode(mashup.text)
        _, package_size = struct.unpack_from("<II", binary)
        with ZipFile(io.BytesIO(binary[8:8 + package_size])) as formula_package:
            m = formula_package.read("Formulas/Section1.m").decode("utf-8-sig")
            assert 'shared #"Enrolments"' in m
            assert query in m

    book = load_workbook(io.BytesIO(response.content), data_only=True)
    assert book.active.title == "Report"
    assert book["Report"]["B2"].value == RELEASE
    assert [book["Report"][f"D{row}"].value for row in range(7, 11)] == EXPECTED
    assert list(book["Data"].tables) == ["Enrolments"]
    assert isinstance(book["Data"]["D2"].value, int)
    formulas = load_workbook(io.BytesIO(response.content))["Report"]
    assert "Enrolments[release_id]" in formulas["B2"].value
    assert "Enrolments[value]" in formulas["D7"].value
    assert formulas["B4"].value.startswith(f'=IF(B2="{RELEASE}",')
    assert "&B2&" in formulas["B5"].value
    assert book["Report"]["B4"].value.startswith("https://www.hesa.ac.uk/")
    assert book["Report"]["B5"].value.endswith(f"/releases/{RELEASE}/manifest.json")
