"""Validation of extracted rows against the canonical solar schema."""
from __future__ import annotations

from typing import Any

from .models import ValidationIssue, ValidationReport
from .standardization import CANONICAL_SCHEMA, NUMERIC_FIELDS, parse_number, parse_timestamp


def validate_rows(
    standardised_rows: list[dict[str, Any]],
    *,
    require_timestamp: bool = False,
) -> ValidationReport:
    """Validate standardised rows. Reports problems; never fixes by inventing."""
    report = ValidationReport(row_count=len(standardised_rows))
    if not standardised_rows:
        report.issues.append(ValidationIssue("warning", "-", "No data rows were extracted."))
        return report

    columns: list[str] = []
    for row in standardised_rows:
        for k in row:
            if k not in columns:
                columns.append(k)
    report.column_count = len(columns)

    recognised = [c for c in columns if c in CANONICAL_SCHEMA]
    if not recognised:
        report.issues.append(ValidationIssue(
            "warning", "-",
            "No columns matched the solar schema. Map columns manually "
            "or treat this file as a document, not a dataset."))
    if "timestamp" not in columns:
        sev = "error" if require_timestamp else "warning"
        report.issues.append(ValidationIssue(
            sev, "timestamp", "No timestamp column mapped; time-series analytics will be limited."))

    seen_timestamps: dict[str, int] = {}
    for idx, row in enumerate(standardised_rows, start=1):
        numeric_here = 0
        for field in NUMERIC_FIELDS:
            if field not in row:
                continue
            value = row[field]
            if value is None:
                report.issues.append(ValidationIssue(
                    "warning", field, "Missing or unparseable value (left blank, not invented).", idx))
                continue
            numeric_here += 1
            _unit, plausible, _desc = CANONICAL_SCHEMA[field]
            if plausible and not (plausible[0] <= float(value) <= plausible[1]):
                report.issues.append(ValidationIssue(
                    "warning", field,
                    f"Value {value} is outside the plausible range "
                    f"{plausible[0]}–{plausible[1]} {_unit}. Check units before verifying.", idx))
        if numeric_here:
            report.numeric_measurement_rows += 1
        ts = row.get("timestamp")
        if ts:
            if ts in seen_timestamps:
                report.issues.append(ValidationIssue(
                    "warning", "timestamp",
                    f"Duplicate timestamp (also row {seen_timestamps[ts]}).", idx))
            seen_timestamps[ts] = idx

    if report.numeric_measurement_rows == 0 and recognised:
        report.issues.append(ValidationIssue(
            "error", "-",
            "No row contains a numeric solar measurement, so nothing can "
            "enter analytics or machine learning from this file."))
    return report


def validate_raw(rows: list[dict[str, Any]], mapping: dict[str, str]) -> ValidationReport:
    """Convenience: standardise with ``mapping`` then validate."""
    from .standardization import standardise_rows
    return validate_rows(standardise_rows(rows, mapping))


__all__ = ["validate_rows", "validate_raw", "parse_number", "parse_timestamp"]
