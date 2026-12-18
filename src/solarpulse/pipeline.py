"""Universal extraction pipeline.

    Upload → Security checks → File-type detection → Extraction
           → Classification → Column mapping → Validation
           → [USER VERIFICATION] → Standardised rows
           → Storage (MySQL / SQLite / CSV) → Analytics → ML

The verification gate is deliberate: ``verify_and_standardise`` refuses
to run unless the caller explicitly confirms a human reviewed the data.
"""
from __future__ import annotations

import os
import urllib.request
from typing import Any

from .classification import classify
from .config import Settings, load_settings
from .detection import detect
from .extractors import documents, images, tabular
from .extractors.text import extract_text_document
from .models import FileCategory, ImportResult
from .security import UploadRejected, check_upload, check_zip_container, sanitise_filename
from .standardization import standardise_rows, suggest_mapping
from .validation import validate_rows


def _extract(detected_format: str, data: bytes, settings: Settings) -> dict[str, Any]:
    if detected_format == "csv":
        return tabular.extract_delimited(data)
    if detected_format == "tsv":
        return tabular.extract_delimited(data, delimiter="\t")
    if detected_format == "json":
        return tabular.extract_json(data)
    if detected_format == "xml":
        return tabular.extract_xml(data)
    if detected_format == "xlsx":
        return tabular.extract_xlsx(data)
    if detected_format == "xls":
        return tabular.extract_xls(data)
    if detected_format == "parquet":
        return tabular.extract_parquet(data)
    if detected_format in ("txt", "markdown"):
        return extract_text_document(data)
    if detected_format == "pdf":
        return documents.extract_pdf(data)
    if detected_format == "docx":
        return documents.extract_docx(data)
    if detected_format in ("jpeg", "png", "webp"):
        return images.extract_image(data, settings.tesseract_cmd)
    return {"rows": [], "text": "", "tables": [], "detected_parameters": {},
            "warnings": [], "metadata": {},
            "errors": [f"Format '{detected_format}' is unsupported or the "
                       "file is corrupted/unrelated."]}


def process_bytes(filename: str, data: bytes,
                  settings: Settings | None = None) -> ImportResult:
    """Run one uploaded file through detection → extraction → validation."""
    settings = settings or load_settings()
    safe_name = sanitise_filename(filename)
    detection = detect(safe_name, data)

    try:
        warnings = check_upload(safe_name, data, settings.max_upload_bytes)
        check_zip_container(data, detection.detected_format)
    except UploadRejected as exc:
        return ImportResult(
            filename=safe_name, detection=detection,
            category=FileCategory.UNSUPPORTED_OR_UNRELATED,
            classification_reason="Rejected by upload security checks.",
            errors=[str(exc)], warnings=list(detection.notes))

    try:
        extracted = _extract(detection.detected_format, data, settings)
    except Exception as exc:  # extractors should not raise, but never crash the UI
        extracted = {"rows": [], "text": "", "tables": [], "detected_parameters": {},
                     "warnings": [], "metadata": {},
                     "errors": [f"Extraction failed safely: {exc}"]}

    rows: list[dict[str, Any]] = extracted.get("rows", [])
    text: str = extracted.get("text", "")
    is_image = detection.detected_format in ("jpeg", "png", "webp")
    category, reason = classify(
        detection.detected_format, rows, text,
        ocr_text=text if is_image else "",
        image_metadata=extracted.get("metadata"))
    if is_image and extracted.get("errors"):
        category = FileCategory.UNSUPPORTED_OR_UNRELATED
        reason = "Image could not be opened (corrupted or unreadable)."

    columns: list[str] = []
    for row in rows:
        for k in row:
            if k not in columns:
                columns.append(k)
    mapping = suggest_mapping(columns)
    validation = validate_rows(standardise_rows(rows, mapping)) if rows else validate_rows([])

    all_warnings = list(detection.notes) + warnings + list(extracted.get("warnings", []))
    if category is FileCategory.SOLAR_PANEL_PHOTOGRAPH:
        all_warnings.append(
            "Photograph only: no electrical measurements can be derived. "
            "It is kept for reference and excluded from analytics/ML.")
    if rows and category is not FileCategory.UNSUPPORTED_OR_UNRELATED:
        all_warnings.append(
            "Extracted rows are UNVERIFIED. Review/edit them and confirm "
            "import before they enter storage, analytics or ML.")

    return ImportResult(
        filename=safe_name, detection=detection, category=category,
        classification_reason=reason, rows=rows, text=text,
        tables=extracted.get("tables", []),
        detected_parameters=extracted.get("detected_parameters", {}),
        suggested_mapping=mapping, validation=validation,
        warnings=all_warnings, errors=list(extracted.get("errors", [])),
        metadata=dict(extracted.get("metadata", {})))


