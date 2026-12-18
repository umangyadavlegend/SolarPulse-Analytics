"""Solar analytics + a small, honest ML model on VERIFIED rows only.

The regression is implemented in pure Python (ordinary least squares) so
it runs with zero extra dependencies. If scikit-learn is installed it is
used for the same task and the engine name is reported either way.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any

from .standardization import NUMERIC_FIELDS


def _numeric(rows: list[dict[str, Any]], field: str) -> list[float]:
    return [float(r[field]) for r in rows
            if isinstance(r.get(field), (int, float)) and not isinstance(r.get(field), bool)]


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Descriptive statistics per numeric field. Missing values are skipped,
    never filled in."""
    summary: dict[str, Any] = {"row_count": len(rows), "fields": {}}
    for field in NUMERIC_FIELDS:
        values = _numeric(rows, field)
        if not values:
            continue
        summary["fields"][field] = {
            "count": len(values),
            "min": min(values),
            "max": max(values),
            "mean": round(statistics.fmean(values), 4),
            "median": round(statistics.median(values), 4),
            "stdev": round(statistics.pstdev(values), 4) if len(values) > 1 else 0.0,
        }
    timestamps = sorted(str(r["timestamp"]) for r in rows if r.get("timestamp"))
    if timestamps:
        summary["time_range"] = {"from": timestamps[0], "to": timestamps[-1]}
    return summary


def daily_energy(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Total energy_kwh per calendar day (only rows that have both)."""
    totals: dict[str, float] = defaultdict(float)
    for row in rows:
        ts, energy = row.get("timestamp"), row.get("energy_kwh")
        if ts and isinstance(energy, (int, float)):
            totals[str(ts)[:10]] += float(energy)
    return dict(sorted(totals.items()))


def correlation(rows: list[dict[str, Any]], x_field: str, y_field: str) -> float | None:
    pairs = [(float(r[x_field]), float(r[y_field])) for r in rows
             if isinstance(r.get(x_field), (int, float))
             and isinstance(r.get(y_field), (int, float))]
    if len(pairs) < 3:
        return None
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    num = sum((x - mx) * (y - my) for x, y in pairs)
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return round(num / den, 4) if den else None


def _ols(xs: list[float], ys: list[float]) -> tuple[float, float]:
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0
    return slope, my - slope * mx


def predict_power(rows: list[dict[str, Any]],
                  x_field: str = "irradiance_w_m2",
                  y_field: str = "power_w") -> dict[str, Any]:
    """Train/test linear regression model: irradiance → power by default.

    Deterministic split (every 4th row is test) so results are
    reproducible. Requires ≥8 verified paired rows.
    """
    pairs = [(float(r[x_field]), float(r[y_field])) for r in rows
             if isinstance(r.get(x_field), (int, float))
             and isinstance(r.get(y_field), (int, float))]
    if len(pairs) < 8:
        return {"ok": False,
                "message": f"Need at least 8 verified rows with both {x_field} "
                           f"and {y_field}; found {len(pairs)}. No model trained "
                           "— the system does not invent training data."}

    test = [p for i, p in enumerate(pairs) if i % 4 == 3]
    train = [p for i, p in enumerate(pairs) if i % 4 != 3]
    engine = "pure-python-ols"
    try:
        from sklearn.linear_model import LinearRegression  # optional
        model = LinearRegression().fit([[x] for x, _ in train], [y for _, y in train])
        slope, intercept = float(model.coef_[0]), float(model.intercept_)
        engine = "scikit-learn LinearRegression"
    except ImportError:
        slope, intercept = _ols([x for x, _ in train], [y for _, y in train])

    def metrics(data: list[tuple[float, float]]) -> dict[str, float]:
        errors = [abs(y - (slope * x + intercept)) for x, y in data]
        mean_y = statistics.fmean([y for _, y in data])
        ss_tot = sum((y - mean_y) ** 2 for _, y in data)
        ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in data)
        return {"mae": round(statistics.fmean(errors), 4),
                "r2": round(1 - ss_res / ss_tot, 4) if ss_tot else 0.0,
                "n": len(data)}

    return {
        "ok": True, "engine": engine, "x_field": x_field, "y_field": y_field,
        "slope": round(slope, 6), "intercept": round(intercept, 4),
        "formula": f"{y_field} = {slope:.4f} × {x_field} + {intercept:.2f}",
        "train": metrics(train), "test": metrics(test),
        "note": "Trained only on user-verified numerical measurements.",
    }
