"""Document extractors: PDF and DOCX.

PDF: PyMuPDF (fitz) first, pdfplumber second — both optional, with a
clear install message if neither is present. Password-protected and
corrupted PDFs produce a readable error, never a crash.

DOCX: python-docx if installed, otherwise a standard-library fallback
that reads ``word/document.xml`` from the DOCX zip container, so DOCX
text/tables still work in a minimal install.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import Any

from .text import detect_parameters, table_to_rows


def _base(text="", rows=None, tables=None, warnings=None, errors=None, metadata=None):
    return {"text": text, "rows": rows or [], "tables": tables or [],
            "detected_parameters": detect_parameters(text) if text else {},
            "warnings": warnings or [], "errors": errors or [],
            "metadata": metadata or {}}


def _rows_from_tables(tables: list[list[list[str]]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for table in tables:
        rows.extend(table_to_rows(table))
    return rows


_DATE_CELL = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$"
    r"|^\d{1,2}/\d{1,2}/\d{4}(?:\s+\d{1,2}:\d{2})?$")
_UNIT_CELL = re.compile(r"^\(.*\)$")


def _rows_from_text_lines(text: str) -> list[dict[str, Any]]:
    """Reconstruct a table from PDF plain text when no ruled table
    was detected (borderless tables): PyMuPDF emits one cell per
    line, so find a header block (starting at a Date/Timestamp cell,
    unit lines like ``(W/m²)`` merged into the previous header)
    followed by date-led data rows chunked by the header width.
    Returns [] unless the pattern is clear — never guesses rows.
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for start, line in enumerate(lines):
        if line.lower() not in ("date", "timestamp", "datetime"):
            continue
        headers: list[str] = []
        index = start
        while index < len(lines) and not _DATE_CELL.match(lines[index]):
            cell = lines[index]
            if _UNIT_CELL.match(cell) and headers:
                headers[-1] = f"{headers[-1]} {cell}"
            elif len(cell) <= 40:
                headers.append(cell)
            else:
                break
            index += 1
            if len(headers) > 30:
                break
        if len(headers) < 3 or index >= len(lines):
            continue
        width = len(headers)
        data_lines = lines[index:]
        # Drop repeated header blocks between pages.
        rows: list[dict[str, Any]] = []
        pos = 0
        while pos + width <= len(data_lines):
            chunk = data_lines[pos:pos + width]
            if chunk[0].lower() in ("date", "timestamp", "datetime"):
                # Skip a repeated header block (headers + unit lines).
                pos += 1
                skipped = 1
                while pos < len(data_lines) and skipped < width + 10 \
                        and not _DATE_CELL.match(data_lines[pos]):
                    pos += 1
                    skipped += 1
                continue
            if not _DATE_CELL.match(chunk[0]):
                break
            rows.append(dict(zip(headers, chunk)))
            pos += width
        if rows:
            return table_to_rows([headers] + [[str(r[h]) for h in headers]
                                              for r in rows])
    return []


