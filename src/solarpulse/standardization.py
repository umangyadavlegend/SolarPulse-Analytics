"""Canonical solar schema, column mapping and standardisation.

Only *verified* rows should be standardised into analytics/ML. This module
never invents values: blanks stay ``None`` and unparseable numbers stay
``None`` with the original preserved in the pre-verification rows.
"""
from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any

# Canonical field -> (unit, plausible range or None, description)
CANONICAL_SCHEMA: dict[str, tuple[str, tuple[float, float] | None, str]] = {
    "timestamp":            ("ISO-8601", None, "Date/time of the reading"),
    "irradiance_w_m2":      ("W/m²", (0, 1600), "Solar irradiance"),
    "temperature_c":        ("°C", (-40, 90), "Ambient / module temperature"),
    "humidity_pct":         ("%", (0, 100), "Relative humidity"),
    "wind_speed_ms":        ("m/s", (0, 60), "Wind speed"),
    "voltage_v":            ("V", (0, 1500), "DC voltage"),
    "current_a":            ("A", (0, 100), "DC current"),
    "power_w":              ("W", (0, 1_000_000), "Power output"),
    "energy_kwh":           ("kWh", (0, 1_000_000), "Energy generated"),
    "panel_efficiency_pct": ("%", (0, 60), "Panel efficiency"),
    "cloud_cover_pct":      ("%", (0, 100), "Cloud cover"),
}

NUMERIC_FIELDS = [f for f in CANONICAL_SCHEMA if f != "timestamp"]

# Source-column aliases -> canonical field. Matching is case/space/punct-insensitive.
_ALIASES: dict[str, list[str]] = {
    "timestamp": ["timestamp", "datetime", "date time", "date", "time", "reading time", "recorded at"],
    "irradiance_w_m2": ["irradiance", "solar irradiance", "ghi", "solar radiation", "radiation",
                        "irradiance w m2", "irradiance wm2", "sunlight"],
    "temperature_c": ["temperature", "temp", "ambient temperature", "module temperature",
                      "temperature c", "temp c", "air temperature"],
    "humidity_pct": ["humidity", "relative humidity", "humidity pct", "rh"],
    "wind_speed_ms": ["wind speed", "wind", "wind speed ms", "windspeed",
                      "wind km h", "wind speed km h"],
    "voltage_v": ["voltage", "volt", "volts", "dc voltage", "vmp", "voc"],
    "current_a": ["current", "amps", "ampere", "dc current", "imp", "isc"],
    "power_w": ["power", "power output", "output power", "watts", "power w",
                "generated power", "pv power", "power kw", "output kw",
                "ac power", "dc power", "generation power"],
    "energy_kwh": ["energy", "energy kwh", "generated energy", "yield", "kwh",
                   "energy generated", "generated", "generation",
                   "energy output", "output kwh", "generated kwh",
                   "total generated", "solar generated", "energy generation",
                   "generation kwh", "produced", "energy produced"],
    "panel_efficiency_pct": ["efficiency", "panel efficiency",
                             "module efficiency", "plant efficiency",
                             "system efficiency", "efficiency pct"],
    "cloud_cover_pct": ["cloud cover", "cloudiness", "cloud"],
}


