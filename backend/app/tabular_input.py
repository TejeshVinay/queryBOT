"""Literal-only parser for the isolated analytical upload worker."""

import base64
import csv
import io
import re
import unicodedata
from datetime import date, datetime, time
from zipfile import ZipFile


def workbook_rows(raw, sheet_name, limits):
    from defusedxml.ElementTree import fromstring
    from openpyxl import load_workbook

    max_entries, max_member, max_uncompressed, max_sheets, _ = limits
    with ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > max_entries or sum(item.file_size for item in entries) > max_uncompressed:
            raise ValueError("archive limit exceeded")
        seen = set()
        for item in entries:
            name = item.filename.lower()
            invalid = (name in seen or name.startswith("/") or ".." in name.split("/") or "\\" in name
                       or item.flag_bits & 1 or item.file_size > max_member)
            active = "vbaproject" in name or name.startswith(("xl/externallinks/", "xl/embeddings/", "xl/activex/"))
            if invalid or active:
                raise ValueError("unsupported workbook content")
            seen.add(name)
            if name.endswith((".xml", ".rels")):
                with archive.open(item) as member:
                    payload = member.read(max_member + 1)
                if len(payload) > max_member:
                    raise ValueError("archive entry limit exceeded")
                tree = fromstring(payload, forbid_dtd=True, forbid_entities=True, forbid_external=True)
                if name.endswith(".rels") and any(node.get("TargetMode") == "External" for node in tree):
                    raise ValueError("external workbook links are unsupported")
                if re.fullmatch(r"xl/worksheets/[^/]+\.xml", name):
                    for node in tree.iter():
                        if not node.tag.endswith("}c"):
                            continue
                        position = re.fullmatch(r"([A-Z]+)([0-9]+)", node.get("r", ""))
                        if position is None:
                            raise ValueError("invalid workbook cell coordinate")
                        column = 0
                        for letter in position[1]:
                            column = column * 26 + ord(letter) - ord("A") + 1
                        if column > 128 or int(position[2]) > limits[-1] + 1:
                            raise ValueError("worksheet dimension exceeds import limits")
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        if len(workbook.worksheets) > max_sheets:
            raise ValueError("worksheet limit exceeded")
        if sheet_name:
            sheet = workbook[sheet_name]
        elif len(workbook.worksheets) == 1:
            sheet = workbook.worksheets[0]
        else:
            raise ValueError("choose a worksheet")
        if sheet.max_column and sheet.max_column > 128:
            raise ValueError("column limit exceeded")
        sheet.reset_dimensions()
        for cells in sheet.iter_rows(max_col=129):
            last = 0
            row = []
            for index, cell in enumerate(cells):
                if cell.data_type in {"f", "e"}:
                    raise ValueError("only literal spreadsheet cells are supported")
                if cell.value is not None:
                    last = index + 1
                value = cell.value
                if isinstance(value, (date, datetime, time)):
                    value = value.isoformat()
                row.append(None if value is None else str(value))
            if last > 128:
                raise ValueError("column limit exceeded")
            yield row[:last]
    finally:
        workbook.close()


def parse_table(format_name, encoded, sheet_name, limits):
    raw = base64.b64decode(encoded, validate=True)
    if format_name == "csv":
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    elif format_name == "xlsx":
        reader = workbook_rows(raw, sheet_name, limits)
    else:
        raise ValueError("unsupported file format")
    headers = next(reader, ())
    if any(not isinstance(header, str) for header in headers):
        raise ValueError("every column requires a name")
    headers = [header.strip() for header in headers]
    if not 1 <= len(headers) <= 128 or any(not 1 <= len(header) <= 128 for header in headers):
        raise ValueError("invalid table header")
    keys = {unicodedata.normalize("NFKC", header).casefold() for header in headers}
    if len(keys) != len(headers) or any(any(ord(char) < 32 for char in header) for header in headers):
        raise ValueError("duplicate or invalid table header")
    items = []
    for index, row in enumerate(reader):
        if index >= limits[-1]:
            raise ValueError("row limit exceeded")
        if not row:
            continue
        if len(row) > len(headers) or (format_name == "csv" and len(row) != len(headers)):
            raise ValueError("row does not match the column count")
        if any(cell is not None and (len(cell) > 8192 or "\x00" in cell) for cell in row):
            raise ValueError("unsupported cell value")
        items.append(row + [None] * (len(headers) - len(row)))
    if not items:
        raise ValueError("file contains no data rows")
    return {"columns": headers, "rows": items}
