"""AI Assistant / Smart Insights.

Built-in insights are computed ONLY from the signed-in user's verified
imported readings — missing values are reported as missing, never
invented. A keyword help box answers common site questions with no API
key. Optionally, if OPENAI_API_KEY or GEMINI_API_KEY is configured, an
LLM may rephrase the *aggregate statistics only* (no raw rows, no other
users' data); any failure falls back silently to the built-in text.
"""
from __future__ import annotations

import json
import math
import statistics
import urllib.request
from collections import Counter, defaultdict

NUMERIC = ["irradiance_w_m2", "temperature_c", "humidity_pct",
           "wind_speed_ms", "voltage_v", "current_a", "power_w",
           "energy_kwh", "panel_efficiency_pct", "cloud_cover_pct"]
LABELS = {
    "irradiance_w_m2": "irradiance (W/m²)", "temperature_c": "temperature (°C)",
    "humidity_pct": "humidity (%)", "wind_speed_ms": "wind speed (m/s)",
    "voltage_v": "voltage (V)", "current_a": "current (A)",
    "power_w": "power (W)", "energy_kwh": "energy (kWh)",
    "panel_efficiency_pct": "panel efficiency (%)",
    "cloud_cover_pct": "cloud cover (%)",
}


def _vals(rows, field):
    return [float(r[field]) for r in rows
            if isinstance(r.get(field), (int, float))
            and not isinstance(r.get(field), bool)]


def _extra_value(row, names):
    extra = row.get("extra") or {}
    lowered = {str(k).lower().replace("_", " ").strip(): v
               for k, v in extra.items()}
    for name in names:
        value = lowered.get(name)
        if value not in (None, ""):
            return value
    return None


def _group_key(row, kind=None):
    if kind == "plant":
        value = _extra_value(row, ("plant id", "plant", "plant name"))
    elif kind == "location":
        value = _extra_value(row, ("location", "site", "city"))
    else:
        value = _extra_value(
            row, ("location", "site", "city", "plant id", "plant"))
    return str(value) if value not in (None, "") else None


