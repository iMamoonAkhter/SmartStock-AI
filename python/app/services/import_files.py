"""Bounded CSV/XLSX content inspection. No uploaded filename becomes a path."""

import csv
import io
import math
import re
import zipfile
from datetime import date, datetime
from pathlib import PurePosixPath
from xml.etree import ElementTree

from openpyxl import load_workbook


class ImportInvalid(ValueError):
    """A safe validation description, independent of internal parser errors."""


MAX_COLUMNS = 100
MAX_CELL = 4000
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
PROTECTED_HEADERS = {"store_id", "product_id", "category_id", "supplier_id", "current_stock", "stock_quantity", "remaining_quantity", "received_quantity", "inventory", "opening_stock"}


def _header(value):
    if not isinstance(value, str):
        raise ImportInvalid("Column headers must be text.")
    value = value.strip()
    if not 1 <= len(value) <= 100 or not re.fullmatch(r"[A-Za-z0-9_ ()/.-]+", value):
        raise ImportInvalid("Column headers must use 1-100 letters, numbers, spaces, underscores or simple punctuation.")
    canonical = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    if canonical in PROTECTED_HEADERS:
        raise ImportInvalid("Protected ownership or current_stock columns are not accepted. Physical inventory changes require audited receiving or adjustments.")
    return value


def _row_values(values):
    result = []
    for value in values:
        if isinstance(value, (datetime, date)):
            value = value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
        if value is None:
            value = ""
        if not isinstance(value, (str, int, float, bool)):
            raise ImportInvalid("The spreadsheet contains an unsupported cell type.")
        if isinstance(value, float) and not math.isfinite(value):
            raise ImportInvalid("Nonfinite numeric spreadsheet cells are not accepted.")
        if len(str(value)) > MAX_CELL:
            raise ImportInvalid(f"Cells must contain at most {MAX_CELL} characters.")
        if isinstance(value, str) and any((ord(c) < 32 and c not in "\r\n\t") or ord(c) == 127 for c in value):
            raise ImportInvalid("The file contains unsupported control characters.")
        result.append(value)
    return result


def _collect(records, max_rows):
    try:
        first = next(records)
    except StopIteration:
        raise ImportInvalid("The file is empty; include a header and at least one data row.") from None
    if not 1 <= len(first) <= MAX_COLUMNS:
        raise ImportInvalid(f"Provide 1-{MAX_COLUMNS} columns.")
    headers = [_header(value) for value in first]
    if len({value.casefold() for value in headers}) != len(headers):
        raise ImportInvalid("Duplicate column headers are not accepted.")
    rows = []
    for number, values in enumerate(records, start=2):
        if len(values) != len(headers):
            raise ImportInvalid(f"Row {number} has a different number of columns than the header.")
        values = _row_values(values)
        if not any(value != "" for value in values):
            continue
        if len(rows) >= max_rows:
            raise ImportInvalid(f"The file exceeds the configured limit of {max_rows} nonempty rows.")
        rows.append((number, dict(zip(headers, values, strict=True))))
    if not rows:
        raise ImportInvalid("Include at least one nonempty data row.")
    return headers, rows


def _worksheet_bounds(archive, member, max_rows):
    """Inspect actual coordinates before openpyxl can allocate missing-cell gaps.

    OOXML's dimension declaration is only a hint and can hide trailing rows.
    All XML declarations were already scanned for forbidden DTD/entities. Clear
    elements as they are consumed so validation remains streaming and bounded.
    """
    maximum_row = maximum_column = previous_row = previous_column = 0
    active_row = None
    with archive.open(member) as stream:
        for event, element in ElementTree.iterparse(stream, events=("start", "end")):
            tag = element.tag.rsplit("}", 1)[-1]
            if event == "start" and tag == "row":
                if active_row is not None:
                    raise ImportInvalid("Nested worksheet rows are not accepted.")
                value = element.attrib.get("r", "")
                if not re.fullmatch(r"[1-9][0-9]{0,6}", value):
                    raise ImportInvalid("Worksheet rows must have explicit valid coordinates.")
                current_row = int(value)
                if current_row <= previous_row or current_row > max_rows + 1:
                    raise ImportInvalid("Worksheet row coordinates are duplicated, unordered or exceed the configured limit.")
                previous_row, previous_column = current_row, 0
                active_row = current_row
                maximum_row = max(maximum_row, current_row)
            elif event == "start" and tag == "c":
                coordinate = element.attrib.get("r", "")
                match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", coordinate)
                if match is None or active_row is None or int(match[2]) != active_row:
                    raise ImportInvalid("Worksheet cells must identify their containing row explicitly.")
                column = 0
                for character in match[1]:
                    column = column * 26 + ord(character) - ord("A") + 1
                if column <= previous_column or column > MAX_COLUMNS:
                    raise ImportInvalid("Worksheet cell coordinates are duplicated, unordered or exceed the column limit.")
                previous_column = column
                maximum_column = max(maximum_column, column)
            if event == "end":
                if tag == "row":
                    active_row = None
                element.clear()
    return maximum_row, maximum_column


