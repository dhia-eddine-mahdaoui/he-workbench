import csv
import io
import json
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from lxml import etree

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
QUERY_PATH = Path(__file__).with_name("power-query.m")


def m_string(value):
    return '"' + value.replace("#(", "#(#)(").replace('"', '""') + '"'


def power_query(base_url, feed_path):
    template = QUERY_PATH.read_text(encoding="utf-8")
    return template.replace("__BASE_URL__", m_string(base_url)).replace(
        "__FEED_PATH__", m_string(feed_path.lstrip("/")),
    )


def folder_query():
    template = QUERY_PATH.read_text(encoding="utf-8")
    return template.replace(
        "    BaseUrl = __BASE_URL__,\n    FeedPath = __FEED_PATH__,",
        '    CsvPath = "C:\\WorkBench\\data.csv",',
    ).replace("Web.Contents(BaseUrl, [RelativePath = FeedPath])", "File.Contents(CsvPath)")


def excel_text(value):
    # Excel caps each string literal in a formula at 255 characters.
    chunks = [value[start:start + 255] for start in range(0, len(value), 255)] or [""]
    return "&".join('"' + chunk.replace('"', '""') + '"' for chunk in chunks)


def source_label(release):
    label = release.source_url or release.source_file_name
    identifiers = [ref["identifier"] for ref in release.source_references if ref.get("identifier")]
    return " · ".join([label, *identifiers])


def release_rows(release):
    return list(csv.DictReader(io.StringIO(bytes(release.export_csv).decode("utf-8"), newline="")))


def report_metrics(report, rows):
    indexed = {(row["academic_year"], row["study_level"]): row for row in rows}
    metrics = []
    for definition in report.metrics.all():
        row = indexed.get((definition.academic_year, definition.study_level))
        metrics.append({
            "year": definition.academic_year,
            "level": definition.study_level,
            "is_total": definition.is_published_total,
            "status": row["observation_status"].title() if row else "Missing",
            "value": int(row["value"]) if row and row["value"] != "" else None,
        })
    return metrics


def connected_workbook(query, report, release, rows, metrics, manifest_url=None):
    grid = [list(rows[0])]
    for row in rows:
        value = int(row["value"]) if row["value"] != "" else ""
        grid.append([
            row["academic_year"], row["study_level"], row["observation_status"], value, row["release_id"],
        ])
    result = subprocess.run(
        ["node", str(settings.BASE_DIR / "scripts" / "connected-workbook.cjs")],
        input=json.dumps({"queryMashup": query, "rows": grid}).encode(),
        capture_output=True, check=True, timeout=15, cwd=settings.BASE_DIR,
    )
    return add_report_sheet(result.stdout, report, release, metrics, manifest_url)


