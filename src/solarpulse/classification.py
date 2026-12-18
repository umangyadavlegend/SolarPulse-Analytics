"""Classify an uploaded file into one of five honest categories.

Only ``structured_solar_dataset`` (and user-verified rows extracted from
documents/images) may feed analytics and ML. A photograph of a panel is
*not* a measurement.
"""
from __future__ import annotations

import html
import re
from typing import Any

from .models import FileCategory
from .standardization import clean_header, suggest_mapping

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


# ----------------------------------------------------------------------
# Solar-or-not relevance analysis (runs BEFORE import is allowed)
# ----------------------------------------------------------------------
# Deterministic, explainable scoring. No data is invented: the score
# only reflects signals actually present in the extracted columns,
# values and text. Verdicts:
#   solar           score >= 55  -> may proceed to preview/verify/import
#   possibly_solar  25..54       -> may proceed ONLY if the user
#                                   explicitly acknowledges it is solar
#   not_solar       score < 25   -> blocked from import/analytics

_STRONG_FIELD_POINTS = {
    "irradiance_w_m2": 30,
    "energy_kwh": 25,
    "power_w": 25,
    "panel_efficiency_pct": 20,
    "voltage_v": 15,
    "current_a": 15,
}
_WEATHER_FIELDS = {"temperature_c", "humidity_pct", "wind_speed_ms",
                   "cloud_cover_pct"}
_FIELD_LABELS = {
    "irradiance_w_m2": "solar irradiance (W/m²)",
    "energy_kwh": "energy generated (kWh)",
    "power_w": "power output (W)",
    "panel_efficiency_pct": "panel efficiency (%)",
    "voltage_v": "voltage (V)",
    "current_a": "current (A)",
    "temperature_c": "temperature (°C)",
    "humidity_pct": "humidity (%)",
    "wind_speed_ms": "wind speed",
    "cloud_cover_pct": "cloud cover (%)",
    "timestamp": "timestamp/date",
}
# Unambiguous solar terminology (word-boundary matched on a
# normalised haystack where markup/underscores/camel-case compounds
# like "SolarPlus" or "Solar_Irradiance" have been split apart).
_STRONG_TERMS = ["solar", "photovoltaic", "pv", "panel", "inverter",
                 "irradiance", "kwh", "ghi", "mppt", "monocrystalline",
                 "polycrystalline", "sunlight", "module efficiency",
                 "solar plant", "solar panel", "solar energy",
                 "energy generated", "panel efficiency", "w m2"]
# Column names that, together, describe a solar plant dataset even
# when individual measurement columns use local names.
_CONTEXT_COLUMNS = ["plant", "plant id", "location", "site", "generated",
                    "consumed", "loss", "revenue", "efficiency",
                    "status", "capacity", "inverter", "module"]
# Signals that point at a clearly different domain.
_NON_SOLAR_TERMS = ["recipe", "ingredient", "employee", "salary",
                    "department", "student", "marks", "invoice",
                    "customer", "restaurant", "menu item", "payroll",
                    "attendance", "inventory", "product price"]


def _normalise_text(text: str) -> str:
    """Lowercase, strip HTML/entities, split compounds for term search."""
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)   # SolarPlus -> Solar Plus
    text = text.lower().replace("²", "2")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _term_hits(terms: list[str], haystack: str) -> list[str]:
    padded = f" {_normalise_text(haystack)} "
    return [term for term in terms if f" {term} " in padded]


