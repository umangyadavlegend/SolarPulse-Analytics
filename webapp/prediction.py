"""ML prediction: multiple linear regression on VERIFIED readings.

Pure Python (ridge-regularised OLS on standardised features, solved
via normal equations + Gaussian elimination) — no numpy/scikit-learn
needed, so the Render free build stays light. Honest by design:
needs >=20 usable verified rows, reports held-out R²/MAE, and never
invents training data.
"""
from __future__ import annotations

import math
import statistics

MIN_ROWS = 20
FEATURES = [
    # field, label, unit, min, max
    ("irradiance_w_m2", "Irradiance", "W/m²", 0.0, 1500.0),
    ("temperature_c", "Temperature", "°C", -20.0, 60.0),
    ("humidity_pct", "Humidity", "%", 0.0, 100.0),
    ("wind_speed_ms", "Wind speed", "m/s", 0.0, 50.0),
]
FEATURE_META = {f[0]: f for f in FEATURES}
TARGETS = [("energy_kwh", "Energy generated", "kWh"),
           ("power_w", "Power output", "W")]
RIDGE_LAMBDA = 1.0


def _num(row, field):
    value = row.get(field)
    if isinstance(value, (int, float)) and not isinstance(value, bool) \
            and math.isfinite(value):
        return float(value)
    return None


def _solve(matrix, vector):
    """Gaussian elimination with partial pivoting. Returns x or None."""
    n = len(vector)
    aug = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            return None
        aug[col], aug[pivot] = aug[pivot], aug[col]
        for r in range(col + 1, n):
            factor = aug[r][col] / aug[col][col]
            for c in range(col, n + 1):
                aug[r][c] -= factor * aug[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (aug[i][n] - sum(aug[i][j] * x[j]
                                for j in range(i + 1, n))) / aug[i][i]
    return x


def _fit(xs, ys):
    """Ridge regression on standardised features.

    Returns dict with original-unit coefficients + intercept, or None.
    """
    n, p = len(ys), len(xs[0])
    x_means = [statistics.fmean(col) for col in zip(*xs)]
    x_stds = []
    for j in range(p):
        sd = statistics.pstdev([row[j] for row in xs])
        x_stds.append(sd if sd > 0 else 1.0)
    y_mean = statistics.fmean(ys)
    z = [[(row[j] - x_means[j]) / x_stds[j] for j in range(p)]
         for row in xs]
    # Normal equations (ZᵀZ + λI) β = Zᵀ(y - ȳ)
    matrix = [[sum(z[k][i] * z[k][j] for k in range(n))
               + (RIDGE_LAMBDA if i == j else 0.0)
               for j in range(p)] for i in range(p)]
    vector = [sum(z[k][i] * (ys[k] - y_mean) for k in range(n))
              for i in range(p)]
    beta = _solve(matrix, vector)
    if beta is None:
        return None
    coefficients = [beta[j] / x_stds[j] for j in range(p)]
    intercept = y_mean - sum(coefficients[j] * x_means[j]
                             for j in range(p))
    return {"coefficients": coefficients, "intercept": intercept,
            "feature_means": x_means}


def _metrics(xs, ys, coefficients, intercept):
    if not ys:
        return {"n": 0, "r2": None, "mae": None, "rmse": None}
    preds = [intercept + sum(c * v for c, v in zip(coefficients, row))
             for row in xs]
    mean_y = statistics.fmean(ys)
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, preds))
    return {
        "n": len(ys),
        "r2": round(1 - ss_res / ss_tot, 4) if ss_tot else None,
        "mae": round(statistics.fmean(
            [abs(y - p) for y, p in zip(ys, preds)]), 4),
        "rmse": round(math.sqrt(ss_res / len(ys)), 4),
    }


def _select(rows):
    """Choose target + features with enough real coverage/variance."""
    for target, t_label, unit in TARGETS:
        base = [r for r in rows if _num(r, target) is not None
                and _num(r, "irradiance_w_m2") is not None]
        if len(base) < MIN_ROWS:
            continue
        features = ["irradiance_w_m2"]
        for field, *_ in FEATURES[1:]:
            present = [_num(r, field) for r in base]
            present = [v for v in present if v is not None]
            if len(present) >= 0.8 * len(base) and len(present) >= MIN_ROWS \
                    and statistics.pstdev(present) > 0:
                features.append(field)
        usable = [r for r in base
                  if all(_num(r, f) is not None for f in features)]
        if len(usable) >= MIN_ROWS and statistics.pstdev(
                [_num(r, "irradiance_w_m2") for r in usable]) > 0:
            return target, t_label, unit, features, usable
    return None


