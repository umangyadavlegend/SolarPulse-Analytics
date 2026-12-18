"""Shared data models for the Universal Multimodal Data Import System.

The core pipeline intentionally uses only the Python standard library.
Rows are represented as ``list[dict]`` so extraction and validation stay
testable even when pandas / Streamlit / OCR libraries are not installed.
A pandas DataFrame is produced on demand (see ``standardization``).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class FileCategory(str, Enum):
    STRUCTURED_SOLAR_DATASET = "structured_solar_dataset"
    TECHNICAL_DOCUMENT = "technical_document"
    IMAGE_BASED_DOCUMENT = "image_based_document"
    SOLAR_PANEL_PHOTOGRAPH = "solar_panel_photograph"
    UNSUPPORTED_OR_UNRELATED = "unsupported_or_unrelated"


@dataclass
class DetectionResult:
    filename: str
    extension: str
    detected_format: str          # e.g. "csv", "pdf", "png", "unknown"
    mime_guess: str
    size_bytes: int
    content_matches_extension: bool
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationIssue:
    severity: str                 # "error" | "warning" | "info"
    field: str
    message: str
    row: int | None = None        # 1-based data row, when applicable

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationReport:
    row_count: int = 0
    column_count: int = 0
    numeric_measurement_rows: int = 0
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def is_importable(self) -> bool:
        """Importable means: at least one numeric measurement row, no errors."""
        return self.numeric_measurement_rows > 0 and not self.errors

    def summary(self) -> str:
        return (
            f"{self.row_count} row(s), {self.column_count} column(s), "
            f"{self.numeric_measurement_rows} numeric measurement row(s), "
            f"{len(self.errors)} error(s), {len(self.warnings)} warning(s)"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_count": self.row_count,
            "column_count": self.column_count,
            "numeric_measurement_rows": self.numeric_measurement_rows,
            "is_importable": self.is_importable,
            "issues": [i.to_dict() for i in self.issues],
        }


@dataclass
class ImportResult:
    """Everything one uploaded file produced, before user verification."""

    filename: str
    detection: DetectionResult
    category: FileCategory
    classification_reason: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    text: str = ""
    tables: list[list[list[str]]] = field(default_factory=list)
    detected_parameters: dict[str, Any] = field(default_factory=dict)
    suggested_mapping: dict[str, str] = field(default_factory=dict)
    validation: ValidationReport = field(default_factory=ValidationReport)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    # Verification is an explicit human act. Nothing enters analytics/ML
    # until a user reviews the extracted rows and confirms them.
    user_verified: bool = False

    @property
    def columns(self) -> list[str]:
        cols: list[str] = []
        for row in self.rows:
            for key in row:
                if key not in cols:
                    cols.append(key)
        return cols

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "detected_format": self.detection.detected_format,
            "category": self.category.value,
            "classification_reason": self.classification_reason,
            "rows": len(self.rows),
            "columns": self.columns,
            "suggested_mapping": self.suggested_mapping,
            "detected_parameters": self.detected_parameters,
            "validation": self.validation.to_dict(),
            "warnings": self.warnings,
            "errors": self.errors,
            "user_verified": self.user_verified,
            "text_preview": self.text[:1000],
        }
