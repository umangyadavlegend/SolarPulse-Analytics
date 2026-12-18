"""Classify an uploaded file into one of five honest categories.

Only ``structured_solar_dataset`` (and user-verified rows extracted from
documents/images) may feed analytics and ML. A photograph of a panel is
*not* a measurement.
"""
from __future__ import annotations

import re
from typing import Any

from .models import FileCategory
from .standardization import suggest_mapping

SOLAR_KEYWORDS = {
    "solar", "photovoltaic", "pv", "irradiance", "panel", "module",
    "inverter", "kwh", "w/m", "watt", "voltage", "current", "efficiency",
    "ghi", "sunlight", "mppt", "monocrystalline", "polycrystalline",
}

_STRUCTURED_FORMATS = {"csv", "tsv", "xlsx", "xls", "json", "xml", "parquet"}
_DOCUMENT_FORMATS = {"pdf", "docx", "txt", "markdown"}
_IMAGE_FORMATS = {"jpeg", "png", "webp"}


def solar_keyword_score(text: str) -> int:
    lowered = text.lower()
    return sum(1 for kw in SOLAR_KEYWORDS if kw in lowered)


def classify(
    detected_format: str,
    rows: list[dict[str, Any]],
    text: str,
    *,
    ocr_text: str = "",
    image_metadata: dict[str, Any] | None = None,
) -> tuple[FileCategory, str]:
    columns: list[str] = []
    for row in rows:
        for k in row:
            if k not in columns:
                columns.append(k)
    mapping = suggest_mapping(columns)
    numeric_mapped = [f for f in mapping.values() if f != "timestamp"]

    if detected_format in _IMAGE_FORMATS:
        combined = f"{ocr_text}\n{text}"
        if ocr_text.strip() and (solar_keyword_score(combined) >= 1 or re.search(r"\d", ocr_text)):
            return (FileCategory.IMAGE_BASED_DOCUMENT,
                    "Image contains readable text/numbers (OCR). Values must be "
                    "checked and corrected by the user before import.")
        return (FileCategory.SOLAR_PANEL_PHOTOGRAPH,
                "Image has no reliable readable measurements. Treated as a "
                "photograph: it cannot provide electrical performance data "
                "by itself and will not enter analytics/ML.")

    if detected_format in _STRUCTURED_FORMATS:
        if rows and numeric_mapped:
            return (FileCategory.STRUCTURED_SOLAR_DATASET,
                    f"{len(rows)} row(s) with recognised solar column(s): "
                    + ", ".join(sorted(set(numeric_mapped))) + ".")
        if rows and solar_keyword_score(" ".join(columns) + text) >= 2:
            return (FileCategory.STRUCTURED_SOLAR_DATASET,
                    "Tabular data with solar terminology; column mapping needs review.")
        if rows:
            return (FileCategory.UNSUPPORTED_OR_UNRELATED,
                    "Tabular file, but no solar columns or terminology recognised.")
        return (FileCategory.UNSUPPORTED_OR_UNRELATED,
                "Structured file contained no extractable rows.")

    if detected_format in _DOCUMENT_FORMATS:
        if rows and numeric_mapped:
            return (FileCategory.TECHNICAL_DOCUMENT,
                    "Document contains an extractable measurement table. "
                    "Rows require user verification before analytics/ML.")
        if solar_keyword_score(text) >= 2:
            return (FileCategory.TECHNICAL_DOCUMENT,
                    "Solar-related document (specifications/report). Stored as "
                    "reference text unless verified measurements are extracted.")
        return (FileCategory.UNSUPPORTED_OR_UNRELATED,
                "Document with no recognised solar content.")

    return (FileCategory.UNSUPPORTED_OR_UNRELATED,
            f"Format '{detected_format}' is not supported for solar import.")