def build_insights(rows: list[dict]) -> dict:
    """rows: readings dicts with numeric fields + optional 'extra' dict."""
    insights: list[dict] = []
    warnings: list[str] = []
    n = len(rows)
    if not n:
        return {
            "row_count": 0,
            "insights": [{
                "title": "No data yet",
                "body": "Import a file and confirm it, then Smart "
                        "Insights will analyse your verified readings "
                        "here. Nothing is invented — insights come only "
                        "from data you imported."}],
            "warnings": [], "source": "built-in",
        }

    power = _vals(rows, "power_w")
    energy = _vals(rows, "energy_kwh")
    irr = _vals(rows, "irradiance_w_m2")

    if power:
        peak_row = max((r for r in rows
                        if isinstance(r.get("power_w"), (int, float))),
                       key=lambda r: r["power_w"])
        where = _group_key(peak_row)
        insights.append({
            "title": "Peak power",
            "body": f"Highest recorded power is {max(power):,.1f} W"
                    + (f" at {where}" if where else "")
                    + (f" ({peak_row['timestamp']})"
                       if peak_row.get("timestamp") else "")
                    + f". Average power across {len(power)} reading(s) "
                      f"is {statistics.fmean(power):,.1f} W."})
    if energy:
        insights.append({
            "title": "Total recorded energy",
            "body": f"Your verified readings sum to "
                    f"{sum(energy):,.3f} kWh of recorded energy "
                    f"({len(energy)} reading(s) with energy values)."})
    if irr and power:
        pairs = [(float(r["irradiance_w_m2"]), float(r["power_w"]))
                 for r in rows
                 if isinstance(r.get("irradiance_w_m2"), (int, float))
                 and isinstance(r.get("power_w"), (int, float))]
        if len(pairs) >= 3:
            mx = statistics.fmean(p[0] for p in pairs)
            my = statistics.fmean(p[1] for p in pairs)
            den = math.sqrt(sum((x - mx) ** 2 for x, _ in pairs)
                            * sum((y - my) ** 2 for _, y in pairs))
            if den:
                corr = sum((x - mx) * (y - my) for x, y in pairs) / den
                strength = ("strong" if abs(corr) >= 0.7 else
                            "moderate" if abs(corr) >= 0.4 else "weak")
                insights.append({
                    "title": "Sunlight vs power",
                    "body": f"Irradiance and power have a {strength} "
                            f"relationship in your data "
                            f"(correlation {corr:.2f} over "
                            f"{len(pairs)} paired readings)."})

    # Best / worst location or plant by average power (or energy).
    metric = "power_w" if power else ("energy_kwh" if energy else None)
    if metric:
        groups: dict[str, list[float]] = defaultdict(list)
        for r in rows:
            key = _group_key(r)
            if key and isinstance(r.get(metric), (int, float)):
                groups[key].append(float(r[metric]))
        ranked = sorted(((statistics.fmean(v), k, len(v))
                         for k, v in groups.items() if len(v) >= 2),
                        reverse=True)
        if len(ranked) >= 2:
            unit = "W" if metric == "power_w" else "kWh"
            insights.append({
                "title": "Best and lowest performer",
                "body": f"By average {LABELS[metric]}: best is "
                        f"{ranked[0][1]} ({ranked[0][0]:,.1f} {unit}, "
                        f"{ranked[0][2]} readings); lowest is "
                        f"{ranked[-1][1]} ({ranked[-1][0]:,.1f} {unit}, "
                        f"{ranked[-1][2]} readings). Check the lowest "
                        "site for shading, soiling or sensor issues."})

    # Trend: first half vs second half average power by time order.
    timed = [r for r in rows if r.get("timestamp")
             and isinstance(r.get("power_w"), (int, float))]
    timed.sort(key=lambda r: str(r["timestamp"]))
    if len(timed) >= 8:
        half = len(timed) // 2
        first = statistics.fmean(r["power_w"] for r in timed[:half])
        second = statistics.fmean(r["power_w"] for r in timed[half:])
        if first:
            change = (second - first) / first * 100
            direction = "up" if change > 1 else "down" if change < -1 \
                else "roughly flat"
            insights.append({
                "title": "Trend over time",
                "body": f"Average power is {direction}: "
                        f"{first:,.1f} W in the earlier half of your "
                        f"readings vs {second:,.1f} W in the later half "
                        f"({change:+.1f}%). Weather differences can "
                        "explain this; compare irradiance before "
                        "concluding performance changed."})

    # Anomalies: power z-score outliers.
    if len(power) >= 8:
        mean, sd = statistics.fmean(power), statistics.pstdev(power)
        if sd:
            outliers = [r for r in rows
                        if isinstance(r.get("power_w"), (int, float))
                        and abs(r["power_w"] - mean) > 3 * sd]
            if outliers:
                examples = ", ".join(
                    f"{r['power_w']:,.0f} W"
                    + (f" ({r['timestamp']})" if r.get("timestamp")
                       else "") for r in outliers[:3])
                warnings.append(
                    f"{len(outliers)} power reading(s) look like "
                    f"outliers (over 3 standard deviations from the "
                    f"mean): {examples}. Verify these rows; delete the "
                    "import and re-import corrected data if needed.")

    # Data-quality: missing coverage per field present at least once.
    for field in NUMERIC:
        present = len(_vals(rows, field))
        if 0 < present < n:
            warnings.append(
                f"{LABELS[field]} is missing in {n - present} of {n} "
                "rows. Missing values are left blank, never guessed.")
    no_ts = sum(1 for r in rows if not r.get("timestamp"))
    if no_ts:
        warnings.append(f"{no_ts} of {n} rows have no timestamp, so "
                        "they cannot appear in time trends.")
    stamps = [str(r["timestamp"]) for r in rows if r.get("timestamp")]
    dupes = [s for s, c in Counter(stamps).items() if c > 1]
    if dupes:
        warnings.append(
            f"{len(dupes)} timestamp(s) appear more than once — this "
            "is normal for multiple plants, but check for accidental "
            "duplicate imports.")

    if not insights:
        insights.append({
            "title": "Data imported",
            "body": f"You have {n} verified reading(s), but no power "
                    "or energy values yet, so performance insights "
                    "need those columns in a future import."})
    return {"row_count": n, "insights": insights,
            "warnings": warnings[:8], "source": "built-in"}


