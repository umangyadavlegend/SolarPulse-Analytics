"""Image handling: preview metadata + optional OCR.

Honesty rule: OCR output is a *draft for user correction*, and a plain
photograph of a solar panel yields no electrical measurements at all.
If Tesseract / pytesseract / Pillow are unavailable, this module says so
plainly instead of pretending to read the image.
"""
from __future__ import annotations

import io
import os
import shutil
from typing import Any

from .text import detect_parameters


def _base(text="", warnings=None, errors=None, metadata=None):
    return {"text": text, "rows": [], "tables": [],
            "detected_parameters": detect_parameters(text) if text else {},
            "warnings": warnings or [], "errors": errors or [],
            "metadata": metadata or {}}


def extract_image(data: bytes, tesseract_cmd: str = "") -> dict[str, Any]:
    warnings: list[str] = []
    metadata: dict[str, Any] = {}

    # --- image metadata via Pillow (optional) ---------------------------
    image = None
    try:
        from PIL import Image  # Pillow, optional
        image = Image.open(io.BytesIO(data))
        image.load()
        metadata.update({"format": image.format, "width": image.width,
                         "height": image.height, "mode": image.mode})
    except ImportError:
        warnings.append("Pillow is not installed, so image size/preview "
                        "metadata is unavailable. Install with: "
                        ".\\.venv\\Scripts\\python.exe -m pip install Pillow")
    except Exception as exc:
        return _base(errors=[f"Could not open image (corrupted?): {exc}"],
                     metadata=metadata)

    # --- OCR via pytesseract + Tesseract binary (both optional) ---------
    try:
        import pytesseract  # optional
    except ImportError:
        warnings.append(
            "OCR unavailable: pytesseract is not installed. Install it and "
            "the Tesseract OCR program (see README → OCR on Windows), or "
            "type the readings in manually during verification.")
        return _base(warnings=warnings, metadata=metadata)

    cmd = tesseract_cmd or os.environ.get("TESSERACT_CMD", "")
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    elif shutil.which("tesseract") is None:
        # Common Windows install location.
        default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        if os.path.isfile(default):
            pytesseract.pytesseract.tesseract_cmd = default
        else:
            warnings.append(
                "OCR unavailable: the Tesseract program was not found. "
                "Install Tesseract OCR for Windows and set TESSERACT_CMD "
                "in .env (see README → OCR on Windows).")
            return _base(warnings=warnings, metadata=metadata)

    if image is None:
        warnings.append("OCR needs Pillow to open the image.")
        return _base(warnings=warnings, metadata=metadata)

    try:
        # Optional OpenCV preprocessing (grayscale + threshold) if present.
        ocr_image = image
        try:
            import cv2  # optional
            import numpy as np
            array = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
            array = cv2.threshold(array, 0, 255,
                                  cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            from PIL import Image as PILImage
            ocr_image = PILImage.fromarray(array)
            metadata["preprocessing"] = "opencv-grayscale-otsu"
        except ImportError:
            metadata["preprocessing"] = "none (OpenCV not installed)"
        text = pytesseract.image_to_string(ocr_image)
    except Exception as exc:
        warnings.append(f"OCR failed safely: {exc}")
        return _base(warnings=warnings, metadata=metadata)

    if text.strip():
        warnings.append("OCR text is unverified. Correct every value in the "
                        "verification step before importing — OCR errors "
                        "must never become measurements automatically.")
    else:
        warnings.append("OCR found no readable text. If this is a panel "
                        "photograph, it contains no importable measurements.")
    metadata["ocr_engine"] = "tesseract"
    return _base(text=text, warnings=warnings, metadata=metadata)