def solar_relevance(
    detected_format: str,
    rows: list[dict[str, Any]],
    text: str,
    category: FileCategory | None = None,
    mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Analyse whether extracted content is solar data, with reasons.

    Returns a JSON-serialisable dict: verdict, score (0-100), label,
    reasons, missing_signals, matched_columns, matched_terms,
    requires_acknowledgement and import_allowed (the solar gate only;
    category/row checks still apply separately).
    """
    columns: list[str] = []
    for row in rows[:500]:
        for key in row:
            if key not in columns:
                columns.append(key)
    if mapping is None:
        mapping = suggest_mapping(columns)
    mapped_fields = set(mapping.values())
    reasons: list[str] = []
    score = 0

    # 1. Recognised solar measurement columns (strongest signal).
    strong = [f for f in _STRONG_FIELD_POINTS if f in mapped_fields]
    strong_points = min(60, sum(_STRONG_FIELD_POINTS[f] for f in strong))
    if strong:
        score += strong_points
        reasons.append(
            "Recognised solar measurement column(s): "
            + ", ".join(_FIELD_LABELS[f] for f in strong) + ".")
    weather = [f for f in _WEATHER_FIELDS if f in mapped_fields]
    if weather:
        score += min(15, 5 * len(weather))
        reasons.append(
            "Weather column(s) often recorded with solar data: "
            + ", ".join(_FIELD_LABELS[f] for f in weather) + ".")
    if "timestamp" in mapped_fields:
        score += 5
        reasons.append("Has a timestamp/date column for time-series readings.")

    # 2. Solar terminology in ALL extracted columns (headers cleaned
    #    of <br/>/units first) and the full extracted text. Document
    #    tables (PDF/DOCX) often carry their evidence in the title,
    #    column list and units, so all of it counts; only the filename
    #    is ignored, as it is not evidence.
    haystack = (" ".join(clean_header(c) for c in columns)
                + "\n" + (text or "")[:50000])
    term_hits = _term_hits(_STRONG_TERMS, haystack)
    if term_hits:
        # Documents/images may have no mapped columns, so terminology
        # carries more weight there than in a spreadsheet.
        per_term = 8 if rows else 12
        score += min(40 if rows else 60, per_term * len(term_hits))
        reasons.append("Solar terminology found: "
                       + ", ".join(term_hits[:8]) + ".")

    # 2b. Solar-plant context columns together (Plant ID, Location,
    #     Generated, Consumed, Loss, Revenue, Efficiency, Status…).
    column_text = _normalise_text(
        " ".join(clean_header(c) for c in columns))
    context_hits = [c for c in _CONTEXT_COLUMNS
                    if f" {c} " in f" {column_text} "]
    if len(context_hits) >= 3:
        score += min(20, 4 * len(context_hits))
        reasons.append(
            "Solar-plant dataset columns found: "
            + ", ".join(context_hits[:8]) + ".")

    # 3. Actual numeric values: in mapped measurement columns, and
    #    overall numeric density (document tables carry many numeric
    #    cells in unmapped columns like Consumed/Loss/Revenue too).
    #    Density only counts when some solar signal already exists,
    #    so a salary spreadsheet cannot score on numbers alone.
    numeric_cells = 0
    checked_cells = 0
    numeric_cols = [c for c, f in mapping.items() if f != "timestamp"]
    for row in rows[:200]:
        for col in numeric_cols:
            checked_cells += 1
            value = row.get(col)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                numeric_cells += 1
            elif value is not None and re.fullmatch(
                    r"-?[\d,]+(?:\.\d+)?\s*[A-Za-z°/%²]{0,6}",
                    str(value).strip()):
                numeric_cells += 1
    if checked_cells and numeric_cells:
        ratio = numeric_cells / checked_cells
        score += 10 if ratio >= 0.5 else 5
        reasons.append(
            f"{numeric_cells} numeric measurement value(s) present in "
            "the extracted rows.")
    if rows and (strong or term_hits or len(context_hits) >= 3):
        total_cells = numeric_all = 0
        for row in rows[:200]:
            for value in row.values():
                if value in (None, ""):
                    continue
                total_cells += 1
                if isinstance(value, (int, float)) and not isinstance(
                        value, bool):
                    numeric_all += 1
                elif re.fullmatch(r"-?[\d,]+(?:\.\d+)?",
                                  str(value).strip()):
                    numeric_all += 1
        if total_cells and numeric_all / total_cells >= 0.4:
            score += 10
            reasons.append(
                f"{len(rows)} extracted row(s) with dense numeric "
                "readings, as expected for a measurement dataset.")

    # 4. Clearly non-solar domain signals pull the score down.
    non_solar_hits = _term_hits(
        _NON_SOLAR_TERMS,
        " ".join(columns) + "\n" + (text or "")[:5000])
    if non_solar_hits and not strong:
        score -= min(30, 15 * len(non_solar_hits))
        reasons.append("Non-solar terminology found: "
                       + ", ".join(non_solar_hits[:6]) + ".")

    score = max(0, min(100, score))

    missing: list[str] = []
    if not strong:
        missing.append(
            "no recognised solar measurement column (irradiance, power, "
            "energy, panel efficiency, voltage or current)")
    if not term_hits:
        missing.append("no solar terminology (solar, panel, PV, inverter, "
                       "irradiance, kWh…)")
    if not rows:
        missing.append("no extractable data rows")
    if "timestamp" not in mapped_fields and rows:
        missing.append("no timestamp/date column")

    if category is FileCategory.SOLAR_PANEL_PHOTOGRAPH:
        # A photo may well show a panel, but it contains no readable
        # measurements; never pretend otherwise.
        return {
            "verdict": "possibly_solar",
            "score": min(score, 40),
            "label": "⚠️ Possibly solar — photograph only",
            "reasons": ["Classified as a solar panel photograph with no "
                        "readable measurements. A photograph alone is "
                        "not electrical performance data and cannot be "
                        "imported into analytics."] + reasons,
            "missing_signals": missing,
            "matched_columns": {c: mapping[c] for c in mapping},
            "matched_terms": term_hits,
            "requires_acknowledgement": False,
            "import_allowed": False,
        }

    if score >= 55:
        verdict, label = "solar", "☀️ Solar data detected"
    elif score >= 25:
        verdict, label = "possibly_solar", "⚠️ Possibly solar data"
    else:
        verdict, label = "not_solar", "❌ Not solar data"
        if not reasons:
            reasons.append(
                "No solar columns, units or terminology were recognised "
                "in the extracted content.")

    return {
        "verdict": verdict,
        "score": score,
        "label": label,
        "reasons": reasons,
        "missing_signals": missing,
        "matched_columns": {c: mapping[c] for c in mapping},
        "matched_terms": term_hits,
        "requires_acknowledgement": verdict == "possibly_solar",
        "import_allowed": verdict != "not_solar",
    }
