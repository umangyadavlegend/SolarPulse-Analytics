"""File-type detection: extension + content (magic-byte) sniffing."""
from __future__ import annotations

import io
import os
import zipfile

from .models import DetectionResult

EXTENSION_FORMAT = {
    ".csv": "csv", ".tsv": "tsv", ".xlsx": "xlsx", ".xls": "xls",
    ".json": "json", ".xml": "xml", ".parquet": "parquet",
    ".txt": "txt", ".md": "markdown", ".pdf": "pdf", ".docx": "docx",
    ".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp",
}

MIME = {
    "csv": "text/csv", "tsv": "text/tab-separated-values",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel", "json": "application/json",
    "xml": "application/xml", "parquet": "application/vnd.apache.parquet",
    "txt": "text/plain", "markdown": "text/markdown", "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
    "unknown": "application/octet-stream",
}

_TEXT_FORMATS = {"csv", "tsv", "json", "xml", "txt", "markdown"}


def _sniff(data: bytes) -> str | None:
    """Identify a format from its leading bytes, or return None."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"PAR1") and data.rstrip().endswith(b"PAR1"):
        return "parquet"
    if data.startswith(b"\xd0\xcf\x11\xe0"):          # OLE2 compound file
        return "xls"
    if data.startswith(b"PK\x03\x04"):                # ZIP container
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
            if any(n.startswith("word/") for n in names):
                return "docx"
            if any(n.startswith("xl/") for n in names):
                return "xlsx"
            return "zip"
        except zipfile.BadZipFile:
            return "corrupt-zip"
    # Text-like content?
    sample = data[:8192]
    try:
        text = sample.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        return "json"
    if stripped.startswith("<") and ("<?xml" in stripped[:100] or "<" in stripped):
        return "xml"
    if "\x00" in text:
        return None
    return "text"


def detect(filename: str, data: bytes) -> DetectionResult:
    ext = os.path.splitext(filename.lower())[1]
    by_ext = EXTENSION_FORMAT.get(ext, "unknown")
    sniffed = _sniff(data)
    notes: list[str] = []

    if sniffed is None:
        detected, matches = by_ext, by_ext == "unknown"
        notes.append("Content type could not be confirmed from file bytes.")
    elif sniffed == "text":
        # Plain text is consistent with any text-family extension.
        detected = by_ext if by_ext in _TEXT_FORMATS else "txt"
        matches = by_ext in _TEXT_FORMATS
        if not matches:
            notes.append(f"Extension suggests '{by_ext}' but content is plain text.")
    elif sniffed in ("json", "xml") and by_ext in _TEXT_FORMATS:
        detected, matches = sniffed, sniffed == by_ext
        if not matches:
            notes.append(f"Extension suggests '{by_ext}' but content looks like {sniffed.upper()}.")
    else:
        detected, matches = sniffed, sniffed == by_ext
        if not matches:
            notes.append(
                f"Extension suggests '{by_ext}' but content is '{sniffed}'. "
                "The content type is trusted over the extension."
            )

    return DetectionResult(
        filename=filename,
        extension=ext,
        detected_format=detected,
        mime_guess=MIME.get(detected, MIME["unknown"]),
        size_bytes=len(data),
        content_matches_extension=matches,
        notes=notes,
    )