SUGGESTED_QUESTIONS = [
    "Summarize my data",
    "How much energy have I generated?",
    "Which plant is best?",
    "Any alerts for my data?",
    "Predict my energy generation",
    "What is my panel health score?",
    "How much CO2 have I avoided?",
    "What should I improve first?",
]


def _innovate_answer(lowered: str, rows: list[dict]) -> str | None:
    """Answers about the innovative features, from verified rows."""
    from . import innovate
    if any(w in lowered for w in ("health score", "panel health",
                                  "health of")):
        result = innovate.health_scores(rows)
        if not result["ok"]:
            return result["message"]
        parts = [f"{g['name']}: {g['score']:g}/100 "
                 f"(grade {g['grade']})" for g in result["groups"][:5]]
        worst = result["groups"][-1]
        return ("Panel health scores — " + "; ".join(parts) + ". "
                f"Lowest is {worst['name']}: "
                + " ".join(worst["actions"])
                + " See the Panel Health section for reasons. "
                  "Scores are heuristic, not a certified inspection.")
    if any(w in lowered for w in ("co2", "carbon", "money saved",
                                  "saved money", "trees", "impact",
                                  "rupees", "₹")):
        result = innovate.impact(rows)
        if not result["ok"]:
            return result["message"]
        return (f"From your verified {result['total_energy_kwh']:g} "
                f"kWh: about {result['co2_avoided_kg']:g} kg CO₂ "
                f"avoided (≈{result['trees_equivalent']:g} trees for "
                f"a year) and roughly "
                f"₹{result['money_saved_inr']:g} saved at the "
                "default tariff. Open the Carbon & Money section to "
                "adjust the tariff/CO₂ assumptions.")
    if any(w in lowered for w in ("recommend", "improve first",
                                  "what should i do", "suggestion",
                                  "optimise", "optimize")):
        result = innovate.recommendations(rows)
        if not result["ok"]:
            return result["message"]
        top = result["recommendations"][:3]
        lines = [f"{r['priority']}. {r['title']} — {r['detail']}"
                 for r in top]
        return ("Top recommendations from your verified data: "
                + " ".join(lines)
                + " Gains are estimates; see Smart Recommendations "
                  "for methods.")
    if any(w in lowered for w in ("leaderboard", "ranking",
                                  "weekly champion", "streak",
                                  "medal", "badge")):
        result = innovate.leaderboard(rows)
        if not result["ok"]:
            return result["message"]
        top = result["entries"][:3]
        parts = [f"{e['medal'] or '#' + str(e['rank'])} {e['name']}"
                 for e in top]
        answer = "Leaderboard: " + ", ".join(parts) + "."
        if result["weekly_champion"]:
            champ = result["weekly_champion"]
            answer += (f" Weekly champion is {champ['name']} with "
                       f"{champ['week_energy_kwh']:g} kWh "
                       f"({champ['period']}).")
        return answer
    if any(w in lowered for w in ("simulator", "what if", "what-if",
                                  "solar twin", "add panels",
                                  "more panels", "cleaning help")):
        base = innovate.baseline(rows)
        if base["avg_daily_energy_kwh"]:
            return (f"Open the Solar Twin simulator: your verified "
                    f"baseline is {base['avg_daily_energy_kwh']:g} "
                    "kWh/day. Drag sliders for extra panels, tilt, "
                    "dust, cloud and temperature to see estimated "
                    "daily/monthly energy and ₹ change, with the "
                    "formulas shown.")
        return ("Open the Solar Twin simulator on your dashboard. "
                "Import verified energy data for a real baseline, "
                "or type a manual kWh/day baseline to explore "
                "what-if scenarios.")
    if any(w in lowered for w in ("map", "where are my plants",
                                  "plant locations")):
        result = innovate.map_data(rows)
        names = [m["name"] for m in result["markers"]]
        if names:
            return ("Your plants on the map: " + ", ".join(names)
                    + ". Open the Plant Map section — marker colours "
                      "compare each plant with your fleet median.")
        return ("Import data with a Location column (e.g. Bhopal, "
                "Chennai, Lucknow) and your plants will appear on "
                "the Plant Map.")
    if any(w in lowered for w in ("photo", "picture of", "dust on")):
        return ("Use Panel Photo Analysis on your dashboard: upload "
                "a panel photo for a visual dust/shading estimate. "
                "It is not electrical data and cannot confirm "
                "generation or faults — your photo is analysed in "
                "memory and not stored.")
    if any(w in lowered for w in ("voice", "speak", "talk to you",
                                  "microphone")):
        return ("Tap the 🎙️ Voice button next to Ask, allow "
                "microphone access, and speak your question. Use "
                "the 🔊 toggle to hear answers spoken. Works best "
                "in Chrome.")
    if any(w in lowered for w in ("install", "app on my phone",
                                  "home screen", "pwa")):
        return ("SolarPulse can be installed as an app: use the "
                "Install button in the footer (or your browser "
                "menu → Add to Home screen). It then opens "
                "full-screen with an offline fallback page.")
    if any(w in lowered for w in ("weather", "forecast")):
        return ("Open the Weather Forecast section: it fetches "
                "tomorrow's Open-Meteo forecast for your plant "
                "cities and feeds it into your ML model for a "
                "generation estimate with an uncertainty range.")
    return None

