"""Chart series aggregation from a user's VERIFIED readings only.

Pure aggregation: missing values are skipped, never invented. Series
are capped/aggregated so 20k+ rows stay fast to render.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict

from .insights import _group_key

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
MAX_TIME_POINTS = 180
MAX_GROUPS = 15
MAX_SCATTER_POINTS = 300


def _num(row, field):
    value = row.get(field)
    if isinstance(value, (int, float)) and not isinstance(value, bool) \
            and math.isfinite(value):
        return float(value)
    return None


def _date(row):
    ts = row.get("timestamp")
    if ts and _DATE_RE.match(str(ts)):
        return str(ts)[:10]
    return None


def _metric(rows):
    """Prefer energy; fall back to power. Returns (field, unit, label)."""
    if any(_num(r, "energy_kwh") is not None for r in rows):
        return "energy_kwh", "kWh", "Energy generated"
    if any(_num(r, "power_w") is not None for r in rows):
        return "power_w", "W", "Power output"
    return None, "", ""


def _time_series(rows, field, unit, label, aggregate):
    """aggregate: 'sum' (energy) or 'mean' (power/efficiency)."""
    buckets: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        date, value = _date(row), _num(row, field)
        if date and value is not None:
            buckets[date].append(value)
    if not buckets:
        return {"available": False,
                "message": f"No dated {label.lower()} readings yet — "
                           "import data with timestamps and "
                           f"{label.lower()} values to see this chart.",
                "unit": unit, "label": label, "points": []}
    granularity = "day"
    items = sorted(buckets.items())
    if len(items) > MAX_TIME_POINTS:
        # Roll up to calendar months so the chart stays readable/fast.
        monthly: dict[str, list[float]] = defaultdict(list)
        for date, values in items:
            monthly[date[:7]].extend(values)
        items = sorted(monthly.items())
        granularity = "month"
    points = []
    for date, values in items:
        value = sum(values) if aggregate == "sum" \
            else statistics.fmean(values)
        points.append({"date": date, "value": round(value, 4),
                       "readings": len(values)})
    return {"available": True, "unit": unit, "label": label,
            "aggregate": aggregate, "granularity": granularity,
            "points": points,
            "total": round(sum(p["value"] for p in points), 4)}


def _group_comparison(rows, field, unit, label):
    for kind in ("plant", "location"):
        groups: dict[str, list[float]] = defaultdict(list)
        for row in rows:
            key, value = _group_key(row, kind), _num(row, field)
            if key and value is not None:
                groups[key].append(value)
        if len(groups) >= 2:
            bars = sorted(
                ({"label": key, "total": round(sum(values), 4),
                  "average": round(statistics.fmean(values), 4),
                  "readings": len(values)}
                 for key, values in groups.items()),
                key=lambda b: b["total"], reverse=True)
            return {"available": True, "kind": kind, "unit": unit,
                    "label": label, "bars": bars[:MAX_GROUPS],
                    "groups_total": len(bars),
                    "truncated": len(bars) > MAX_GROUPS}
    return {"available": False, "kind": None, "unit": unit,
            "label": label, "bars": [],
            "message": "Need at least two plants or locations with "
                       f"{label.lower()} values to compare. Columns "
                       "like Plant ID or Location enable this chart."}


def _scatter(rows):
    y_field, unit, label = _metric(rows)
    pairs = []
    if y_field:
        for row in rows:
            x, y = _num(row, "irradiance_w_m2"), _num(row, y_field)
            if x is not None and y is not None:
                pairs.append((x, y))
    if len(pairs) < 3:
        return {"available": False, "points": [], "trend": None,
                "x_label": "Irradiance (W/m²)",
                "y_label": f"{label} ({unit})" if label else "",
                "message": "Need at least 3 readings with both "
                           "irradiance and energy/power values for "
                           "this chart."}
    pairs.sort()
    # Trend from ALL pairs; render at most MAX_SCATTER_POINTS of them.
    mx = statistics.fmean(p[0] for p in pairs)
    my = statistics.fmean(p[1] for p in pairs)
    den = sum((x - mx) ** 2 for x, _ in pairs)
    slope = (sum((x - mx) * (y - my) for x, y in pairs) / den
             if den else 0.0)
    intercept = my - slope * mx
    y_den = math.sqrt(den * sum((y - my) ** 2 for _, y in pairs))
    corr = (sum((x - mx) * (y - my) for x, y in pairs) / y_den
            if y_den else 0.0)
    x_min, x_max = pairs[0][0], pairs[-1][0]
    step = max(1, math.ceil(len(pairs) / MAX_SCATTER_POINTS))
    shown = pairs[::step][:MAX_SCATTER_POINTS]
    return {
        "available": True,
        "x_label": "Irradiance (W/m²)", "y_label": f"{label} ({unit})",
        "unit": unit,
        "points": [{"x": round(x, 3), "y": round(y, 4)} for x, y in shown],
        "points_total": len(pairs), "points_shown": len(shown),
        "trend": {"slope": round(slope, 6),
                  "intercept": round(intercept, 4),
                  "correlation": round(corr, 4),
                  "x_min": round(x_min, 3), "x_max": round(x_max, 3),
                  "y_at_min": round(slope * x_min + intercept, 4),
                  "y_at_max": round(slope * x_max + intercept, 4)},
    }


def _efficiency(rows):
    series = _time_series(rows, "panel_efficiency_pct", "%",
                          "Panel efficiency", "mean")
    if series["available"]:
        series["mode"] = "time"
        return series
    groups = _group_comparison(rows, "panel_efficiency_pct", "%",
                               "Panel efficiency")
    if groups["available"]:
        groups["mode"] = "group"
        # Efficiency comparison is by average, not total.
        groups["bars"].sort(key=lambda b: b["average"], reverse=True)
        return groups
    return {"available": False, "mode": None, "unit": "%",
            "label": "Panel efficiency", "points": [], "bars": [],
            "message": "No panel efficiency (%) values in your "
                       "verified data yet."}


def build_charts(rows: list[dict]) -> dict:
    field, unit, label = _metric(rows)
    if field is None:
        empty = {"available": False, "points": [], "bars": [],
                 "unit": "", "label": "",
                 "message": "Import verified data with energy (kWh) "
                            "or power (W) values to see charts."}
        return {"row_count": len(rows), "energy_over_time": empty,
                "group_comparison": dict(empty),
                "scatter": dict(empty), "efficiency": _efficiency(rows)}
    aggregate = "sum" if field == "energy_kwh" else "mean"
    return {
        "row_count": len(rows),
        "metric": field, "unit": unit,
        "energy_over_time": _time_series(rows, field, unit, label,
                                         aggregate),
        "group_comparison": _group_comparison(rows, field, unit, label),
        "scatter": _scatter(rows),
        "efficiency": _efficiency(rows),
        "note": "Charts use only your verified imported readings; "
                "missing values are skipped, never invented.",
    }