# --------------------------------------------------------------------- PDF
def _pdf_stdlib(data: bytes) -> dict[str, Any] | None:
    """Best-effort PDF text extraction with only the standard library.

    Handles uncompressed and FlateDecode content streams containing
    ``(text) Tj`` / ``[...] TJ`` operators — enough for simple generated
    reports. Returns None when it cannot find text, so the caller can
    give the honest "install PyMuPDF" message instead.
    """
    lines: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = match.group(1)
        for candidate in (raw, None):
            try:
                content = candidate if candidate is not None else zlib.decompress(raw)
                break
            except zlib.error:
                content = b""
        if not content:
            continue
        for string_match in re.finditer(rb"\((?:\\.|[^()\\])*\)\s*Tj", content):
            token = string_match.group(0)
            inner = token[1:token.rindex(b")")]
            text = (inner.replace(b"\\(", b"(").replace(b"\\)", b")")
                    .replace(b"\\\\", b"\\").decode("latin-1").strip())
            if text:
                lines.append(text)
    if not lines:
        return None
    text = "\n".join(lines)
    # Recover a simple whitespace table: header line of known column
    # names followed by timestamped rows.
    rows: list[dict[str, Any]] = []
    header: list[str] | None = None
    for line in lines:
        tokens = line.split()
        if header is None and "timestamp" in tokens and len(tokens) >= 2:
            header = tokens
            continue
        if header:
            stamp = re.match(r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(.*)$", line)
            if stamp:
                values = stamp.group(2).split()
                row = {header[0]: stamp.group(1)}
                for col, value in zip(header[1:], values):
                    row[col] = value
                rows.append(row)
    return _base(text, rows, [],
                 warnings=["Read with the built-in PDF text fallback "
                           "(install PyMuPDF for full table/layout extraction)."],
                 metadata={"engine": "stdlib-pdf-text"})


def extract_pdf(data: bytes) -> dict[str, Any]:
    if b"/Encrypt" in data[:65536]:
        # Still try: some PDFs are encrypted with an empty user password.
        protected_hint = True
    else:
        protected_hint = False

    # 1) PyMuPDF
    try:
        import fitz  # PyMuPDF, optional
    except ImportError:
        fitz = None
    if fitz is not None:
        try:
            doc = fitz.open(stream=data, filetype="pdf")
            if doc.needs_pass:
                return _base(errors=["PDF is password-protected. Remove the "
                                     "password and upload it again."])
            pages, tables = [], []
            for page in doc:
                pages.append(page.get_text())
                try:
                    for table in page.find_tables().tables:
                        extracted = [[(c or "").strip() for c in row]
                                     for row in table.extract()]
                        if len(extracted) >= 2:
                            tables.append(extracted)
                except Exception:
                    pass  # table detection is best-effort
            text = "\n\n".join(pages)
            warnings = [] if text.strip() else [
                "No embedded text found — this may be a scanned PDF. "
                "OCR of scanned PDFs is not built in; export pages as "
                "images and use the image import instead."]
            rows = _rows_from_tables(tables) or _rows_from_text_lines(text)
            return _base(text, rows, tables, warnings,
                         metadata={"pages": len(pages), "engine": "PyMuPDF"})
        except Exception as exc:
            return _base(errors=[f"Could not read PDF (corrupted?): {exc}"])

    # 2) pdfplumber
    try:
        import pdfplumber  # optional
    except ImportError:
        pdfplumber = None
    if pdfplumber is not None:
        try:
            pages, tables = [], []
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                for page in pdf.pages:
                    pages.append(page.extract_text() or "")
                    for table in page.extract_tables() or []:
                        cleaned = [[(c or "").strip() for c in row] for row in table]
                        if len(cleaned) >= 2:
                            tables.append(cleaned)
            text = "\n\n".join(pages)
            rows = _rows_from_tables(tables) or _rows_from_text_lines(text)
            return _base(text, rows, tables,
                         metadata={"pages": len(pages), "engine": "pdfplumber"})
        except Exception as exc:
            msg = str(exc)
            if "password" in msg.lower() or protected_hint:
                msg = "PDF appears to be password-protected. Remove the password and retry."
            return _base(errors=[f"Could not read PDF: {msg}"])

    fallback = _pdf_stdlib(data)
    if fallback is not None and not protected_hint:
        return fallback
    hint = " The file also appears password-protected." if protected_hint else ""
    return _base(errors=[
        "PDF support needs PyMuPDF or pdfplumber for this file. In PowerShell run: "
        ".\\.venv\\Scripts\\python.exe -m pip install PyMuPDF" + hint])


# -------------------------------------------------------------------- DOCX
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_stdlib(data: bytes) -> dict[str, Any]:
    """Fallback DOCX reader using only zipfile + ElementTree."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        return _base(errors=[f"Could not open DOCX (corrupted?): {exc}"])
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        return _base(errors=[f"Corrupted DOCX document XML: {exc}"])

    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []
    body = root.find(f"{_W}body")
    if body is None:
        return _base(errors=["DOCX has no document body."])
    for child in body:
        if child.tag == f"{_W}p":
            text = "".join(t.text or "" for t in child.iter(f"{_W}t"))
            if text.strip():
                paragraphs.append(text)
        elif child.tag == f"{_W}tbl":
            table = []
            for tr in child.findall(f"{_W}tr"):
                cells = []
                for tc in tr.findall(f"{_W}tc"):
                    cells.append(" ".join(
                        "".join(t.text or "" for t in p.iter(f"{_W}t"))
                        for p in tc.findall(f"{_W}p")).strip())
                table.append(cells)
            if len(table) >= 2:
                tables.append(table)
                paragraphs.extend(" | ".join(row) for row in table)
    text = "\n".join(paragraphs)
    return _base(text, _rows_from_tables(tables), tables,
                 warnings=["Read with the built-in DOCX fallback "
                           "(install python-docx for full fidelity)."],
                 metadata={"engine": "stdlib-zip-xml", "tables": len(tables)})


def extract_docx(data: bytes) -> dict[str, Any]:
    try:
        import docx  # python-docx, optional
    except ImportError:
        return _docx_stdlib(data)
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception:
        return _docx_stdlib(data)
    paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
    tables: list[list[list[str]]] = []
    for table in document.tables:
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        if len(rows) >= 2:
            tables.append(rows)
    text = "\n".join(paragraphs + [" | ".join(r) for t in tables for r in t])
    return _base(text, _rows_from_tables(tables), tables,
                 metadata={"engine": "python-docx", "tables": len(tables),
                           "paragraphs": len(paragraphs)})


def looks_like_measurement_table(table: list[list[str]]) -> bool:
    if len(table) < 2:
        return False
    header = " ".join(table[0]).lower()
    return bool(re.search(r"irradiance|voltage|current|power|temperature|timestamp|date|time", header))
