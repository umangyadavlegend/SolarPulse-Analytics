"""Download/export of extracted or imported rows in many formats.

Only stdlib + openpyxl / PyMuPDF (already in requirements.txt).
Rows are plain dicts; missing values stay empty — never invented.
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
from xml.sax.saxutils import escape as xml_escape

# format -> (extension, content type)
FORMATS = {
    "csv": ("csv", "text/csv; charset=utf-8"),
    "tsv": ("tsv", "text/tab-separated-values; charset=utf-8"),
    "json": ("json", "application/json"),
    "xml": ("xml", "application/xml"),
    "md": ("md", "text/markdown; charset=utf-8"),
    "txt": ("txt", "text/plain; charset=utf-8"),
    "xlsx": ("xlsx",
             "application/vnd.openxmlformats-officedocument."
             "spreadsheetml.sheet"),
    "pdf": ("pdf", "application/pdf"),
}
ALIASES = {"markdown": "md", "excel": "xlsx", "text": "txt"}


def normalise_format(fmt: str) -> str | None:
    fmt = (fmt or "").strip().lower().lstrip(".")
    fmt = ALIASES.get(fmt, fmt)
    return fmt if fmt in FORMATS else None


def columns_of(rows: list[dict]) -> list[str]:
    cols: list[str] = []
    for row in rows:
        for key in row:
            if key not in cols:
                cols.append(str(key))
    return cols


def _cell(value) -> str:
    return "" if value is None else str(value)


def _delimited(rows, cols, delimiter):
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    writer.writerow(cols)
    for row in rows:
        writer.writerow([_cell(row.get(c)) for c in cols])
    return buf.getvalue().encode("utf-8")


def _xml_tag(name: str) -> str:
    tag = re.sub(r"[^A-Za-z0-9_.-]", "_", str(name))
    if not tag or not (tag[0].isalpha() or tag[0] == "_"):
        tag = "field_" + tag
    return tag


def export_rows(rows: list[dict], fmt: str, title: str = "SolarPulse data"):
    """Return (bytes, extension, content_type). Raises ValueError."""
    fmt = normalise_format(fmt)
    if fmt is None:
        raise ValueError(
            "Unsupported download format. Choose one of: "
            + ", ".join(sorted(FORMATS)))
    cols = columns_of(rows)
    ext, ctype = FORMATS[fmt]
    if fmt == "csv":
        return _delimited(rows, cols, ","), ext, ctype
    if fmt == "tsv":
        return _delimited(rows, cols, "\t"), ext, ctype
    if fmt == "json":
        clean = [{c: row.get(c) for c in cols} for row in rows]
        return (json.dumps(clean, indent=2, default=str).encode(),
                ext, ctype)
    if fmt == "xml":
        parts = ['<?xml version="1.0" encoding="UTF-8"?>', "<readings>"]
        for row in rows:
            parts.append("  <reading>")
            for c in cols:
                tag = _xml_tag(c)
                parts.append(f"    <{tag}>{xml_escape(_cell(row.get(c)))}"
                             f"</{tag}>")
            parts.append("  </reading>")
        parts.append("</readings>")
        return "\n".join(parts).encode(), ext, ctype
    if fmt in ("md", "txt"):
        lines = []
        if fmt == "md":
            lines.append(f"# {title}")
            lines.append("")
            lines.append("| " + " | ".join(
                c.replace("|", "\\|") for c in cols) + " |")
            lines.append("| " + " | ".join("---" for _ in cols) + " |")
            for row in rows:
                lines.append("| " + " | ".join(
                    _cell(row.get(c)).replace("|", "\\|")
                    .replace("\n", " ") for c in cols) + " |")
        else:
            lines.append(title)
            lines.append("=" * len(title))
            lines.append("\t".join(cols))
            for row in rows:
                lines.append("\t".join(_cell(row.get(c)) for c in cols))
        return ("\n".join(lines) + "\n").encode(), ext, ctype
    if fmt == "xlsx":
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "SolarPulse data"
        ws.append(cols)
        for row in rows:
            ws.append([row.get(c) for c in cols])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), ext, ctype
    if fmt == "pdf":
        return _pdf(rows, cols, title), ext, ctype
    raise ValueError("Unsupported download format.")  # pragma: no cover


def _pdf(rows, cols, title) -> bytes:
    """Simple text-table PDF via PyMuPDF (already a dependency).

    Caps at 500 rows to keep the file/response sane; the cap is stated
    inside the PDF itself so nothing is silently dropped.
    """
    import fitz  # PyMuPDF

    cap = 500
    shown = rows[:cap]
    doc = fitz.open()
    page_w, page_h = 842, 595  # A4 landscape points
    margin, line_h, font = 36, 13, 8
    usable = page_w - 2 * margin
    col_w = usable / max(len(cols), 1)

    def new_page():
        page = doc.new_page(width=page_w, height=page_h)
        return page, margin

    page, y = new_page()
    page.insert_text((margin, y), title[:110], fontsize=14)
    y += 22
    note = f"{len(rows)} row(s) exported from SolarPulse Analytics."
    if len(rows) > cap:
        note += (f" PDF shows the first {cap}; download CSV/XLSX "
                 "for every row.")
    page.insert_text((margin, y), note, fontsize=9)
    y += 20

    def draw_row(values, bold=False):
        nonlocal page, y
        if y > page_h - margin:
            page, y = new_page()
        for i, value in enumerate(values):
            text = _cell(value)
            max_chars = max(int(col_w / (font * 0.55)), 4)
            if len(text) > max_chars:
                text = text[:max_chars - 1] + "…"
            page.insert_text(
                (margin + i * col_w, y), text, fontsize=font,
                fontname="hebo" if bold else "helv")
        y += line_h

    draw_row(cols, bold=True)
    for row in shown:
        draw_row([row.get(c) for c in cols])
    data = doc.tobytes()
    doc.close()
    return data


def clean_extracted_text(text: str, limit: int = 1500) -> tuple[str, bool]:
    """Strip HTML tags/entities from extracted text and cap its length.

    Fixes previews that showed literal <br/> markup (e.g. from XLSX/PDF
    cell text). Returns (clean_text, truncated).
    """
    if not text:
        return "", False
    # Unescape first so &lt;br/&gt; literals are also cleaned.
    cleaned = html.unescape(text)
    cleaned = re.sub(r"(?i)<br\s*/?>", "\n", cleaned)
    cleaned = re.sub(r"(?i)</(p|div|tr|li|h[1-6])>", "\n", cleaned)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if len(cleaned) > limit:
        return cleaned[:limit].rstrip() + "\n… (truncated)", True
    return cleaned, False


def safe_filename(base: str, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", base or "solarpulse-data")
    stem = stem.strip("-.") or "solarpulse-data"
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    return f"{stem[:80]}.{ext}"
