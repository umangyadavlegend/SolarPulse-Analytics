"""Panel photo visual analysis (heuristic, Pillow only).

IMPORTANT honesty boundary: a photograph is NOT electrical data.
This module estimates only visible condition signals (dust-like
colour share, dark/shaded regions, brightness, contrast, blur) and
can never confirm generation, cracks, hotspots or electrical faults.
The raw image is analysed in memory and not stored.
"""
from __future__ import annotations

import colorsys
import io
import math
import statistics

MAX_PHOTO_BYTES = 10 * 1024 * 1024
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}


def analyse_photo(data: bytes, plant: str = "") -> dict:
    if not data:
        raise ValueError("Please choose a panel photo to analyse.")
    if len(data) > MAX_PHOTO_BYTES:
        raise ValueError("Photo is too large. Maximum size is 10 MB.")
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a dependency
        raise ValueError("Image analysis is unavailable on this "
                         "server (Pillow missing).")
    try:
        image = Image.open(io.BytesIO(data))
        image.verify()
        image = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:
        raise ValueError("That file could not be read as an image. "
                         "Please upload a JPG, PNG or WEBP photo.")
    if image.format not in ALLOWED_FORMATS and \
            (image.format or "").upper() not in ALLOWED_FORMATS:
        # convert() loses format; re-check from a fresh open.
        probe = Image.open(io.BytesIO(data))
        if (probe.format or "").upper() not in ALLOWED_FORMATS:
            raise ValueError(
                f"Unsupported image type ({probe.format}). "
                "Please upload JPG, PNG or WEBP.")
    width, height = image.size
    if width < 32 or height < 32:
        raise ValueError("Photo is too small to analyse "
                         "(minimum 32×32 pixels).")
    thumb = image.copy()
    thumb.thumbnail((384, 384))
    pixels = list(thumb.getdata())
    total = len(pixels)
    luminance, saturation = [], []
    dark = bright = dust_like = blue_panel = 0
    for r, g, b in pixels:
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        luminance.append(lum)
        hue, sat, _val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        saturation.append(sat)
        if lum < 50:
            dark += 1
        if lum > 220:
            bright += 1
        # Dust/soiling heuristic: brownish, moderately saturated,
        # red-dominant pixels (dry dust on glass tends this way).
        if r > g > b and 0.08 < sat < 0.65 and 60 < lum < 210 \
                and hue < 0.14:
            dust_like += 1
        # Typical blue photovoltaic cells.
        if b > r and b >= g and sat > 0.15 and lum < 200:
            blue_panel += 1
    brightness = statistics.fmean(luminance)
    contrast = statistics.pstdev(luminance)
    dark_pct = 100 * dark / total
    bright_pct = 100 * bright / total
    dust_pct = 100 * dust_like / total
    blue_pct = 100 * blue_panel / total
    # Sharpness: mean absolute horizontal luminance gradient.
    tw, th = thumb.size
    gradients = []
    for y in range(th):
        row_start = y * tw
        for x in range(1, tw):
            gradients.append(abs(luminance[row_start + x]
                                 - luminance[row_start + x - 1]))
    sharpness = statistics.fmean(gradients) if gradients else 0.0
    blurry = sharpness < 2.0

    # Visual condition heuristic score (labelled as such).
    score = 100.0
    score -= min(dust_pct * 1.2, 35)
    score -= min(max(dark_pct - 15, 0) * 0.6, 25)
    score -= 15 if blurry else 0
    if brightness < 60 or brightness > 210:
        score -= 10
    if contrast < 25:
        score -= 10
    score = max(0.0, min(100.0, score))
    verdict = ("Looks clean and clear" if score >= 80 else
               "Some visible soiling/shading" if score >= 60 else
               "Needs attention — visible dust or shading likely"
               if score >= 40 else
               "Poor visual condition or photo quality")
    recommendations = []
    if dust_pct >= 12:
        recommendations.append(
            "Dust-like colour covers a noticeable share of the "
            "photo — schedule panel cleaning, then compare output "
            "before/after in your data.")
    if dark_pct >= 30:
        recommendations.append(
            "Large dark regions suggest shading or underexposure — "
            "check nearby trees/structures and retake in daylight.")
    if blurry:
        recommendations.append(
            "Photo looks blurry; retake closer and in focus for a "
            "more reliable visual check.")
    if blue_pct < 5:
        recommendations.append(
            "Few blue panel-like pixels detected — make sure the "
            "panels fill most of the frame.")
    if not recommendations:
        recommendations.append(
            "No obvious visual issues. Keep monitoring output and "
            "health score in your data.")
    return {
        "ok": True,
        "plant": plant.strip()[:80],
        "width": width, "height": height,
        "visual_score": round(score, 1),
        "verdict": verdict,
        "metrics": {
            "brightness": round(brightness, 1),
            "contrast": round(contrast, 1),
            "avg_saturation_pct": round(
                100 * statistics.fmean(saturation), 1),
            "dark_region_pct": round(dark_pct, 1),
            "bright_region_pct": round(bright_pct, 1),
            "dust_like_pct": round(dust_pct, 1),
            "blue_panel_pct": round(blue_pct, 1),
            "sharpness": round(sharpness, 2),
            "blurry": blurry,
        },
        "recommendations": recommendations,
        "method": "Heuristic pixel analysis (brightness, contrast, "
                  "dust-like brown colour share, dark-region share, "
                  "blue panel share, blur estimate).",
        "disclaimer": "Visual estimate only — a photo is not "
                      "electrical data. This cannot confirm "
                      "generation, cracks, hotspots or electrical "
                      "faults; those need meter readings and a "
                      "physical/electrical inspection. Your photo "
                      "was analysed in memory and not stored.",
    }
