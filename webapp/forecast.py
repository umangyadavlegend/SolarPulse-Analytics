"""Weather-aware generation forecast via Open-Meteo (free, no key).

The fetch happens server-side (browser CSP stays same-origin only).
Tomorrow's forecast conditions for each plant city are fed into the
user's own ML model (trained on their verified readings). Forecast
weather is an external estimate; the prediction carries the model's
held-out error as its uncertainty range. Any network failure falls
back to an honest message — nothing is invented.
"""
from __future__ import annotations

import json
import statistics
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta

from .innovate import lookup_city, map_data
from .prediction import predict_with_model, public_model, train_model

API_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_TTL_SECONDS = 3600
_cache: dict[tuple, tuple[float, dict]] = {}


def _http_get_json(url: str, timeout: float = 8.0) -> dict:
    """Isolated so tests can monkeypatch it (no real network)."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "SolarPulse-Analytics/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_weather(lat: float, lon: float) -> dict:
    """Tomorrow's daylight-average conditions for one location."""
    today = date.today()
    cache_key = (round(lat, 3), round(lon, 3), today.isoformat())
    cached = _cache.get(cache_key)
    if cached and time.monotonic() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]
    params = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon,
        "hourly": "shortwave_radiation,temperature_2m,"
                  "relative_humidity_2m,wind_speed_10m,cloud_cover",
        "forecast_days": 2, "timezone": "auto",
    })
    payload = _http_get_json(f"{API_URL}?{params}")
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    tomorrow = (today + timedelta(days=1)).isoformat()
    # Prefer tomorrow; if the API's local date differs, use the last
    # date present rather than failing.
    target = tomorrow if any(str(t).startswith(tomorrow)
                             for t in times) else (
        str(times[-1])[:10] if times else tomorrow)

    def series(name):
        values = hourly.get(name) or []
        return [values[i] for i, t in enumerate(times)
                if str(t).startswith(target) and i < len(values)
                and isinstance(values[i], (int, float))]

    radiation = series("shortwave_radiation")
    daylight_idx = [i for i, t in enumerate(times)
                    if str(t).startswith(target)
                    and i < len(hourly.get("shortwave_radiation") or [])
                    and isinstance(
                        hourly["shortwave_radiation"][i], (int, float))
                    and hourly["shortwave_radiation"][i] > 10]

    def daylight_mean(name):
        values = hourly.get(name) or []
        picked = [values[i] for i in daylight_idx
                  if i < len(values)
                  and isinstance(values[i], (int, float))]
        return statistics.fmean(picked) if picked else None

    def mean_or_none(values):
        return statistics.fmean(values) if values else None

    daylight_radiation = [hourly["shortwave_radiation"][i]
                          for i in daylight_idx]
    wind_kmh = daylight_mean("wind_speed_10m")
    result = {
        "date": target,
        "irradiance_w_m2": _round(mean_or_none(daylight_radiation), 1),
        "peak_irradiance_w_m2": _round(max(radiation), 1)
        if radiation else None,
        "temperature_c": _round(daylight_mean("temperature_2m"), 1),
        "humidity_pct": _round(
            daylight_mean("relative_humidity_2m"), 1),
        "wind_speed_ms": _round(wind_kmh / 3.6, 2)
        if wind_kmh is not None else None,
        "cloud_cover_pct": _round(daylight_mean("cloud_cover"), 1),
        "sunshine_hours": round(len(daylight_idx), 1),
        "source": "Open-Meteo forecast (free weather API, no key)",
    }
    _cache[cache_key] = (time.monotonic(), result)
    return result


def _round(value, digits=2):
    return round(value, digits) if value is not None else None


def build_forecast(rows: list[dict], city: str | None = None) -> dict:
    """Per-location tomorrow forecast + ML generation estimate."""
    model = train_model(rows)
    locations = []
    if city:
        coords = lookup_city(city)
        if coords is None:
            return {"ok": False,
                    "message": f"'{city}' is not in the built-in city "
                               "list yet. Try a nearby major city.",
                    "locations": []}
        locations.append({"name": city.strip().title(),
                          "location": city.strip().title(),
                          "lat": coords[0], "lon": coords[1]})
    else:
        seen = set()
        for marker in map_data(rows)["markers"]:
            key = (marker["location"] or marker["name"]).lower()
            if key in seen:
                continue
            seen.add(key)
            locations.append({"name": marker["name"],
                              "location": marker["location"],
                              "lat": marker["lat"], "lon": marker["lon"]})
        locations = locations[:6]
    if not locations:
        return {"ok": False, "locations": [],
                "message": "No plant location recognised yet. Import "
                           "data with a Location column (e.g. Bhopal, "
                           "Chennai), or enter a city to see its "
                           "weather-based forecast."}
    forecasts = []
    for place in locations:
        entry = {**place}
        try:
            weather = fetch_weather(place["lat"], place["lon"])
        except Exception:
            entry.update({
                "available": False,
                "message": "Weather service unreachable right now. "
                           "Please try again in a few minutes — no "
                           "forecast is invented when the source is "
                           "down."})
            forecasts.append(entry)
            continue
        entry["weather"] = weather
        entry["available"] = True
        if model.get("ok") and weather.get("irradiance_w_m2") is not None:
            inputs = {field: weather.get(field) for field in
                      ("irradiance_w_m2", "temperature_c",
                       "humidity_pct", "wind_speed_ms")}
            inputs = {k: v for k, v in inputs.items() if v is not None}
            try:
                prediction = predict_with_model(model, inputs)
                mae = model["test"]["mae"]
                value = prediction["prediction"]
                entry["prediction"] = {
                    "value": value, "unit": prediction["unit"],
                    "low": round(max(value - mae, 0), 3),
                    "high": round(value + mae, 3),
                    "basis": "Your ML model fed with tomorrow's "
                             "forecast daylight-average conditions; "
                             "range = prediction ± held-out MAE "
                             f"({mae} {prediction['unit']}).",
                }
            except ValueError as exc:
                entry["prediction"] = None
                entry["prediction_note"] = str(exc)
        else:
            entry["prediction"] = None
            entry["prediction_note"] = (
                model.get("message")
                or "Forecast irradiance unavailable for this city.")
        forecasts.append(entry)
    return {
        "ok": any(f.get("available") for f in forecasts),
        "locations": forecasts,
        "model": public_model(model),
        "note": "Weather: Open-Meteo forecast for tomorrow, fetched "
                "server-side and cached for an hour per city. "
                "Generation is an estimate from your own ML model — "
                "actual output depends on real weather, shading and "
                "plant condition.",
    }
