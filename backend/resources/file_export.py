"""Export calculation snapshots as native XLSX worksheets."""

import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile


SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c-\x1f\ud800-\udfff\ufffe\uffff]")
EXCEL_ESCAPE = re.compile(r"_x[\da-fA-F]{4}_", re.ASCII)

PARTS = {
    "[Content_Types].xml": f"""
        <Types xmlns="{CONTENT_TYPES}">
          <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
          <Default Extension="xml" ContentType="application/xml"/>
          <Override PartName="/xl/workbook.xml"
                    ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
          <Override PartName="/xl/worksheets/report.xml"
                    ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
        </Types>""",
    "_rels/.rels": f"""
        <Relationships xmlns="{PACKAGE_REL}">
          <Relationship Id="workbook" Type="{DOC_REL}/officeDocument" Target="xl/workbook.xml"/>
        </Relationships>""",
    "xl/workbook.xml": f"""
        <workbook xmlns="{SHEET_NS}" xmlns:r="{DOC_REL}">
          <sheets><sheet name="Charges" sheetId="1" r:id="report"/></sheets>
        </workbook>""",
    "xl/_rels/workbook.xml.rels": f"""
        <Relationships xmlns="{PACKAGE_REL}">
          <Relationship Id="report" Type="{DOC_REL}/worksheet" Target="worksheets/report.xml"/>
        </Relationships>""",
}


def _row(values, row_number: int) -> bytes:
    row = ElementTree.Element("row", {"r": str(row_number)})
    for column, value in enumerate(values):
        # The common charge table has eleven columns.
        reference = f"{chr(ord('A') + column)}{row_number}"
        if value is None:
            continue
        if isinstance(value, bool):
            cell = ElementTree.SubElement(row, "c", {"r": reference, "t": "b"})
            ElementTree.SubElement(cell, "v").text = "1" if value else "0"
            continue
        text = str(value)
        if len(text.encode("utf-16-le", errors="surrogatepass")) // 2 > 32_767:
            raise ValueError("XLSX cell exceeds the text length limit")
        text = EXCEL_ESCAPE.sub(lambda match: "_x005F_" + match[0][1:], text)
        text = INVALID_XML.sub(lambda match: f"_x{ord(match[0]):04X}_", text)
        cell = ElementTree.SubElement(row, "c", {"r": reference, "t": "inlineStr"})
        inline = ElementTree.SubElement(cell, "is")
        ElementTree.SubElement(inline, "t", {XML_SPACE: "preserve"}).text = text
    return ElementTree.tostring(row, encoding="utf-8")


def write_charge_xlsx(calculation: dict, target_path: Path) -> None:
    """Write the same charge fields as CSV, protecting text as literal cells."""
    from backend.resources.service import charge_table

    path = Path(target_path)
    with NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        with ZipFile(temporary_path, "w", compression=ZIP_DEFLATED) as archive:
            for name, content in PARTS.items():
                archive.writestr(name, content.strip())
            with archive.open("xl/worksheets/report.xml", "w") as sheet:
                sheet.write(f'<worksheet xmlns="{SHEET_NS}"><sheetData>'.encode())
                for row_number, values in enumerate(charge_table(calculation), 1):
                    if row_number > 1_048_576:
                        raise ValueError("XLSX worksheet exceeds the row limit")
                    sheet.write(_row(values, row_number))
                sheet.write(b"</sheetData></worksheet>")
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)