def train_model(rows: list[dict]) -> dict:
    """Train + evaluate. Returns ok=False with honest reason if the
    verified data cannot support a model."""
    selected = _select(rows)
    if selected is None:
        counts = {}
        for target, _, _ in TARGETS:
            counts[target] = sum(
                1 for r in rows if _num(r, target) is not None
                and _num(r, "irradiance_w_m2") is not None)
        return {
            "ok": False,
            "message": (
                f"Prediction needs at least {MIN_ROWS} verified rows "
                "with both irradiance and energy (kWh) or power (W). "
                f"Your data has {counts['energy_kwh']} such energy "
                f"row(s) and {counts['power_w']} power row(s). Import "
                "more verified readings — no model is trained and "
                "nothing is invented."),
            "min_rows": MIN_ROWS, "usable": counts,
        }
    target, t_label, unit, features, usable = selected
    xs = [[_num(r, f) for f in features] for r in usable]
    ys = [_num(r, target) for r in usable]
    # Deterministic held-out split: every 4th row is test.
    test_idx = [i for i in range(len(ys)) if i % 4 == 3]
    train_idx = [i for i in range(len(ys)) if i % 4 != 3]
    fitted = _fit([xs[i] for i in train_idx], [ys[i] for i in train_idx])
    if fitted is None:  # pragma: no cover - ridge makes this unlikely
        return {"ok": False,
                "message": "Model could not be fitted on your data."}
    coef, intercept = fitted["coefficients"], fitted["intercept"]
    feature_info = []
    for j, field in enumerate(features):
        _, label, f_unit, lo, hi = FEATURE_META[field]
        feature_info.append({
            "field": field, "label": label, "unit": f_unit,
            "min": lo, "max": hi,
            "coefficient": round(coef[j], 6),
            "training_mean": round(fitted["feature_means"][j], 3),
        })
    formula = f"{t_label} ({unit}) = {intercept:.3f}" + "".join(
        f" {'+' if coef[j] >= 0 else '−'} {abs(coef[j]):.5f}×"
        f"{FEATURE_META[f][1]}"
        for j, f in enumerate(features))
    model = {
        "ok": True,
        "engine": "pure-python ridge regression (standardised OLS)",
        "target": target, "target_label": t_label, "unit": unit,
        "features": feature_info,
        "feature_fields": features,
        "coefficients": coef, "intercept": intercept,
        "formula": formula,
        "rows_used": len(usable),
        "train": _metrics([xs[i] for i in train_idx],
                          [ys[i] for i in train_idx], coef, intercept),
        "test": _metrics([xs[i] for i in test_idx],
                         [ys[i] for i in test_idx], coef, intercept),
        "note": "Trained only on your verified readings. R²/MAE are "
                "measured on held-out rows the model did not train on.",
    }
    model["scenario"] = _recent_scenario(model, usable)
    return model


def _recent_scenario(model, usable):
    """Estimate using average conditions of the most recent days.

    Clearly a scenario, not a weather forecast.
    """
    dated = [r for r in usable
             if r.get("timestamp") and len(str(r["timestamp"])) >= 10]
    if not dated:
        return None
    dates = sorted({str(r["timestamp"])[:10] for r in dated})
    recent_dates = dates[-7:]
    recent = [r for r in dated
              if str(r["timestamp"])[:10] in recent_dates]
    inputs = {}
    for field in model["feature_fields"]:
        vals = [_num(r, field) for r in recent]
        vals = [v for v in vals if v is not None]
        if not vals:
            return None
        inputs[field] = round(statistics.fmean(vals), 3)
    result = predict_with_model(model, inputs)
    if result is None:
        return None
    return {
        "label": "Next-day scenario (not a weather forecast)",
        "basis": f"Average conditions from your most recent "
                 f"{len(recent_dates)} day(s) of verified data "
                 f"({recent_dates[0]} to {recent_dates[-1]}, "
                 f"{len(recent)} reading(s)). Real output depends on "
                 "actual weather.",
        "inputs": inputs,
        "prediction": result["prediction"], "unit": model["unit"],
    }


def predict_with_model(model: dict, inputs: dict):
    """Validate inputs and predict. Returns dict or raises ValueError."""
    values = []
    clean = {}
    for field in model["feature_fields"]:
        _, label, unit, lo, hi = FEATURE_META[field]
        raw = inputs.get(field)
        if raw is None or raw == "":
            raise ValueError(f"Please enter {label} ({unit}).")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{label} must be a number.")
        if not math.isfinite(value) or value < lo or value > hi:
            raise ValueError(
                f"{label} must be between {lo:g} and {hi:g} {unit}.")
        values.append(value)
        clean[field] = value
    raw_prediction = model["intercept"] + sum(
        c * v for c, v in zip(model["coefficients"], values))
    prediction = max(0.0, raw_prediction)
    return {
        "prediction": round(prediction, 4),
        "unit": model["unit"],
        "target_label": model["target_label"],
        "inputs": clean,
        "clamped_to_zero": raw_prediction < 0,
        "model_test_r2": model["test"]["r2"],
        "model_test_mae": model["test"]["mae"],
        "rows_used": model["rows_used"],
        "note": "Estimate from a regression trained on your verified "
                "readings; actual output varies with real conditions.",
    }


def public_model(model: dict) -> dict:
    """Model dict safe for JSON (drops raw coefficient list dup)."""
    if not model.get("ok"):
        return model
    return {k: v for k, v in model.items()
            if k not in ("coefficients", "intercept")}