_DOMAIN_TOPICS = [
    (("irradiance", "ghi", "w/m"),
     "Solar irradiance is the sunlight power landing on a surface, "
     "measured in watts per square metre (W/m²). Around 1,000 W/m² is "
     "strong midday sun. Higher irradiance generally means more power "
     "from the same panels, all else equal."),
    (("efficiency",),
     "Panel efficiency is the share of incoming sunlight a panel "
     "converts to electricity, as a percentage. Typical modern panels "
     "are roughly 18-23%. Heat, dust, shading and ageing lower the "
     "real-world efficiency."),
    (("kwh", "kw", "kilowatt"),
     "kW (kilowatt) is power right now; kWh (kilowatt-hour) is energy "
     "over time. Generating 2 kW for 3 hours produces 6 kWh. Your "
     "electricity bill and 'Generated' columns are in kWh."),
    (("photo", "picture", "image", "ocr"),
     "A panel photograph alone is not electrical performance data: it "
     "cannot tell actual generation, so photos never enter analytics. "
     "Documents/images with readable measurements can be imported "
     "only after you review and confirm the extracted values."),
    (("temperature", "heat", "hot"),
     "Solar panels lose a little efficiency as they get hotter, so a "
     "bright but very hot day can produce slightly less than a bright "
     "cool day. That is why temperature is recorded alongside "
     "irradiance."),
    (("cloud", "weather", "rain"),
     "Cloud cover reduces irradiance and therefore output. Comparing "
     "irradiance with power helps separate weather effects from real "
     "panel problems like shading or soiling."),
]