def clean_header(name: Any) -> str:
    """Human-readable header: strip HTML (<br/> etc.), entities, excess space.

    PDF/DOCX tables exported from HTML often carry literal markup in
    header cells, e.g. ``Irradiance<br/>(W/m²)``. That markup must not
    defeat column mapping or leak into the preview.
    """
    text = html.unescape(str(name if name is not None else ""))
    text = re.sub(r"<\s*br\s*/?\s*>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _normalise(name: str) -> str:
    name = clean_header(name).lower()
    name = name.replace("²", "2").replace("°", " ")
    name = re.sub(r"\(.*?\)|\[.*?\]", " ", name)          # drop "(W/m2)" style units
    name = re.sub(r"[^a-z0-9]+", " ", name)
    return re.sub(r"\s+", " ", name).strip()


_ALIAS_LOOKUP: dict[str, str] = {}
for _field, _names in _ALIASES.items():
    _ALIAS_LOOKUP[_normalise(_field)] = _field
    for _n in _names:
        _ALIAS_LOOKUP[_normalise(_n)] = _field


def suggest_mapping(columns: list[str]) -> dict[str, str]:
    """Suggest {source_column: canonical_field} for recognised columns.

    Exact alias match first; then a whole-phrase containment match so
    document headers like ``Solar Irradiance (W/m²)``, ``Generated
    (kWh)`` or ``Panel Efficiency %`` still map. Longest alias wins,
    and each canonical field is claimed at most once (so a later
    ``Consumed (kWh)`` never steals energy from ``Generated (kWh)``).
    """
    mapping: dict[str, str] = {}
    used: set[str] = set()
    normalised = {col: _normalise(col) for col in columns}
    for col in columns:
        field = _ALIAS_LOOKUP.get(normalised[col])
        if field and field not in used:
            mapping[col] = field
            used.add(field)
    for col in columns:
        if col in mapping:
            continue
        norm = f" {normalised[col]} "
        best: tuple[int, str] | None = None
        for alias, field in _ALIAS_LOOKUP.items():
            if field in used or len(alias) < 3:
                continue
            if f" {alias} " in norm and (best is None
                                         or len(alias) > best[0]):
                best = (len(alias), field)
        if best is not None:
            mapping[col] = best[1]
            used.add(best[1])
    return mapping


def _unit_factor(column: str, field: str) -> float:
    """Conversion into the canonical unit, from the header's own unit.

    Only unambiguous header units convert (km/h -> m/s, kW -> W,
    MWh -> kWh, Wh -> kWh); anything else is taken as already
    canonical. Values themselves are never invented or rescaled
    without the header saying so.
    """
    header = clean_header(column).lower().replace(" ", "")
    if field == "wind_speed_ms" and ("km/h" in header or "kmh" in header):
        return 1.0 / 3.6
    if field == "power_w" and "kw" in header:
        return 1000.0
    if field == "energy_kwh" and "mwh" in header:
        return 1000.0
    if field == "energy_kwh" and re.search(r"(?<![km])wh(?![a-z])", header):
        return 0.001
    return 1.0


def parse_number(value: Any) -> float | None:
    """Parse a number, tolerating units/commas. Returns None, never a guess."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text or text.lower() in {"nan", "null", "none", "-", "n/a"}:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", text)
    if not match:
        return None
    # Only accept if the rest is a plausible unit, not another number/word soup.
    remainder = (text[: match.start()] + text[match.end():]).strip()
    if remainder and not re.fullmatch(r"[A-Za-z°/%²2.\s-]{0,12}", remainder):
        return None
    try:
        return float(match.group())
    except ValueError:
        return None


def parse_timestamp(value: Any) -> str | None:
    """Normalise a timestamp to ISO-8601, or return None if unparseable."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M",
                "%m/%d/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).isoformat(sep=" ")
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat(sep=" ")
    except ValueError:
        return None


def standardise_rows(
    rows: list[dict[str, Any]],
    mapping: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Apply a column mapping and coerce types into the canonical schema.

    Unmapped source columns are kept under their original names so no
    information is silently lost. Missing values remain ``None``.
    """
    if mapping is None:
        cols: list[str] = []
        for row in rows:
            for k in row:
                if k not in cols:
                    cols.append(k)
        mapping = suggest_mapping(cols)

    out: list[dict[str, Any]] = []
    for row in rows:
        new: dict[str, Any] = {}
        for key, value in row.items():
            field = mapping.get(key)
            if field == "timestamp":
                new[field] = parse_timestamp(value)
            elif field in NUMERIC_FIELDS:
                number = parse_number(value)
                if number is not None:
                    number = number * _unit_factor(key, field)
                new[field] = number
            elif field:
                new[field] = value
            else:
                new[key] = value
        out.append(new)
    return out


def to_dataframe(rows: list[dict[str, Any]]):
    """Return a pandas DataFrame if pandas is installed, else the rows.

    Callers that need a DataFrame should check for pandas themselves;
    the core pipeline never hard-depends on it.
    """
    try:
        import pandas as pd  # optional dependency
    except ImportError:
        return rows
    return pd.DataFrame(rows)