def process_file(path: str, settings: Settings | None = None) -> ImportResult:
    with open(path, "rb") as fh:
        return process_bytes(os.path.basename(path), fh.read(), settings)


def process_api_response(data: bytes, content_type: str = "",
                         source_name: str = "api_response",
                         settings: Settings | None = None) -> ImportResult:
    """Treat an API JSON/CSV response exactly like an uploaded file."""
    settings = settings or load_settings()
    if len(data) > settings.max_upload_bytes:
        raise UploadRejected("API response exceeds the maximum import size.")
    extracted = tabular.parse_api_response(data, content_type)
    rows = extracted["rows"]
    columns: list[str] = []
    for row in rows:
        for k in row:
            if k not in columns:
                columns.append(k)
    mapping = suggest_mapping(columns)
    category, reason = classify("json" if "json" in content_type else "csv",
                                rows, extracted.get("text", ""))
    from .models import DetectionResult
    detection = DetectionResult(
        filename=source_name, extension="",
        detected_format="api-json" if "json" in content_type else "api-csv",
        mime_guess=content_type or "application/octet-stream",
        size_bytes=len(data), content_matches_extension=True,
        notes=["Imported from an API response."])
    return ImportResult(
        filename=source_name, detection=detection, category=category,
        classification_reason=reason, rows=rows, text=extracted.get("text", ""),
        suggested_mapping=mapping,
        validation=validate_rows(standardise_rows(rows, mapping)) if rows else validate_rows([]),
        warnings=list(extracted.get("warnings", [])) +
                 ["API rows are UNVERIFIED until you confirm the import."],
        errors=list(extracted.get("errors", [])),
        metadata=dict(extracted.get("metadata", {})))


def fetch_api(url: str, settings: Settings | None = None,
              timeout: float = 15.0) -> ImportResult:
    """Fetch an http(s) API endpoint and run it through the pipeline.

    Only http/https, response size capped, short timeout. The caller is
    responsible for only fetching APIs they trust.
    """
    settings = settings or load_settings()
    if not url.lower().startswith(("http://", "https://")):
        raise UploadRejected("Only http:// and https:// API URLs are allowed.")
    request = urllib.request.Request(url, headers={"Accept": "application/json, text/csv"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (scheme checked)
        data = response.read(settings.max_upload_bytes + 1)
        content_type = response.headers.get_content_type()
    return process_api_response(data, content_type, source_name=url, settings=settings)


def verify_and_standardise(
    result: ImportResult,
    edited_rows: list[dict[str, Any]] | None = None,
    mapping: dict[str, str] | None = None,
    *,
    user_confirmed: bool = False,
) -> tuple[list[dict[str, Any]], Any]:
    """The verification gate.

    Returns (standardised_rows, validation_report). Raises ValueError if
    the user has not explicitly confirmed, or the file category can
    never contain measurements (photograph / unsupported).
    """
    if not user_confirmed:
        raise ValueError(
            "User verification required: review the extracted data and "
            "explicitly confirm before importing.")
    if result.category in (FileCategory.SOLAR_PANEL_PHOTOGRAPH,
                           FileCategory.UNSUPPORTED_OR_UNRELATED):
        raise ValueError(
            f"Category '{result.category.value}' cannot enter analytics/ML. "
            + result.classification_reason)
    rows = edited_rows if edited_rows is not None else result.rows
    use_mapping = mapping if mapping is not None else result.suggested_mapping
    standardised = standardise_rows(rows, use_mapping)
    report = validate_rows(standardised)
    result.user_verified = True
    return standardised, report