_SITE_TOPICS = [
    (("solar check", "not solar", "blocked", "verify", "verified",
      "verification"),
     "Every upload is checked first: ☀️ Solar data detected proceeds, "
     "⚠️ Possibly solar needs you to tick 'I confirm this is solar "
     "data', and ❌ Not solar data is blocked from analytics. Then "
     "you review the extracted preview, tick the confirmation box "
     "(✅ Verified by you) and click Confirm import. Nothing is "
     "saved before that."),
    (("clear", "remove file", "chosen file", "wrong file"),
     "Use ✕ Remove next to the chosen file, or ✕ Clear / remove file "
     "under the preview. That discards the preview completely so you "
     "can choose another file; imported data is not affected."),
    (("upload", "import", "format", "file", "csv", "xlsx", "pdf",
      "docx", "add data"),
     "Use Import on the dashboard: choose or drop a file (CSV, XLSX, "
     "XLS, JSON, XML, Parquet, TXT, TSV, Markdown, PDF, DOCX or an "
     "image), click Analyse file, review the solar check and "
     "extracted preview, tick the confirmation box, then Confirm "
     "import. For large files the preview shows 100 rows but all "
     "rows are imported."),
    (("otp", "code", "email code"),
     "Registration and password reset email a 6-digit code that "
     "expires in 10 minutes. Check Spam/Promotions, and use Resend "
     "(once a minute) if needed. The site never shows your code."),
    (("delete", "erase", "remove data", "remove import",
      "delete an import", "delete import", "delete data"),
     "In Import history, each import has a Delete button that removes "
     "that import and its readings. 'Delete all my imported data' "
     "erases every import and reading in your account (type DELETE "
     "to confirm). Deletion cannot be undone."),
    (("report",),
     "In Analytics, 'Download report' creates a professional "
     "report from your verified data as PDF, Excel (Summary, "
     "Daily, Plants, Alerts and Readings sheets) or CSV summary — "
     "KPIs, best/lowest plant, insights and alerts included."),
    (("chart", "graph", "plot"),
     "Analytics shows charts from your verified data: energy over "
     "time, plant/location comparison, irradiance vs output "
     "scatter with a trend line, and panel efficiency. Each chart "
     "has a data table underneath for exact values."),
    (("download", "export", "save as"),
     "The extraction preview, each import in Import history, and "
     "'Download all my verified data' in Analytics offer CSV, TSV, "
     "JSON, XML, Markdown, TXT, XLSX and PDF downloads, private to "
     "your account."),
    (("password", "forgot", "reset", "login", "log in", "profile",
      "change name"),
     "Use Forgot password on the login page to reset by email OTP. "
     "Signed in, your Profile page (click your name in the menu) "
     "lets you edit your display name and change your password."),
    (("slow", "large", "big", "stuck", "loading"),
     "Previews show the first 100 rows and Confirm import bulk-saves "
     "all rows, so large files stay fast. Free hosting can take "
     "~50 seconds to wake after inactivity — that first load is the "
     "host, not your data."),
    (("privacy", "who can see", "safe", "secure"),
     "Only you can see your imports, readings, downloads and "
     "insights — every request is checked against your signed-in "
     "account. Passwords and OTP codes are stored hashed."),
]


def _fmt(value, unit=""):
    return f"{value:,.2f}".rstrip("0").rstrip(".") + (f" {unit}" if unit else "")


def _field_stats(rows, field):
    vals = _vals(rows, field)
    if not vals:
        return None
    return {"count": len(vals), "total": sum(vals),
            "mean": statistics.fmean(vals), "min": min(vals),
            "max": max(vals)}


def _ranked_groups(rows, kind, metric):
    groups: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        key = _group_key(r, kind)
        if key and isinstance(r.get(metric), (int, float)):
            groups[key].append(float(r[metric]))
    return sorted(
        ((statistics.fmean(v), sum(v), k, len(v))
         for k, v in groups.items()),
        reverse=True)


