"""Regenerate the binary sample files (XLSX, DOCX, PDF, PNG label).

Each format is generated only if its library is available; missing
libraries are reported, never faked.

Windows PowerShell:
    .\\.venv\\Scripts\\python.exe tools\\generate_samples.py
"""
from __future__ import annotations

import csv
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES = os.path.join(ROOT, "sample_data")


def load_rows() -> list[dict]:
    with open(os.path.join(SAMPLES, "solar_readings.csv"), newline="",
              encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def make_xlsx(rows: list[dict]) -> str:
    try:
        import openpyxl
    except ImportError:
        return "SKIP xlsx (openpyxl not installed)"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Solar Readings"
    header = list(rows[0].keys())
    ws.append(header)
    for row in rows:
        ws.append([row[h] for h in header])
    path = os.path.join(SAMPLES, "solar_readings.xlsx")
    wb.save(path)
    return f"OK   {path}"


def make_docx(rows: list[dict]) -> str:
    try:
        import docx
    except ImportError:
        return "SKIP docx (python-docx not installed)"
    doc = docx.Document()
    doc.add_heading("SolarPulse Rooftop Array A — Daily Report", level=1)
    doc.add_paragraph(
        "Monocrystalline photovoltaic array. Rated power: 820 W. "
        "Panel efficiency: 21.4 %. Voltage: 40.1 V. Current: 20.4 A.")
    cols = ["timestamp", "irradiance_w_m2", "temperature_c", "power_w"]
    table = doc.add_table(rows=1, cols=len(cols))
    for i, col in enumerate(cols):
        table.rows[0].cells[i].text = col
    for row in rows[2:9]:
        cells = table.add_row().cells
        for i, col in enumerate(cols):
            cells[i].text = str(row[col])
    path = os.path.join(SAMPLES, "solar_report.docx")
    doc.save(path)
    return f"OK   {path}"


def make_pdf(rows: list[dict]) -> str:
    """Minimal hand-written PDF (no dependency) with a text table."""
    lines = [
        "SolarPulse Rooftop Array A - Daily Solar Report",
        "Date: 2026-12-15",
        "Rated power: 820 W   Panel efficiency: 21.4 %",
        "Voltage: 40.1 V   Current: 20.4 A   Irradiance: 950 W/m2",
        "",
        "timestamp            irradiance_w_m2   power_w",
    ]
    for row in rows[2:9]:
        lines.append(f"{row['timestamp']}   {row['irradiance_w_m2']:>8}          "
                     f"{row['power_w']:>8}")
    content_lines = ["BT /F1 11 Tf 50 800 Td"]
    for i, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if i:
            content_lines.append("0 -16 Td")
        content_lines.append(f"({escaped}) Tj")
    content_lines.append("ET")
    stream = "\n".join(content_lines).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    path = os.path.join(SAMPLES, "solar_report.pdf")
    with open(path, "wb") as fh:
        fh.write(bytes(out))
    return f"OK   {path}"


def make_png() -> str:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return "SKIP png (Pillow not installed)"
    image = Image.new("RGB", (900, 520), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([20, 20, 880, 500], outline="black", width=4)
    lines = [
        "SOLARPULSE PANEL LABEL",
        "Monocrystalline PV Module",
        "Rated Power: 410 W",
        "Voltage: 40.1 V",
        "Current: 10.2 A",
        "Efficiency: 21.4 %",
        "Irradiance: 1000 W/m2 (STC)",
    ]
    y = 60
    for line in lines:
        draw.text((60, y), line, fill="black")
        y += 58
    path = os.path.join(SAMPLES, "panel_label.png")
    image.save(path)
    return f"OK   {path}"


def main() -> int:
    rows = load_rows()
    for message in (make_xlsx(rows), make_docx(rows), make_pdf(rows), make_png()):
        print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
