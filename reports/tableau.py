from lxml import etree

from .imports import ValidationFailure

MAX_TWB_SIZE = 2 * 1024 * 1024


def inspect_workbook(contents):
    if not contents or len(contents) > MAX_TWB_SIZE:
        raise ValidationFailure("Choose an uncompressed Tableau workbook up to 2 MB.")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, recover=False)
    try:
        root = etree.fromstring(contents, parser)
    except etree.XMLSyntaxError as exc:
        raise ValidationFailure("This file could not be read as Tableau workbook XML.") from exc
    if root.getroottree().docinfo.doctype or root.tag != "workbook":
        raise ValidationFailure("Choose a Tableau .twb workbook with a workbook root and no DTD.")
    return {
        "worksheets": [node.get("name", "")[:160] for node in root.xpath("./worksheets/worksheet")[:100]],
        "datasources": [
            {"name": (node.get("caption") or node.get("name") or "Untitled")[:160],
             "connections": sorted({child.get("class", "unknown")[:80] for child in node.iter("connection")})}
            for node in root.xpath("./datasources/datasource")[:100]
        ],
        "fields": [
            {
                "name": (node.get("caption") or node.get("name") or "Untitled")[:160],
                "type": node.get("datatype", "Unknown")[:80],
                "calculated": node.find("calculation") is not None,
            }
            for node in root.xpath("./datasources/datasource/column")[:200]
        ],
    }
