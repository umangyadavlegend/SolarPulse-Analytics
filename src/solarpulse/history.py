"""Processing history: an append-only JSONL log of every import attempt."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from .models import ImportResult

DEFAULT_PATH = os.path.join("data", "processing_history.jsonl")


def record(result: ImportResult, *, action: str = "processed",
           rows_imported: int = 0, path: str = DEFAULT_PATH) -> dict[str, Any]:
    entry = {
        "at": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "filename": result.filename,
        "detected_format": result.detection.detected_format,
        "category": result.category.value,
        "rows_extracted": len(result.rows),
        "rows_imported": rows_imported,
        "user_verified": result.user_verified,
        "errors": result.errors,
        "warnings_count": len(result.warnings),
    }
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return entry


def read_history(path: str = DEFAULT_PATH, limit: int = 100) -> list[dict[str, Any]]:
    if not os.path.isfile(path):
        return []
    entries: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return entries[-limit:][::-1]  # newest first
