"""Structured extractors: CSV, TSV, JSON, XML, XLSX, XLS, Parquet, API."""
from __future__ import annotations

import csv
import io
import json
import xml.etree.ElementTree as ET
from typing import Any

from .text import decode_text


def _result(rows, warnings=None, errors=None, metadata=None, text=""):
    return {"rows": rows, "text": text, "tables": [],
            "detected_parameters": {}, "warnings": warnings or [],
            "errors": errors or [], "metadata": metadata or {}}


def _clean_rows(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for raw in raw_rows:
        row = {(str(k).strip() if k is not None else ""): v
               for k, v in raw.items() if k is not None and str(k).strip()}
        if any(v is not None and str(v).strip() != "" for v in row.values()):
            rows.append(row)
    return rows


def extract_delimited(data: bytes, delimiter: str | None = None) -> dict[str, Any]:
    text, warnings = decode_text(data)
    sample = text[:8192]
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
        except csv.Error:
            delimiter = ","
            warnings.append("Delimiter could not be detected; comma assumed.")
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        return _result([], warnings, ["No header row found in delimited file."])
    rows = _clean_rows(list(reader))
    return _result(rows, warnings, metadata={"delimiter": delimiter,
                                              "columns": reader.fieldnames})


def _records_from_json(payload: Any) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    if isinstance(payload, list):
        if payload and all(isinstance(item, dict) for item in payload):
            return _clean_rows(payload), warnings
        return [{"value": item} for item in payload], warnings
    if isinstance(payload, dict):
        # Common API shapes: {"data": [...]}, {"readings": [...]}, ...
        for key in ("data", "readings", "records", "results", "measurements", "items"):
            value = payload.get(key)
            if isinstance(value, list) and value and all(isinstance(i, dict) for i in value):
                warnings.append(f"Records taken from top-level '{key}' array.")
                return _clean_rows(value), warnings
        # Any other list-of-objects value?
        for key, value in payload.items():
            if isinstance(value, list) and value and all(isinstance(i, dict) for i in value):
                warnings.append(f"Records taken from top-level '{key}' array.")
                return _clean_rows(value), warnings
        return [_flatten(payload)], warnings
    return [{"value": payload}], warnings


def _flatten(obj: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in obj.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, prefix=f"{name}."))
        elif isinstance(value, list):
            flat[name] = json.dumps(value)
        else:
            flat[name] = value
    return flat


def extract_json(data: bytes) -> dict[str, Any]:
    text, warnings = decode_text(data)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return _result([], warnings, [f"Invalid JSON: {exc}"], text=text[:2000])
    rows, extra = _records_from_json(payload)
    rows = [_flatten(r) if any(isinstance(v, dict) for v in r.values()) else r for r in rows]
    return _result(rows, warnings + extra, text=text[:2000])


def extract_xml(data: bytes) -> dict[str, Any]:
    text, warnings = decode_text(data)
    # ElementTree does not resolve external entities; still refuse DTDs.
    if "<!DOCTYPE" in text[:2000].upper():
        return _result([], warnings, ["XML with a DOCTYPE/DTD is refused for safety."])
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        return _result([], warnings, [f"Invalid XML: {exc}"], text=text[:2000])

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    # Repeated child elements of the root (or of a wrapper) become rows.
    children = list(root)
    rows: list[dict[str, Any]] = []
    if children and len({local(c.tag) for c in children}) == 1 and len(children) > 1:
        record_elements = children
    elif children:
        # e.g. <solar><readings><reading/>...</readings></solar>
        record_elements = []
        for child in children:
            grandchildren = list(child)
            if len(grandchildren) > 1 and len({local(g.tag) for g in grandchildren}) == 1:
                record_elements = grandchildren
                break
        if not record_elements:
            record_elements = children
    else:
        record_elements = [root]

    for element in record_elements:
        row: dict[str, Any] = {f"@{k}": v for k, v in element.attrib.items()}
        for child in element:
            row[local(child.tag)] = (child.text or "").strip()
        if not row and (element.text or "").strip():
            row = {local(element.tag): element.text.strip()}
        if row:
            rows.append(row)
    return _result(_clean_rows(rows), warnings, text=text[:2000],
                   metadata={"root_element": local(root.tag)})


def extract_xlsx(data: bytes) -> dict[str, Any]:
    try:
        import openpyxl  # optional
    except ImportError:
        return _result([], errors=[
            "XLSX support needs openpyxl. In PowerShell run: "
            ".\\.venv\\Scripts\\python.exe -m pip install openpyxl"])
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # corrupt / password-protected workbooks land here
        return _result([], errors=[f"Could not open XLSX (corrupted or password-protected?): {exc}"])
    warnings: list[str] = []
    sheet = workbook[workbook.sheetnames[0]]
    if len(workbook.sheetnames) > 1:
        warnings.append(f"Workbook has {len(workbook.sheetnames)} sheets "
                        f"({', '.join(workbook.sheetnames)}); first sheet imported.")
    iterator = sheet.iter_rows(values_only=True)
    try:
        header = [str(c).strip() if c is not None else f"column_{i+1}"
                  for i, c in enumerate(next(iterator))]
    except StopIteration:
        return _result([], warnings, ["Spreadsheet is empty."])
    rows = _clean_rows([dict(zip(header, values)) for values in iterator])
    return _result(rows, warnings, metadata={"sheets": workbook.sheetnames})


def extract_xls(data: bytes) -> dict[str, Any]:
    try:
        import xlrd  # optional, legacy .xls only
    except ImportError:
        return _result([], errors=[
            "Legacy XLS support needs xlrd. In PowerShell run: "
            ".\\.venv\\Scripts\\python.exe -m pip install xlrd"])
    try:
        book = xlrd.open_workbook(file_contents=data)
        sheet = book.sheet_by_index(0)
        header = [str(c).strip() or f"column_{i+1}"
                  for i, c in enumerate(sheet.row_values(0))]
        rows = _clean_rows([dict(zip(header, sheet.row_values(r)))
                             for r in range(1, sheet.nrows)])
        return _result(rows, metadata={"sheets": book.sheet_names()})
    except Exception as exc:
        return _result([], errors=[f"Could not open XLS (corrupted or password-protected?): {exc}"])


def extract_parquet(data: bytes) -> dict[str, Any]:
    try:
        import pyarrow.parquet as pq  # optional
    except ImportError:
        return _result([], errors=[
            "Parquet support needs pyarrow. In PowerShell run: "
            ".\\.venv\\Scripts\\python.exe -m pip install pyarrow"])
    try:
        table = pq.read_table(io.BytesIO(data))
        return _result(_clean_rows(table.to_pylist()),
                       metadata={"columns": table.column_names})
    except Exception as exc:
        return _result([], errors=[f"Could not read Parquet file: {exc}"])


def parse_api_response(data: bytes, content_type: str = "") -> dict[str, Any]:
    """Parse an API response body (JSON or CSV) through the same pipeline."""
    ctype = content_type.lower()
    stripped = data.lstrip()
    if "json" in ctype or stripped[:1] in (b"{", b"["):
        result = extract_json(data)
    elif "csv" in ctype or "text" in ctype:
        result = extract_delimited(data)
    else:
        result = extract_json(data)
        if result["errors"]:
            result = extract_delimited(data)
    result["metadata"]["source"] = "api_response"
    result["metadata"]["content_type"] = content_type
    return result
