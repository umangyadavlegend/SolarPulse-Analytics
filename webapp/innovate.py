"""Innovative features computed ONLY from a user's verified readings.

Solar Twin simulator, carbon/money impact, panel health scores,
plant map data, leaderboard/gamification and smart recommendations.

Honesty rules: every estimate is labelled with its assumptions and
method; missing values are skipped, never invented; heuristic scores
say so. Nothing here fabricates measurements.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import date, timedelta

from .insights import _extra_value, _group_key

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")

# Documented, user-editable assumptions (defaults only).
DEFAULT_TARIFF_INR_PER_KWH = 8.0
# India grid average emission factor commonly cited ~0.82 kg CO2/kWh
# (CEA baseline). It is an assumption, shown in the UI and editable.
DEFAULT_CO2_KG_PER_KWH = 0.82
TREE_KG_CO2_PER_YEAR = 21.0       # one mature tree, commonly cited
HOME_KWH_PER_YEAR = 900.0         # modest Indian household, assumption
TEMP_COEFFICIENT_PER_C = -0.004    # -0.4%/°C typical crystalline silicon
CLOUD_ATTENUATION = 0.75          # full overcast still leaves diffuse light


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


def _mean(values):
    return statistics.fmean(values) if values else None


def _round(value, digits=3):
    return round(value, digits) if value is not None else None


# ----------------------------------------------------------------------
# Shared grouping (plant first, else location)
# ----------------------------------------------------------------------
def group_stats(rows: list[dict]) -> list[dict]:
    """Per-plant (or per-location) aggregates from verified rows."""
    kind = None
    for candidate in ("plant", "location"):
        if any(_group_key(r, candidate) for r in rows):
            kind = candidate
            break
    groups: dict[str, list[dict]] = defaultdict(list)
    if kind is None:
        if rows:
            groups["All readings"] = list(rows)
        kind = "all"
    else:
        for row in rows:
            key = _group_key(row, kind)
            if key:
                groups[key].append(row)
    all_dates = sorted({d for d in (_date(r) for r in rows) if d})
    out = []
    for name, grows in groups.items():
        energy = [v for v in (_num(r, "energy_kwh") for r in grows)
                  if v is not None]
        power = [v for v in (_num(r, "power_w") for r in grows)
                 if v is not None]
        eff = [v for v in (_num(r, "panel_efficiency_pct") for r in grows)
               if v is not None]
        irr = [v for v in (_num(r, "irradiance_w_m2") for r in grows)
               if v is not None]
        dates = sorted({d for d in (_date(r) for r in grows) if d})
        daily: dict[str, float] = defaultdict(float)
        for row in grows:
            d, e = _date(row), _num(row, "energy_kwh")
            if d and e is not None:
                daily[d] += e
        locations = Counter(
            str(v) for v in (_extra_value(r, ("location", "site", "city"))
                             for r in grows) if v not in (None, ""))
        # Energy per unit irradiance on paired rows (output vs expected).
        paired = [(e, i) for e, i in
                  ((_num(r, "energy_kwh"), _num(r, "irradiance_w_m2"))
                   for r in grows) if e is not None and i]
        ratio = (sum(e for e, _ in paired) / sum(i for _, i in paired)
                 if paired and sum(i for _, i in paired) > 0 else None)
        metric_values = energy or power
        anomalies = 0
        if len(metric_values) >= 5:
            mu = statistics.fmean(metric_values)
            sd = statistics.pstdev(metric_values)
            if sd > 0:
                anomalies = sum(1 for v in metric_values
                                if abs(v - mu) > 3 * sd)
        out.append({
            "name": name, "kind": kind,
            "location": locations.most_common(1)[0][0]
            if locations else None,
            "rows": len(grows), "dates": dates,
            "daily_energy": dict(sorted(daily.items())),
            "total_energy_kwh": _round(sum(energy)) if energy else None,
            "avg_daily_energy_kwh": _round(
                sum(daily.values()) / len(daily)) if daily else None,
            "avg_energy_kwh": _round(_mean(energy)),
            "avg_power_w": _round(_mean(power), 1),
            "peak_power_w": _round(max(power), 1) if power else None,
            "peak_energy_kwh": _round(max(energy)) if energy else None,
            "avg_efficiency_pct": _round(_mean(eff), 2),
            "avg_irradiance_w_m2": _round(_mean(irr), 1),
            "energy_per_irradiance": ratio,
            "completeness": _round(
                len(dates) / len(all_dates), 3) if all_dates else None,
            "anomalies": anomalies,
        })
    out.sort(key=lambda g: (g["avg_daily_energy_kwh"] is None,
                            -(g["avg_daily_energy_kwh"] or 0),
                            g["name"]))
    return out


def baseline(rows: list[dict]) -> dict:
    """Observed baseline for the simulator / impact, from verified data."""
    daily: dict[str, float] = defaultdict(float)
    energy = []
    for row in rows:
        e = _num(row, "energy_kwh")
        if e is not None:
            energy.append(e)
            d = _date(row)
            if d:
                daily[d] += e
    eff = [v for v in (_num(r, "panel_efficiency_pct") for r in rows)
           if v is not None]
    avg_daily = (sum(daily.values()) / len(daily)) if daily else None
    return {
        "row_count": len(rows),
        "days": len(daily),
        "total_energy_kwh": _round(sum(energy)) if energy else None,
        "avg_daily_energy_kwh": _round(avg_daily),
        "avg_efficiency_pct": _round(_mean(eff), 2),
        "has_energy": bool(energy),
    }


# ----------------------------------------------------------------------
# 1. Solar Twin + What-If simulator
# ----------------------------------------------------------------------
SIM_RANGES = {
    "additional_panels_pct": (-50.0, 200.0),
    "tilt_change_deg": (-30.0, 30.0),
    "soiling_pct": (0.0, 50.0),
    "cloud_cover_pct": (0.0, 90.0),
    "temperature_change_c": (-15.0, 20.0),
    "manual_baseline_kwh": (0.0, 1_000_000.0),
}


def simulate(rows: list[dict], payload: dict,
             tariff: float = DEFAULT_TARIFF_INR_PER_KWH) -> dict:
    """Transparent physics-informed scenario estimate.

    Baseline is the user's observed average daily energy (verified
    data) or a manual baseline they type. The baseline day is assumed
    clean, clear, at current tilt/temperature; sliders describe the
    scenario relative to it. This is an estimate, not a measurement.
    """
    base = baseline(rows)
    values = {}
    for field, (low, high) in SIM_RANGES.items():
        raw = payload.get(field)
        if raw in (None, ""):
            values[field] = 0.0
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{field} must be a number.")
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError(
                f"{field} must be between {low:g} and {high:g}.")
        values[field] = value
    cleaning = bool(payload.get("cleaning"))
    manual = values["manual_baseline_kwh"]
    baseline_daily = manual if manual > 0 else base["avg_daily_energy_kwh"]
    if not baseline_daily:
        return {
            "ok": False, "baseline": base,
            "message": "No verified daily energy yet. Import solar data "
                       "with energy values and dates, or type a manual "
                       "baseline (kWh/day) to explore scenarios. "
                       "Nothing is invented for you.",
        }
    panel_factor = 1 + values["additional_panels_pct"] / 100
    # Simplified tilt model: baseline tilt assumed optimal; moving
    # away by θ scales direct irradiance by cos(θ).
    tilt_factor = math.cos(math.radians(values["tilt_change_deg"]))
    soiling_factor = 1.0 if cleaning else 1 - values["soiling_pct"] / 100
    cloud_factor = 1 - CLOUD_ATTENUATION * values["cloud_cover_pct"] / 100
    temp_factor = 1 + TEMP_COEFFICIENT_PER_C * values["temperature_change_c"]
    factors = {
        "panels": round(panel_factor, 4),
        "tilt": round(tilt_factor, 4),
        "soiling": round(soiling_factor, 4),
        "cloud": round(cloud_factor, 4),
        "temperature": round(temp_factor, 4),
    }
    combined = (panel_factor * tilt_factor * soiling_factor
                * cloud_factor * temp_factor)
    scenario_daily = baseline_daily * combined
    delta_pct = (combined - 1) * 100
    return {
        "ok": True,
        "baseline_source": ("manual baseline you entered" if manual > 0
                            else f"your verified average over "
                                 f"{base['days']} day(s)"),
        "baseline": {**base, "daily_kwh": round(baseline_daily, 3),
                     "monthly_kwh": round(baseline_daily * 30, 2),
                     "monthly_value_inr": round(
                         baseline_daily * 30 * tariff, 2)},
        "scenario": {
            "daily_kwh": round(scenario_daily, 3),
            "monthly_kwh": round(scenario_daily * 30, 2),
            "monthly_value_inr": round(scenario_daily * 30 * tariff, 2),
            "delta_pct": round(delta_pct, 2),
            "delta_daily_kwh": round(scenario_daily - baseline_daily, 3),
            "delta_monthly_inr": round(
                (scenario_daily - baseline_daily) * 30 * tariff, 2),
        },
        "inputs": {**values, "cleaning": cleaning},
        "factors": factors,
        "tariff_inr_per_kwh": tariff,
        "formulas": [
            "Scenario = baseline × panel factor × tilt factor × "
            "soiling factor × cloud factor × temperature factor",
            "Panel factor = 1 + additional panels % / 100",
            "Tilt factor = cos(tilt change°) — simplified; baseline "
            "tilt assumed optimal",
            "Soiling factor = 1 − dust % / 100 (1.0 when cleaning "
            "is on, i.e. dust loss removed)",
            f"Cloud factor = 1 − {CLOUD_ATTENUATION} × cloud % / 100 "
            "(diffuse light still reaches panels under cloud)",
            "Temperature factor = 1 − 0.004 × Δ°C "
            "(typical −0.4%/°C panel temperature coefficient)",
            "Monthly = daily × 30. ₹ values use your tariff setting.",
        ],
        "note": "Estimate only — a transparent what-if model, not a "
                "measurement or guarantee. Real output also depends "
                "on shading, inverter limits, wiring and weather.",
    }


# ----------------------------------------------------------------------
# 2. Carbon + money impact
# ----------------------------------------------------------------------
def impact(rows: list[dict], tariff: float = DEFAULT_TARIFF_INR_PER_KWH,
           co2_factor: float = DEFAULT_CO2_KG_PER_KWH) -> dict:
    base = baseline(rows)
    total = base["total_energy_kwh"]
    settings = {"tariff_inr_per_kwh": tariff,
                "co2_kg_per_kwh": co2_factor}
    if not total:
        return {"ok": False, "settings": settings, "baseline": base,
                "message": "No verified energy readings yet. Import "
                           "solar data with energy (kWh) values and "
                           "your carbon/money impact will appear here."}
    co2_kg = total * co2_factor
    return {
        "ok": True, "settings": settings, "baseline": base,
        "total_energy_kwh": total,
        "co2_avoided_kg": round(co2_kg, 2),
        "co2_avoided_tonnes": round(co2_kg / 1000, 4),
        "trees_equivalent": round(co2_kg / TREE_KG_CO2_PER_YEAR, 2),
        "homes_powered_year_equiv": round(total / HOME_KWH_PER_YEAR, 3),
        "money_saved_inr": round(total * tariff, 2),
        "avg_daily_energy_kwh": base["avg_daily_energy_kwh"],
        "daily_money_inr": _round(
            (base["avg_daily_energy_kwh"] or 0) * tariff, 2)
        if base["avg_daily_energy_kwh"] else None,
        "assumptions": [
            f"CO₂ avoided = energy × {co2_factor:g} kg/kWh "
            "(India grid average assumption — editable).",
            f"Trees equivalent = CO₂ kg ÷ {TREE_KG_CO2_PER_YEAR:g} "
            "kg absorbed per mature tree per year (assumption).",
            f"Homes powered = energy ÷ {HOME_KWH_PER_YEAR:g} kWh "
            "per home per year (assumption).",
            f"Money saved = energy × ₹{tariff:g}/kWh (your tariff "
            "setting). Actual bills depend on net-metering rules.",
        ],
        "note": "Impact is calculated from your verified imported "
                "energy only; conversion factors are stated "
                "assumptions, not measurements.",
    }


# ----------------------------------------------------------------------
# 3. Panel health scores
# ----------------------------------------------------------------------
def _grade(score: float) -> str:
    return ("A" if score >= 85 else "B" if score >= 70 else
            "C" if score >= 55 else "D" if score >= 40 else "E")


def health_scores(rows: list[dict]) -> dict:
    groups = group_stats(rows)
    if not groups:
        return {"ok": False, "groups": [],
                "message": "No verified readings yet. Import solar "
                           "data to see per-plant health scores."}
    effs = [g["avg_efficiency_pct"] for g in groups
            if g["avg_efficiency_pct"] is not None]
    ratios = [g["energy_per_irradiance"] for g in groups
              if g["energy_per_irradiance"]]
    fleet_eff = statistics.median(effs) if effs else None
    fleet_ratio = statistics.median(ratios) if ratios else None
    scored = []
    for group in groups:
        parts = []  # (points earned, points possible, label)
        if group["avg_efficiency_pct"] is not None and fleet_eff:
            ratio = min(group["avg_efficiency_pct"] / fleet_eff, 1.15)
            parts.append((30 * min(ratio, 1.0), 30, "efficiency"))
        if group["energy_per_irradiance"] and fleet_ratio:
            ratio = min(group["energy_per_irradiance"] / fleet_ratio, 1.15)
            parts.append((30 * min(ratio, 1.0), 30, "output vs sunlight"))
        anomaly_share = group["anomalies"] / max(group["rows"], 1)
        parts.append((20 * max(0.0, 1 - anomaly_share * 5), 20,
                      "reading stability"))
        if group["completeness"] is not None:
            parts.append((20 * group["completeness"], 20,
                          "data completeness"))
        earned = sum(p[0] for p in parts)
        possible = sum(p[1] for p in parts) or 1
        score = round(100 * earned / possible, 1)
        reasons, actions = [], []
        if group["avg_efficiency_pct"] is not None and fleet_eff:
            if group["avg_efficiency_pct"] < 0.85 * fleet_eff:
                reasons.append(
                    f"Efficiency {group['avg_efficiency_pct']:g}% is "
                    f"below the fleet median {fleet_eff:g}%.")
                actions.append("Clean panels and check for shading.")
            else:
                reasons.append(
                    f"Efficiency {group['avg_efficiency_pct']:g}% is "
                    "healthy vs the fleet.")
        if group["energy_per_irradiance"] and fleet_ratio:
            rel = group["energy_per_irradiance"] / fleet_ratio
            if rel < 0.8:
                reasons.append(
                    f"Output per unit sunlight is {rel * 100:.0f}% of "
                    "the fleet median.")
                actions.append("Inspect wiring, inverter and panel "
                               "condition.")
            else:
                reasons.append("Output per unit sunlight is in line "
                               "with the fleet.")
        if group["anomalies"]:
            reasons.append(f"{group['anomalies']} unusual reading(s) "
                           "detected (>3σ).")
            actions.append("Review the unusual readings in Alerts.")
        if group["completeness"] is not None \
                and group["completeness"] < 0.8:
            reasons.append(
                f"Data present on {group['completeness'] * 100:.0f}% "
                "of recorded days.")
            actions.append("Check logger/meter gaps for missing days.")
        if not actions:
            actions.append("Keep monitoring — no action needed.")
        scored.append({
            "name": group["name"], "kind": group["kind"],
            "location": group["location"], "rows": group["rows"],
            "score": score, "grade": _grade(score),
            "confidence": ("low — fewer than 3 readings"
                           if group["rows"] < 3 else "normal"),
            "components": [{"label": label,
                            "points": round(points, 1),
                            "possible": possible_pts}
                           for points, possible_pts, label in parts],
            "avg_efficiency_pct": group["avg_efficiency_pct"],
            "avg_daily_energy_kwh": group["avg_daily_energy_kwh"],
            "reasons": reasons, "actions": actions,
        })
    scored.sort(key=lambda g: -g["score"])
    return {"ok": True, "groups": scored,
            "fleet_median_efficiency_pct": _round(fleet_eff, 2),
            "method": "Heuristic score (not a certified inspection): "
                      "efficiency vs fleet median (30), energy per "
                      "unit irradiance vs fleet median (30), reading "
                      "stability (20), data completeness (20); "
                      "missing components are re-weighted, never "
                      "invented."}


# ----------------------------------------------------------------------
# 5. Plant map (built-in city coordinates; no external tiles)
# ----------------------------------------------------------------------
CITY_COORDS = {
    "agra": (27.18, 78.01), "ahmedabad": (23.03, 72.59),
    "amritsar": (31.63, 74.87), "aurangabad": (19.88, 75.34),
    "bengaluru": (12.97, 77.59), "bangalore": (12.97, 77.59),
    "bhopal": (23.26, 77.41), "bhubaneswar": (20.30, 85.82),
    "chandigarh": (30.73, 76.78), "chennai": (13.08, 80.27),
    "coimbatore": (11.02, 76.96), "dehradun": (30.32, 78.03),
    "delhi": (28.61, 77.21), "new delhi": (28.61, 77.21),
    "guwahati": (26.14, 91.74), "gwalior": (26.22, 78.18),
    "hyderabad": (17.39, 78.49), "indore": (22.72, 75.86),
    "jabalpur": (23.18, 79.99), "jaipur": (26.91, 75.79),
    "jodhpur": (26.24, 73.02), "kanpur": (26.45, 80.33),
    "kochi": (9.93, 76.27), "kolkata": (22.57, 88.36),
    "lucknow": (26.85, 80.95), "ludhiana": (30.90, 75.86),
    "madurai": (9.93, 78.12), "mangaluru": (12.91, 74.86),
    "meerut": (28.98, 77.71), "mumbai": (19.08, 72.88),
    "mysuru": (12.30, 76.64), "nagpur": (21.15, 79.09),
    "nashik": (20.00, 73.79), "patna": (25.59, 85.14),
    "pune": (18.52, 73.86), "raipur": (21.25, 81.63),
    "rajkot": (22.30, 70.80), "ranchi": (23.34, 85.31),
    "surat": (21.17, 72.83), "thiruvananthapuram": (8.52, 76.94),
    "tiruchirappalli": (10.79, 78.70), "udaipur": (24.59, 73.71),
    "vadodara": (22.31, 73.18), "varanasi": (25.32, 82.99),
    "vijayawada": (16.51, 80.65), "visakhapatnam": (17.69, 83.22),
}


def lookup_city(name) -> tuple | None:
    if not name:
        return None
    key = str(name).strip().lower()
    if key in CITY_COORDS:
        return CITY_COORDS[key]
    for city, coords in CITY_COORDS.items():
        if city in key or key in city:
            return coords
    return None


def map_data(rows: list[dict]) -> dict:
    groups = group_stats(rows)
    health = {g["name"]: g for g in health_scores(rows).get("groups", [])}
    dailies = [g["avg_daily_energy_kwh"] for g in groups
               if g["avg_daily_energy_kwh"] is not None]
    median_daily = statistics.median(dailies) if dailies else None
    markers, unknown = [], []
    for group in groups:
        place = group["location"] or (
            group["name"] if group["kind"] == "location" else None)
        coords = lookup_city(place)
        entry = {
            "name": group["name"], "location": place,
            "total_energy_kwh": group["total_energy_kwh"],
            "avg_daily_energy_kwh": group["avg_daily_energy_kwh"],
            "avg_efficiency_pct": group["avg_efficiency_pct"],
            "health_score": health.get(group["name"], {}).get("score"),
            "health_grade": health.get(group["name"], {}).get("grade"),
        }
        if coords is None:
            unknown.append({**entry,
                            "reason": "Location not in the built-in "
                                      "city list — shown here instead "
                                      "of on the map."})
            continue
        rel = None
        if median_daily and group["avg_daily_energy_kwh"] is not None:
            rel = group["avg_daily_energy_kwh"] / median_daily
        entry.update({
            "lat": coords[0], "lon": coords[1],
            "performance": ("good" if rel is not None and rel >= 0.95
                            else "average" if rel is not None
                            and rel >= 0.7 else
                            "attention" if rel is not None else "unknown"),
            "relative_to_median": _round(rel, 3),
        })
        markers.append(entry)
    return {"ok": bool(markers or unknown), "markers": markers,
            "unknown_locations": unknown,
            "bounds": {"lon_min": 68.0, "lon_max": 97.5,
                       "lat_min": 6.5, "lat_max": 37.5},
            "note": "Stylised India map (no external tiles). Marker "
                    "colour compares average daily energy with your "
                    "fleet median; coordinates come from a built-in "
                    "city list."}


# ----------------------------------------------------------------------
# 6. Leaderboard + gamification
# ----------------------------------------------------------------------
def _streak(daily: dict) -> int:
    """Trailing consecutive calendar days at/above own median."""
    if not daily:
        return 0
    values = list(daily.values())
    median = statistics.median(values)
    streak, expected = 0, None
    for day in sorted(daily, reverse=True):
        try:
            current = date.fromisoformat(day)
        except ValueError:
            break
        if expected is not None and current != expected:
            break
        if daily[day] < median:
            break
        streak += 1
        expected = current - timedelta(days=1)
    return streak


def leaderboard(rows: list[dict]) -> dict:
    groups = group_stats(rows)
    if not groups:
        return {"ok": False, "entries": [],
                "message": "No verified readings yet. Import solar "
                           "data to start the plant leaderboard."}
    health = {g["name"]: g for g in health_scores(rows).get("groups", [])}
    all_dates = sorted({d for g in groups for d in g["dates"]})
    week = set(all_dates[-7:])
    # Badge winners.
    def winner(key, reverse=True, minimum=None):
        candidates = [g for g in groups if g.get(key) is not None
                      and (minimum is None or g[key] >= minimum)]
        if not candidates:
            return None
        return (max if reverse else min)(candidates,
                                         key=lambda g: g[key])["name"]
    peak = winner("peak_energy_kwh") or winner("peak_power_w")
    efficient = winner("avg_efficiency_pct")
    consistent, best_cv = None, None
    rising, best_rise = None, 0.10
    for group in groups:
        daily = [group["daily_energy"][d]
                 for d in sorted(group["daily_energy"])]
        if len(daily) >= 3 and statistics.fmean(daily) > 0:
            cv = statistics.pstdev(daily) / statistics.fmean(daily)
            if best_cv is None or cv < best_cv:
                consistent, best_cv = group["name"], cv
        if len(daily) >= 4:
            half = len(daily) // 2
            first, second = daily[:half], daily[half:]
            if statistics.fmean(first) > 0:
                rise = (statistics.fmean(second)
                        / statistics.fmean(first) - 1)
                if rise > best_rise:
                    rising, best_rise = group["name"], rise
    entries = []
    for rank, group in enumerate(groups, start=1):
        badges = []
        if group["name"] == peak:
            badges.append("🏆 Peak Performer")
        if group["name"] == efficient:
            badges.append("⚡ Most Efficient")
        if group["name"] == consistent:
            badges.append("🎯 Consistent")
        if group["name"] == rising:
            badges.append("📈 Rising Star")
        score = health.get(group["name"], {}).get("score")
        if score is not None and score < 55:
            badges.append("⚠️ Needs Attention")
        entries.append({
            "rank": rank,
            "medal": {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, ""),
            "name": group["name"], "location": group["location"],
            "avg_daily_energy_kwh": group["avg_daily_energy_kwh"],
            "total_energy_kwh": group["total_energy_kwh"],
            "avg_efficiency_pct": group["avg_efficiency_pct"],
            "health_score": score,
            "health_grade": health.get(group["name"], {}).get("grade"),
            "good_day_streak": _streak(group["daily_energy"]),
            "week_energy_kwh": _round(sum(
                v for d, v in group["daily_energy"].items()
                if d in week)) if week else None,
            "badges": badges,
        })
    champion = None
    if week and any(e["week_energy_kwh"] for e in entries):
        best = max(entries, key=lambda e: e["week_energy_kwh"] or 0)
        champion = {"name": best["name"],
                    "week_energy_kwh": best["week_energy_kwh"],
                    "period": f"{min(week)} to {max(week)}"}
    return {"ok": True, "entries": entries,
            "weekly_champion": champion,
            "method": "Ranked by average daily verified energy. "
                      "Streak = trailing consecutive days at or above "
                      "the plant's own median. Weekly champion uses "
                      "the latest 7 recorded dates in your data."}


# ----------------------------------------------------------------------
# 7. Smart recommendations
# ----------------------------------------------------------------------
def recommendations(rows: list[dict],
                    tariff: float = DEFAULT_TARIFF_INR_PER_KWH) -> dict:
    groups = group_stats(rows)
    base = baseline(rows)
    if not groups or not base["avg_daily_energy_kwh"]:
        return {"ok": False, "recommendations": [],
                "message": "Import verified solar data with energy "
                           "values and dates to get ranked, "
                           "data-backed recommendations."}
    health = {g["name"]: g for g in health_scores(rows)["groups"]}
    recs = []

    def add(title, detail, gain_daily, effort, confidence, method,
            link=None):
        recs.append({
            "title": title, "detail": detail,
            "estimated_gain_kwh_per_day": _round(gain_daily),
            "estimated_gain_inr_per_month": _round(
                gain_daily * 30 * tariff, 2) if gain_daily else None,
            "effort": effort, "confidence": confidence,
            "method": method, "link": link,
        })

    ratios = [g["energy_per_irradiance"] for g in groups
              if g["energy_per_irradiance"]]
    fleet_ratio = statistics.median(ratios) if ratios else None
    for group in groups:
        score = health.get(group["name"], {}).get("score")
        daily = group["avg_daily_energy_kwh"] or 0
        if score is not None and score < 70 and daily:
            add(f"Clean and inspect {group['name']}",
                f"Health score is {score:g}/100 "
                f"({health[group['name']]['grade']}). Dust/shading "
                "is a common, cheap-to-fix cause of lost output.",
                daily * 0.07, "Low", "Medium",
                "Assumes cleaning recovers ~7% of this plant's "
                "average daily energy (typical soiling loss range "
                "5–10%); verify with a before/after reading.")
        if fleet_ratio and group["energy_per_irradiance"] \
                and group["energy_per_irradiance"] < 0.8 * fleet_ratio \
                and daily:
            rel = group["energy_per_irradiance"] / fleet_ratio
            add(f"Investigate underperformance at {group['name']}",
                f"Output per unit sunlight is {rel * 100:.0f}% of "
                "the fleet median — check inverter, wiring, shading "
                "and panel damage.",
                daily * (1 / rel - 1) * 0.5, "Medium", "Medium",
                "Assumes fixing the cause recovers half the gap to "
                "the fleet median output-per-sunlight.")
        if group["completeness"] is not None \
                and group["completeness"] < 0.8:
            add(f"Fix missing data for {group['name']}",
                f"Readings exist on only "
                f"{group['completeness'] * 100:.0f}% of recorded "
                "days, which weakens analytics and ML accuracy.",
                0, "Low", "High",
                "Data-quality recommendation; no energy gain claimed.")
    if len(groups) >= 2:
        best = groups[0]
        fleet_daily = statistics.fmean(
            [g["avg_daily_energy_kwh"] for g in groups
             if g["avg_daily_energy_kwh"] is not None])
        if best["avg_daily_energy_kwh"] \
                and best["avg_daily_energy_kwh"] > 1.15 * fleet_daily:
            add(f"Learn from {best['name']}",
                f"{best['name']} averages "
                f"{best['avg_daily_energy_kwh']:g} kWh/day vs fleet "
                f"{fleet_daily:.2f} kWh/day. Compare its tilt, "
                "cleaning schedule and shading with other plants.",
                (best["avg_daily_energy_kwh"] - fleet_daily)
                * max(len(groups) - 1, 1) * 0.25,
                "Medium", "Low",
                "Assumes other plants could capture 25% of the gap "
                "to the best plant; site conditions differ, so "
                "treat as an upper-bound prompt to investigate.")
    effs = [g["avg_efficiency_pct"] for g in groups
            if g["avg_efficiency_pct"] is not None]
    if effs and statistics.fmean(effs) < 15:
        avg_eff = statistics.fmean(effs)
        add("Improve average panel efficiency",
            f"Fleet efficiency averages {avg_eff:.1f}%. Cleaning, "
            "better ventilation/tilt, or newer panels could lift it.",
            base["avg_daily_energy_kwh"] * (2 / avg_eff),
            "High", "Low",
            "Assumes a +2 percentage-point efficiency gain scales "
            "output proportionally; panel replacement economics "
            "need a site quote.")
    add("Try +10% panels in the Solar Twin",
        "Model extra capacity before spending: the simulator shows "
        "daily/monthly energy and ₹ impact of adding panels.",
        base["avg_daily_energy_kwh"] * 0.10,
        "High (capex)", "High",
        "Linear scaling assumption; check inverter capacity and "
        "roof/land space first.", link="/twin")
    recs.sort(key=lambda r: -(r["estimated_gain_inr_per_month"] or 0))
    for index, rec in enumerate(recs, start=1):
        rec["priority"] = index
    return {"ok": True, "recommendations": recs[:10],
            "note": "Ranked by estimated ₹/month gain. Every gain "
                    "is an estimate with its method stated — "
                    "verify on site before spending."}
