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


def _group_key(row):
    extra = row.get("extra") or {}
    for key in ("Location", "location", "Plant_ID", "plant_id", "Plant",
                "plant", "Site", "site"):
        if extra.get(key) not in (None, ""):
            return str(extra[key])
    return None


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


HELP_TOPICS = [
    (("upload", "import", "format", "file", "csv", "xlsx", "pdf"),
     "Use Import on the dashboard: choose or drop a file (CSV, XLSX, "
     "XLS, JSON, XML, Parquet, TXT, TSV, Markdown, PDF, DOCX or an "
     "image). You review the extracted rows first — nothing is saved "
     "until you tick the confirmation box and click Confirm import."),
    (("otp", "code", "verify", "verification", "email"),
     "Registration sends a 6-digit code to your email. It expires in "
     "10 minutes; check Spam/Promotions if you cannot see it, and use "
     "Resend (once a minute) if needed."),
    (("delete", "erase", "remove"),
     "In Import history, each import has a Delete button that removes "
     "that import and its readings. 'Delete all my data' at the bottom "
     "of the dashboard erases every import and reading in your "
     "account. Deletion cannot be undone."),
    (("download", "export", "save as"),
     "After uploading, the preview has download buttons (CSV, TSV, "
     "JSON, XML, Markdown, TXT, XLSX, PDF). Imported data can also be "
     "downloaded from Import history in the same formats."),
    (("photo", "picture", "image", "panel photo", "ocr"),
     "A panel photograph alone is not electrical performance data, so "
     "photos are kept for reference and never enter analytics. "
     "Documents/images containing readable measurements must be "
     "reviewed and confirmed by you before import."),
    (("password", "forgot", "reset", "login", "log in"),
     "Use Forgot password on the login page to reset by email OTP, or "
     "change your password on your Profile page with your current "
     "password."),
    (("slow", "large", "big", "time", "stuck"),
     "Large files: the preview shows the first 100 rows for editing "
     "but Confirm import saves ALL rows from the server copy, using a "
     "fast bulk insert. Free hosting can also take ~50 seconds to "
     "wake after inactivity — that first load is the host, not your "
     "data."),
    (("privacy", "who can see", "my data", "safe"),
     "Only you can see your imports, readings and analytics — every "
     "request is checked against your signed-in account. Passwords "
     "are hashed and OTP codes are never shown by the site."),
    (("analytics", "chart", "insight", "ai", "prediction"),
     "Analytics and Smart Insights use only your verified imported "
     "readings. Missing values stay missing; no numbers are invented."),
]


def answer_help(question: str) -> str:
    q = (question or "").lower()
    best, best_score = None, 0
    for keywords, answer in HELP_TOPICS:
        score = sum(1 for k in keywords if k in q)
        if score > best_score:
            best, best_score = answer, score
    if best:
        return best
    return ("I can help with importing files, OTP codes, downloading or "
            "deleting data, passwords, privacy and analytics. Try "
            "asking e.g. 'how do I delete an import?' or see the "
            "FAQs page.")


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
