"""Read the provisional grouping workbook format without evaluating formulas."""
from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from openpyxl import Workbook, load_workbook

from app.contracts.errors import AppError, ErrorCode

_FIELDS = {
    "grouping id": "grouping_id",
    "grouping key": "grouping_key",
    "grouping description": "grouping_description",
    "source system": "source_system",
    "alert description": "alert_description",
    "rule owner": "rule_owner",
    "rule type": "rule_type",
    "relevant data fields": "relevant_data_fields",
    "natural language grouping rule": "natural_language_grouping_rule",
    "expected grouping outcome": "expected_grouping_outcome",
    "quantitative attribute": "quantitative_attribute",
    "comparison": "comparison",
    "threshold": "threshold",
    "membership points": "membership_points",
    "membership threshold": "membership_threshold",
    "expected grouped alerts": "expected_grouped_alerts",
    "expected groups": "expected_groups",
    "expected alert ids": "expected_alert_ids",
    "expected alert groups": "expected_alert_groups",
    "business rationale": "business_rationale",
    "minimum confidence level": "minimum_confidence_level",
    "rule status": "rule_status",
    "rule version": "rule_version",
    "approved by": "approved_by",
    "last updated": "last_updated",
}
_REQUIRED = {"grouping_id", "natural_language_grouping_rule"}


def example_workbook() -> bytes:
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Example rules")
    sheet.append(["Grouping ID", "Grouping Description", "Relevant Data Fields",
                  "Natural Language Grouping Rule", "Expected Grouping Outcome", "Quantitative Attribute",
                  "Comparison", "Threshold", "Membership Points", "Membership Threshold",
                  "Expected Grouped Alerts", "Expected Groups", "Expected Alert IDs", "Business Rationale",
                  "Expected Alert Groups"])
    sheet.append(["EXAMPLE-001", "Illustrative rule for a synthetic alert fixture", "Account, Channel",
                  "For eligible alerts, group records with the same account and channel when at least two records match.",
                  "A candidate group for each matching account and channel"])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _guard_archive(content, settings):
    with ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > settings.xlsx_max_entries or sum(e.file_size for e in entries) > settings.xlsx_uncompressed_max_bytes:
            raise AppError(ErrorCode.QUERY_CAP, "workbook archive limit exceeded")
        seen = set()
        for entry in entries:
            name = entry.filename.lower()
            if name in seen or name.startswith("/") or ".." in name.split("/") or entry.flag_bits & 1:
                raise AppError(ErrorCode.INVALID_ARGS, "invalid workbook archive member")
            seen.add(name)
            if entry.file_size > settings.xlsx_max_entry_uncompressed_bytes:
                raise AppError(ErrorCode.QUERY_CAP, "workbook archive entry limit exceeded")
            if ("vbaproject" in name or name.startswith(("xl/externallinks/", "xl/embeddings/", "xl/activex/"))):
                raise AppError(ErrorCode.INVALID_ARGS, "workbook contains unsupported active content")
            if name.endswith((".xml", ".rels")):
                with archive.open(entry) as stream:
                    payload = stream.read(settings.xlsx_max_entry_uncompressed_bytes + 1)
                if len(payload) > settings.xlsx_max_entry_uncompressed_bytes:
                    raise AppError(ErrorCode.QUERY_CAP, "workbook archive entry limit exceeded")
                fromstring(payload, forbid_dtd=True, forbid_entities=True, forbid_external=True)


def parse_workbook(content: bytes, settings, *, max_rules: int = 500) -> list[dict]:
    if not content or len(content) > settings.upload_max_bytes:
        raise AppError(ErrorCode.QUERY_CAP, "invalid workbook size")
    try:
        _guard_archive(content, settings)
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except AppError:
        raise
    except (BadZipFile, DefusedXmlException, KeyError, ValueError, OSError, SyntaxError) as exc:
        raise AppError(ErrorCode.INVALID_ARGS, "invalid Excel workbook") from exc
    try:
        if len(workbook.worksheets) > settings.import_max_sheets:
            raise AppError(ErrorCode.QUERY_CAP, "too many worksheets")
        rules = []
        seen_ids = set()
        aliases = dict(_FIELDS)
        for header, key in settings.workbook_header_aliases.items():
            name = " ".join(header.lower().split())
            if not name or key not in _FIELDS.values() or (name in _FIELDS and _FIELDS[name] != key):
                raise AppError(ErrorCode.INVALID_ARGS, "invalid workbook header mapping")
            aliases[name] = key
        for sheet in workbook.worksheets:
            # Read-only worksheet dimensions are hints, so enforce limits while iterating as well.
            if sheet.max_column is not None and sheet.max_column > 64:
                raise AppError(ErrorCode.QUERY_CAP, "too many workbook columns")
            rows = sheet.iter_rows(max_col=64)
            header = next(rows, ())
            fields = [aliases.get(" ".join(str(cell.value or "").lower().split())) for cell in header]
            identified = [field for field in fields if field is not None]
            if not _REQUIRED.issubset(identified):
                continue
            if len(identified) != len(set(identified)):
                raise AppError(ErrorCode.INVALID_ARGS, "duplicate workbook column")
            for index, row in enumerate(rows, start=2):
                if index > max_rules + 1:
                    raise AppError(ErrorCode.QUERY_CAP, "too many workbook rows")
                if not any(cell.value is not None for cell in row):
                    continue
                if len(rules) >= max_rules:
                    raise AppError(ErrorCode.QUERY_CAP, "too many workbook rules")
                values = {}
                for field, cell in zip(fields, row):
                    if field is None or cell.value is None:
                        continue
                    if cell.data_type in {"f", "e"}:
                        raise AppError(ErrorCode.INVALID_ARGS, f"workbook row {index} must contain literal values")
                    value = cell.value.isoformat() if isinstance(cell.value, (datetime, date)) else str(cell.value).strip()
                    if len(value) > 2000:
                        raise AppError(ErrorCode.QUERY_CAP, f"workbook row {index} field is too long")
                    values[field] = value
                if not all(values.get(field) for field in _REQUIRED):
                    raise AppError(ErrorCode.INVALID_ARGS, f"workbook row {index} is missing a required field")
                identifier = values["grouping_id"].casefold()
                if identifier in seen_ids:
                    raise AppError(ErrorCode.INVALID_ARGS, f"workbook row {index} repeats a grouping ID")
                seen_ids.add(identifier)
                rules.append({"sheet": sheet.title, "row": index, "fields": values})
        if not rules:
            raise AppError(ErrorCode.INVALID_ARGS, "workbook has no supported rule rows")
        return rules
    finally:
        workbook.close()
