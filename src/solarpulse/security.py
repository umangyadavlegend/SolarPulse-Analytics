"""Upload safety checks.

Rules enforced here:
* extension allow-list AND content sniffing (see detection.py)
* maximum upload size
* uploaded files are only ever *parsed* — never executed or imported
* archive-based formats (XLSX/DOCX) are checked for zip-bomb style abuse
* filenames are sanitised before any use on disk
"""
from __future__ import annotations

import io
import os
import re
import zipfile

SUPPORTED_EXTENSIONS = {
    ".csv", ".tsv", ".xlsx", ".xls", ".json", ".xml", ".parquet",
    ".txt", ".md", ".pdf", ".docx", ".jpg", ".jpeg", ".png", ".webp",
}

# Formats whose real content is a ZIP container.
_ZIP_FORMATS = {"xlsx", "docx"}
_MAX_ZIP_ENTRIES = 2000
_MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024  # 200 MB


class UploadRejected(ValueError):
    """Raised when an upload fails a hard safety check."""


def sanitise_filename(name: str) -> str:
    base = os.path.basename(name or "upload")
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "upload"
    return base[:180]


def check_upload(filename: str, data: bytes, max_bytes: int) -> list[str]:
    """Return warnings; raise UploadRejected for hard failures."""
    warnings: list[str] = []
    if not data:
        raise UploadRejected("The file is empty.")
    if len(data) > max_bytes:
        raise UploadRejected(
            f"File is {len(data) / 1024:.0f} KB, above the "
            f"{max_bytes / 1024 / 1024:g} MB limit "
            "(raise SOLARPULSE_MAX_UPLOAD_MB in .env if this is expected)."
        )
    ext = os.path.splitext(filename.lower())[1]
    if ext not in SUPPORTED_EXTENSIONS:
        raise UploadRejected(
            f"Unsupported file type '{ext or '(none)'}'. Supported: "
            + ", ".join(sorted(SUPPORTED_EXTENSIONS))
        )
    # Executable magic bytes must never slip through with a data extension.
    if data[:2] == b"MZ" or data[:4] == b"\x7fELF":
        raise UploadRejected("File content is an executable, not data. Rejected.")
    return warnings


def check_zip_container(data: bytes, detected_format: str) -> None:
    """Guard XLSX/DOCX containers against corrupt / zip-bomb content."""
    if detected_format not in _ZIP_FORMATS:
        return
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                raise UploadRejected("Archive contains too many entries.")
            total = sum(i.file_size for i in infos)
            if total > _MAX_ZIP_UNCOMPRESSED:
                raise UploadRejected("Archive expands to an unsafe size.")
            for info in infos:
                if info.filename.startswith(("/", "\\")) or ".." in info.filename.split("/"):
                    raise UploadRejected("Archive contains an unsafe path.")
    except zipfile.BadZipFile as exc:
        raise UploadRejected("File is corrupted (not a valid XLSX/DOCX container).") from exc