def _data_answer(question: str, rows: list[dict]) -> str | None:
    q = question.lower()
    n = len(rows)
    energy = _field_stats(rows, "energy_kwh")
    power = _field_stats(rows, "power_w")
    metric = "energy_kwh" if energy else ("power_w" if power else None)
    unit = "kWh" if metric == "energy_kwh" else "W"

    def no_data(what="that"):
        return (f"I can't answer {what} yet because no verified data "
                "is imported in your account. Import a solar file "
                "above, confirm it, then ask me again — I only use "
                "your own verified readings and never invent numbers.")

    wants = lambda *words: any(w in q for w in words)  # noqa: E731

    if wants("anomal", "outlier", "unusual", "wrong", "problem",
             "issue", "error in"):
        if not n:
            return no_data("about anomalies")
        found = []
        for field in ("power_w", "energy_kwh", "irradiance_w_m2"):
            vals = _vals(rows, field)
            if len(vals) >= 8:
                mean, sd = statistics.fmean(vals), statistics.pstdev(vals)
                if sd:
                    out = [r for r in rows
                           if isinstance(r.get(field), (int, float))
                           and abs(r[field] - mean) > 3 * sd]
                    if out:
                        found.append(
                            f"{len(out)} {LABELS[field]} reading(s) "
                            f"over 3 standard deviations from the mean "
                            f"({_fmt(mean)}), e.g. "
                            + ", ".join(
                                _fmt(float(r[field]))
                                + (f" ({r['timestamp']})"
                                   if r.get("timestamp") else "")
                                for r in out[:3]))
        missing = [f"{LABELS[f]} missing in {n - len(_vals(rows, f))} "
                   f"of {n} rows" for f in NUMERIC
                   if 0 < len(_vals(rows, f)) < n]
        parts = found or ["No statistical outliers (over 3 standard "
                          "deviations) found in your verified data."]
        if missing:
            parts.append("Data quality: " + "; ".join(missing[:4])
                         + ". Missing values are left blank, never "
                           "guessed.")
        return " ".join(parts)

    if wants("best", "worst", "lowest", "top", "compare", "ranking",
             "which plant", "which location", "which site", "which city"):
        if not n:
            return no_data("which is best")
        if not metric:
            return ("Your imported data has no energy or power values "
                    "yet, so I cannot rank plants/locations. Import "
                    "data with a Generated (kWh) or Power column.")
        kind = "plant" if "plant" in q else (
            "location" if wants("location", "site", "city") else None)
        kinds = [kind] if kind else ["location", "plant"]
        for k in kinds:
            ranked = _ranked_groups(rows, k, metric)
            if len(ranked) >= 2:
                lines = [f"By average {LABELS[metric]} per {k}:"]
                for mean, total, name, count in ranked[:10]:
                    lines.append(
                        f"• {name}: average {_fmt(mean, unit)}, "
                        f"total {_fmt(total, unit)} "
                        f"({count} reading(s))")
                lines.append(
                    f"Best is {ranked[0][2]}; lowest is "
                    f"{ranked[-1][2]}. Check the lowest for shading, "
                    "soiling or sensor issues.")
                return "\n".join(lines)
        return ("Your data does not include plant/location labels with "
                f"{LABELS[metric]} values, so I cannot rank them. "
                "Columns like Plant ID or Location enable this.")

    if wants("trend", "increasing", "decreasing", "over time",
             "improving", "declining"):
        if not n:
            return no_data("about trends")
        field = "power_w" if power else "energy_kwh"
        timed = sorted(
            (r for r in rows if r.get("timestamp")
             and isinstance(r.get(field), (int, float))),
            key=lambda r: str(r["timestamp"]))
        if len(timed) < 4:
            return ("Not enough timestamped "
                    f"{LABELS[field]} readings to judge a trend "
                    f"({len(timed)} found).")
        half = len(timed) // 2
        first = statistics.fmean(r[field] for r in timed[:half])
        second = statistics.fmean(r[field] for r in timed[half:])
        change = (second - first) / first * 100 if first else 0.0
        direction = ("up" if change > 1 else "down" if change < -1
                     else "roughly flat")
        return (f"Average {LABELS[field]} is {direction}: "
                f"{_fmt(first, unit)} in the earlier half "
                f"({timed[0]['timestamp']} onwards) vs "
                f"{_fmt(second, unit)} in the later half "
                f"({change:+.1f}%). Weather differences can explain "
                "this — compare irradiance before concluding "
                "performance changed.")

    if wants("how much energy", "total energy", "energy generated",
             "generated", "generation", "how much have"):
        if not n:
            return no_data("how much energy")
        if not energy:
            return ("Your verified data has no energy (kWh) values "
                    "yet. Import data with a Generated/Energy column "
                    "and I will total it exactly.")
        return (f"Your verified readings total "
                f"{_fmt(energy['total'], 'kWh')} of recorded energy "
                f"across {energy['count']} reading(s) "
                f"(average {_fmt(energy['mean'], 'kWh')} per reading, "
                f"highest single reading {_fmt(energy['max'], 'kWh')}).")

    if wants("peak", "maximum", "highest", "max power"):
        if not n:
            return no_data("about peak values")
        parts = []
        if power:
            parts.append(f"Peak power {_fmt(power['max'], 'W')} "
                         f"(average {_fmt(power['mean'], 'W')})")
        if energy:
            parts.append(f"highest energy reading "
                         f"{_fmt(energy['max'], 'kWh')}")
        irr = _field_stats(rows, "irradiance_w_m2")
        if irr:
            parts.append(f"peak irradiance {_fmt(irr['max'], 'W/m²')}")
        return ("; ".join(parts) + f", from {n} verified reading(s)."
                if parts else
                "No power, energy or irradiance values in your data yet.")

    if wants("average", "mean", "typical"):
        if not n:
            return no_data("about averages")
        parts = []
        for field in NUMERIC:
            stats = _field_stats(rows, field)
            if stats:
                parts.append(f"{LABELS[field]} average "
                             f"{_fmt(stats['mean'])} "
                             f"(min {_fmt(stats['min'])}, "
                             f"max {_fmt(stats['max'])}, "
                             f"{stats['count']} values)")
        return ("; ".join(parts) + "." if parts else
                "No numeric measurements in your verified data yet.")

    if wants("summar", "overview", "insights", "analyse my",
             "analyze my", "report on my", "tell me about my data"):
        if not n:
            return no_data("a summary")
        result = build_insights(rows)
        lines = [f"You have {n} verified reading(s)."]
        lines += [f"• {i['title']}: {i['body']}"
                  for i in result["insights"]]
        lines += [f"⚠️ {w}" for w in result["warnings"][:3]]
        return "\n".join(lines)

    if wants("how many", "count", "rows", "readings", "date range",
             "which dates"):
        if not n:
            return no_data("about your readings")
        stamps = sorted(str(r["timestamp"]) for r in rows
                        if r.get("timestamp"))
        span = (f" Timestamps run from {stamps[0]} to {stamps[-1]}."
                if stamps else " No timestamps are recorded.")
        return f"You have {n} verified reading(s) imported.{span}"

    if wants("correlation", "relationship", "sunlight vs",
             "irradiance and power"):
        pairs = [(float(r["irradiance_w_m2"]), float(r["power_w"]))
                 for r in rows
                 if isinstance(r.get("irradiance_w_m2"), (int, float))
                 and isinstance(r.get("power_w"), (int, float))]
        if len(pairs) < 3:
            return ("I need at least 3 readings with both irradiance "
                    "and power to measure their relationship; your "
                    f"data has {len(pairs)}.")
        mx = statistics.fmean(p[0] for p in pairs)
        my = statistics.fmean(p[1] for p in pairs)
        den = math.sqrt(sum((x - mx) ** 2 for x, _ in pairs)
                        * sum((y - my) ** 2 for _, y in pairs))
        if not den:
            return "Irradiance or power never varies in your data, so no correlation can be measured."
        corr = sum((x - mx) * (y - my) for x, y in pairs) / den
        strength = ("strong" if abs(corr) >= 0.7 else
                    "moderate" if abs(corr) >= 0.4 else "weak")
        return (f"Irradiance and power have a {strength} relationship "
                f"in your data (correlation {corr:.2f} over "
                f"{len(pairs)} paired readings).")
    return None