def _xlsx_records(content, max_rows):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            files = archive.infolist()
            if len(files) > 1000 or sum(item.file_size for item in files) > MAX_EXPANDED_BYTES:
                raise ImportInvalid("The XLSX archive exceeds safe expanded-size limits.")
            names = {item.filename for item in files}
            if not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(names):
                raise ImportInvalid("The content is not a valid XLSX workbook.")
            for item in files:
                name = item.filename.lower()
                if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or "\\" in name:
                    raise ImportInvalid("The XLSX archive contains unsafe member names.")
                if item.flag_bits & 1 or (item.file_size and item.file_size > max(item.compress_size, 1) * 200):
                    raise ImportInvalid("Encrypted or excessively compressed workbooks are not accepted.")
                if "vbaproject" in name or "externallinks/" in name or "embeddings/" in name:
                    raise ImportInvalid("Macros, external links and embedded files are not accepted.")
                # Reject DTD/entity declarations before an XML parser sees them.
                if name.endswith((".xml", ".rels")):
                    with archive.open(item) as stream:
                        previous = b""
                        while chunk := stream.read(65536):
                            # XML may use UTF-16/32; ASCII declaration tokens
                            # then contain NUL bytes. Inspect that representation
                            # too, without decoding or expanding any entity.
                            fragment = (previous + chunk.replace(b"\x00", b"")).upper()
                            if b"<!DOCTYPE" in fragment or b"<!ENTITY" in fragment:
                                raise ImportInvalid("XML entity declarations are not accepted.")
                            previous = fragment[-32:]
            worksheets = [item for item in files if re.fullmatch(r"xl/worksheets/[^/]+\.xml", item.filename)]
            if len(worksheets) != 1:
                raise ImportInvalid("Provide exactly one worksheet without additional worksheet parts.")
            actual_rows, actual_columns = _worksheet_bounds(archive, worksheets[0], max_rows)
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if len(workbook.worksheets) != 1 or workbook.worksheets[0].sheet_state != "visible":
                raise ImportInvalid("Provide exactly one visible worksheet without hidden additional sheets.")
            sheet = workbook.worksheets[0]
            # The workbook relationship can select an XML part outside the
            # conventional worksheets directory. Never apply a different,
            # unreferenced part's safe bounds to the selected worksheet.
            if str(sheet._worksheet_path).lstrip("/") != worksheets[0].filename:
                raise ImportInvalid("The selected worksheet must match the validated worksheet part.")
            if sheet.max_row is not None and sheet.max_row > max_rows + 1:
                raise ImportInvalid(f"The worksheet exceeds the configured limit of {max_rows} rows.")
            if sheet.max_column is not None and sheet.max_column > MAX_COLUMNS:
                raise ImportInvalid(f"Provide at most {MAX_COLUMNS} columns.")
            if (sheet.max_row is not None and sheet.max_row < actual_rows) or (sheet.max_column is not None and sheet.max_column < actual_columns):
                raise ImportInvalid("Worksheet dimensions do not include all actual rows and cells; re-export a consistent workbook.")
            def records():
                for cells in sheet.iter_rows(min_row=1, max_row=actual_rows, max_col=actual_columns):
                    if any(cell.data_type in {"f", "e"} for cell in cells):
                        raise ImportInvalid("Spreadsheet formulas and error cells are not accepted; export values instead.")
                    yield [cell.value for cell in cells]
            return _collect(iter(records()), max_rows)
        finally:
            workbook.close()
    except ImportInvalid:
        raise
    except Exception:  # noqa: BLE001 - untrusted workbook/parser errors share one safe HTTP boundary
        raise ImportInvalid("The content is not a supported, readable XLSX workbook.") from None


def parse_file(filename: str, content: bytes, *, max_rows: int):
    # Browser filenames may contain fake Windows paths: reject rather than use.
    if not filename or len(filename) > 255 or "/" in filename or "\\" in filename or any(ord(c) < 32 for c in filename):
        raise ImportInvalid("Provide a plain filename without directory components.")
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in {"csv", "xlsx"}:
        raise ImportInvalid("Only .csv and .xlsx files are supported.")
    if not content:
        raise ImportInvalid("The uploaded file is empty.")
    if extension == "xlsx":
        return _xlsx_records(content, max_rows)
    try:
        text = content.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise ImportInvalid("CSV must use UTF-8 encoding, with or without a BOM.") from None
    try:
        return _collect(iter(csv.reader(io.StringIO(text, newline=""), delimiter=",", strict=True)), max_rows)
    except csv.Error:
        raise ImportInvalid("Malformed CSV quoting or an oversized cell was detected.") from None
