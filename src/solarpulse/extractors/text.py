"""Plain-text / Markdown extraction and solar-parameter detection."""
from __future__ import annotations

import re
from typing import Any

from ..standardization import parse_number

# label pattern -> (canonical field, unit)
_PARAMETER_PATTERNS: list[tuple[str, str, str]] = [
    (r"irradiance|ghi|solar radiation", "irradiance_w_m2", "W/m²"),
    (r"temperature|temp", "temperature_c", "°C"),
    (r"humidity", "humidity_pct", "%"),
    (r"wind speed", "wind_speed_ms", "m/s"),
    (r"voltage|vmp|voc", "voltage_v", "V"),
    (r"current|imp|isc", "current_a", "A"),
    (r"power output|power|rated power|pmax", "power_w", "W"),
    (r"energy|yield", "energy_kwh", "kWh"),
    (r"efficiency", "panel_efficiency_pct", "%"),
    (r"cloud cover", "cloud_cover_pct", "%"),
]

_DATE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?\b"
    r"|\b\d{1,2}/\d{1,2}/\d{4}(?:\s+\d{1,2}:\d{2})?\b"
)


def decode_text(data: bytes) -> tuple[str, list[str]]:
    warnings: list[str] = []
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            if encoding not in ("utf-8-sig", "utf-8"):
                warnings.append(f"Text decoded as {encoding} (not UTF-8).")
            return text, warnings
        except UnicodeDecodeError:
            continue
    warnings.append("Text could not be decoded cleanly; replacement characters used.")
    return data.decode("utf-8", errors="replace"), warnings


def detect_parameters(text: str) -> dict[str, Any]:
    """Find labelled solar parameters like 'Voltage: 37.5 V' in free text.

    These are *candidates for user verification*, never auto-imported.
    """
    found: dict[str, Any] = {}
    for line in text.splitlines():
        if line.strip().startswith("|"):
            continue  # table rows/headers are rows, not labelled parameters
        lowered = line.lower()
        for pattern, field, unit in _PARAMETER_PATTERNS:
            if field in found:
                continue
            # The number must not be glued to a word/unit (e.g. the "2" in
            # "irradiance_w_m2" is not a measurement).
            m = re.search(
                rf"(?:{pattern})\b[^0-9\-]{{0,25}}(?<![a-z0-9_])(-?\d+(?:\.\d+)?)",
                lowered)
            if m:
                value = parse_number(m.group(1))
                if value is not None:
                    found[field] = {"value": value, "unit": unit, "source_line": line.strip()}
    dates = _DATE_RE.findall(text)
    if dates:
        found["_dates_found"] = dates[:20]
    return found


def extract_markdown_tables(text: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
                continue  # separator row
            current.append(cells)
        else:
            if len(current) >= 2:
                tables.append(current)
            current = []
    if len(current) >= 2:
        tables.append(current)
    return tables


def table_to_rows(table: list[list[str]]) -> list[dict[str, Any]]:
    if len(table) < 2:
        return []
    header = [h.strip() or f"column_{i+1}" for i, h in enumerate(table[0])]
    rows = []
    for raw in table[1:]:
        row = {header[i]: (raw[i] if i < len(raw) else "") for i in range(len(header))}
        if any(str(v).strip() for v in row.values()):
            rows.append(row)
    return rows


def extract_text_document(data: bytes) -> dict[str, Any]:
    text, warnings = decode_text(data)
    tables = extract_markdown_tables(text)
    rows: list[dict[str, Any]] = []
    for table in tables:
        rows.extend(table_to_rows(table))
    # Also recognise simple "key: value" parameter blocks as a single row
    # candidate — clearly labelled, still requires verification.
    params = detect_parameters(text)
    return {
        "text": text,
        "rows": rows,
        "tables": tables,
        "detected_parameters": params,
        "warnings": warnings,
        "errors": [],
        "metadata": {"characters": len(text), "lines": text.count("\n") + 1},
    }