def answer_question(question: str, rows: list[dict] | None = None,
                    model: dict | None = None,
                    alerts: list[dict] | None = None) -> dict:
    """Answer a help/data/domain question. Honest about its source:
    built-in engine over the user's verified rows unless an LLM key
    is configured by the caller (see routes). ``model``/``alerts``
    are precomputed by the caller from the same verified rows."""
    q = (question or "").strip()
    lowered = q.lower()
    rows = rows or []
    # Innovative-feature questions (health / impact / recommendations /
    # leaderboard / simulator / map / photo / voice / install).
    innovate_answer = _innovate_answer(lowered, rows)
    if innovate_answer is not None:
        return {"answer": innovate_answer, "source": "built-in",
                "suggestions": SUGGESTED_QUESTIONS}
    if any(w in lowered for w in ("alert", "warning for my",
                                  "problems with my plant",
                                  "underperform")):
        if alerts is None:
            answer = ("Open the Alerts section on your dashboard — "
                      "it checks your verified data for "
                      "underperforming plants, efficiency problems, "
                      "outliers, missing days and duplicates.")
        elif not rows:
            answer = ("No alerts yet because no verified data is "
                      "imported. Import solar data and the Alerts "
                      "section will check it automatically.")
        else:
            from .alerts import summarise_alerts
            answer = summarise_alerts(alerts)
        return {"answer": answer, "source": "built-in",
                "suggestions": SUGGESTED_QUESTIONS}
    if any(w in lowered for w in ("predict", "forecast", "tomorrow",
                                  "next day", "machine learning",
                                  " ml ", "model accuracy")):
        if model is None or not model.get("ok"):
            answer = (model or {}).get(
                "message",
                "Use the Prediction section on your dashboard: it "
                "trains a regression on your verified readings and "
                "estimates output for conditions you enter.")
            if model is not None and not model.get("ok"):
                answer = ("I can't predict yet. " + answer)
        else:
            features = ", ".join(f["label"].lower()
                                 for f in model["features"])
            answer = (
                f"Your prediction model estimates "
                f"{model['target_label'].lower()} ({model['unit']}) "
                f"from {features}, trained on "
                f"{model['rows_used']} verified rows. Held-out "
                f"accuracy: R² {model['test']['r2']}, average error "
                f"{model['test']['mae']} {model['unit']}. "
                f"Formula: {model['formula']}.")
            scenario = model.get("scenario")
            if scenario:
                answer += (
                    f" {scenario['label']}: "
                    f"{scenario['prediction']} {scenario['unit']}. "
                    f"{scenario['basis']} Enter your own expected "
                    "conditions in the Prediction section for a "
                    "custom estimate.")
        return {"answer": answer, "source": "built-in",
                "suggestions": SUGGESTED_QUESTIONS}
    # Domain definitions first when clearly definitional.
    if lowered.startswith(("what is", "what's", "define", "meaning",
                           "explain", "why")):
        for keywords, answer in _DOMAIN_TOPICS:
            if any(k in lowered for k in keywords):
                return {"answer": answer, "source": "built-in",
                        "suggestions": SUGGESTED_QUESTIONS}
    if "report" in lowered and "my data" not in lowered \
            and "summar" not in lowered:
        for keywords, answer in _SITE_TOPICS:
            if "report" in keywords:
                return {"answer": answer, "source": "built-in",
                        "suggestions": SUGGESTED_QUESTIONS}
    data_answer = _data_answer(q, rows)
    if data_answer is not None:
        return {"answer": data_answer, "source": "built-in",
                "suggestions": SUGGESTED_QUESTIONS}
    best, best_score = None, 0
    for keywords, answer in _SITE_TOPICS + _DOMAIN_TOPICS:
        score = sum(len(k) for k in keywords if k in lowered)
        if score > best_score:
            best, best_score = answer, score
    if best:
        return {"answer": best, "source": "built-in",
                "suggestions": SUGGESTED_QUESTIONS}
    if wants_greeting(lowered):
        return {"answer": "Hello! Ask me about your solar data "
                          "(e.g. 'which plant is best?'), solar "
                          "basics ('what is irradiance?') or using "
                          "SolarPulse ('how do I download my data?').",
                "source": "built-in",
                "suggestions": SUGGESTED_QUESTIONS}
    return {"answer": "I can answer questions about your verified "
                      "solar data, solar basics, and using "
                      "SolarPulse. Try one of the suggested "
                      "questions below, or see the FAQs page.",
            "source": "built-in", "suggestions": SUGGESTED_QUESTIONS}