def add_report_sheet(workbook, report, release, metrics, manifest_url=None):
    def sheet_element(name):
        return f"{{{SHEET_NS}}}{name}"

    worksheet = etree.Element(sheet_element("worksheet"), nsmap={None: SHEET_NS})
    views = etree.SubElement(worksheet, sheet_element("sheetViews"))
    etree.SubElement(views, sheet_element("sheetView"), workbookViewId="0", tabSelected="1")
    cols = etree.SubElement(worksheet, sheet_element("cols"))
    for column, width in enumerate([18, 32, 19, 18], 1):
        etree.SubElement(cols, sheet_element("col"), min=str(column), max=str(column),
                         width=str(width), customWidth="1")
    data = etree.SubElement(worksheet, sheet_element("sheetData"))

    def add_row(number, cells):
        row = etree.SubElement(data, sheet_element("row"), r=str(number))
        for column, value in cells.items():
            cell = etree.SubElement(row, sheet_element("c"), r=f"{column}{number}")
            if isinstance(value, tuple):
                formula, cached = value
                cell.set("t", "str" if isinstance(cached, str) else "n")
                etree.SubElement(cell, sheet_element("f")).text = formula
                etree.SubElement(cell, sheet_element("v")).text = str(cached)
            else:
                cell.set("t", "inlineStr")
                inline = etree.SubElement(cell, sheet_element("is"))
                etree.SubElement(inline, sheet_element("t")).text = value

    add_row(1, {"A": report.title})
    add_row(2, {"A": "Loaded release", "B": ('INDEX(Enrolments[release_id],1)', release.release_id)})
    add_row(3, {"A": "In Excel Desktop, select Data > Refresh All."})
    # Provenance is fixed when the workbook is generated, so it is shown only while the
    # refreshed data still comes from that release.
    generated = excel_text(release.release_id)
    source = source_label(release)
    add_row(4, {"A": "Source", "B": (
        f'IF(B2={generated},{excel_text(source)},"Not recorded for "&B2&". Check its manifest.")', source,
    )})
    if manifest_url:
        prefix, suffix = manifest_url
        add_row(5, {"A": "Release manifest", "B": (
            f"{excel_text(prefix)}&B2&{excel_text(suffix)}", prefix + release.release_id + suffix,
        )})
    else:
        add_row(5, {"A": "Release manifest", "B": (
            f'IF(B2={generated},"manifest.json in this package","Download the manifest for "&B2&" from the workbench.")',
            "manifest.json in this package",
        )})
    add_row(6, {"A": "Academic year", "B": "Level of study", "C": "Observation status", "D": "Enrolments"})
    for number, metric in enumerate(metrics, 7):
        criteria = f"Enrolments[academic_year],A{number},Enrolments[study_level],B{number}"
        count = f"COUNTIFS({criteria})"
        status = (
            f'IF({count}=0,"Missing",IF({count}<>1,"Duplicate",'
            f'IF(COUNTIFS({criteria},Enrolments[observation_status],"reported")=1,"Reported",'
            f'IF(COUNTIFS({criteria},Enrolments[observation_status],"suppressed")=1,"Suppressed","Unavailable"))))'
        )
        amount = f'IF(C{number}="Reported",SUMIFS(Enrolments[value],{criteria}),"")'
        add_row(number, {
            "A": metric["year"], "B": metric["level"],
            "C": (status, metric["status"]),
            "D": (amount, metric["value"] if metric["value"] is not None else ""),
        })
    add_row(8 + len(metrics), {"A": "The all-levels figure is a separate observation in this release."})

    output = io.BytesIO()
    with ZipFile(io.BytesIO(workbook)) as original, ZipFile(output, "w", ZIP_DEFLATED) as patched:
        content_types = etree.fromstring(original.read("[Content_Types].xml"))
        etree.SubElement(
            content_types, f"{{{etree.QName(content_types).namespace}}}Override",
            PartName="/xl/worksheets/report.xml",
            ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
        )
        relationships = etree.fromstring(original.read("xl/_rels/workbook.xml.rels"))
        etree.SubElement(
            relationships, f"{{{etree.QName(relationships).namespace}}}Relationship",
            Id="rIdReport", Type=f"{OFFICE_REL}/worksheet", Target="worksheets/report.xml",
        )
        book = etree.fromstring(original.read("xl/workbook.xml"))
        sheets = book.find(sheet_element("sheets"))
        sheets[0].set("name", "Data")
        etree.SubElement(sheets, sheet_element("sheet"), {
            "name": "Report", "sheetId": "3", f"{{{OFFICE_REL}}}id": "rIdReport",
        })
        external_range = book.find(f"{sheet_element('definedNames')}/{sheet_element('definedName')}")
        external_range.text = external_range.text.replace("Sheet1!", "Data!", 1)
        book.find(f"{sheet_element('bookViews')}/{sheet_element('workbookView')}").set("activeTab", "1")
        book.find(sheet_element("calcPr")).set("fullCalcOnLoad", "1")
        data_sheet = etree.fromstring(original.read("xl/worksheets/sheet1.xml"))
        data_view = data_sheet.find(f"{sheet_element('sheetViews')}/{sheet_element('sheetView')}")
        data_view.set("tabSelected", "0")
        # The generator encodes numeric cells with a legacy numeric type instead of OOXML's "n".
        for cell in data_sheet.iterfind(f".//{sheet_element('c')}[@t='1']"):
            cell.set("t", "n")
        table = etree.fromstring(original.read("xl/tables/table1.xml"))
        table.set("name", "Enrolments")
        table.set("displayName", "Enrolments")
        connections = etree.fromstring(original.read("xl/connections.xml"))
        connection = connections.find(sheet_element("connection"))
        connection.set("background", "0")
        connection.set("refreshOnLoad", "0")
        connection.find(sheet_element("dbPr")).attrib.pop("refreshOnLoad", None)
        updates = {
            "[Content_Types].xml": content_types,
            "xl/_rels/workbook.xml.rels": relationships,
            "xl/workbook.xml": book,
            "xl/worksheets/sheet1.xml": data_sheet,
            "xl/tables/table1.xml": table,
            "xl/connections.xml": connections,
        }
        for entry in original.namelist():
            if entry in updates:
                patched.writestr(entry, etree.tostring(updates[entry], encoding="UTF-8", xml_declaration=True))
            elif not entry.endswith("/"):
                patched.writestr(entry, original.read(entry))
        patched.writestr("xl/worksheets/report.xml", etree.tostring(worksheet, encoding="UTF-8", xml_declaration=True))
    return output.getvalue()