def wants_greeting(q: str) -> bool:
    return q.strip(" !.") in ("hi", "hello", "hey", "namaste")


def answer_help(question: str) -> str:
    return answer_question(question, [])["answer"]


def maybe_llm_summary(aggregate: dict, openai_key: str = "",
                      gemini_key: str = "", timeout: float = 8.0):
    """Optional: ask an LLM to summarise AGGREGATE stats only.

    Returns text or None (caller falls back to built-in insights).
    Never sends raw rows or personal data.
    """
    prompt = ("Summarise these aggregate solar-data statistics in 3-4 "
              "plain sentences for the data owner. Do not invent any "
              "numbers beyond those given:\n"
              + json.dumps(aggregate, default=str)[:3000])
    try:
        if openai_key:
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=json.dumps({
                    "model": "gpt-4o-mini",
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 300}).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {openai_key}"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
            return data["choices"][0]["message"]["content"].strip()
        if gemini_key:
            req = urllib.request.Request(
                "https://generativelanguage.googleapis.com/v1beta/"
                "models/gemini-1.5-flash:generateContent",
                data=json.dumps({"contents": [
                    {"parts": [{"text": prompt}]}]}).encode(),
                headers={"Content-Type": "application/json",
                         "x-goog-api-key": gemini_key})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
            return (data["candidates"][0]["content"]["parts"][0]
                    ["text"].strip())
    except Exception:
        return None
    return None
