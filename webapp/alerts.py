"""Rule-based alerts from a user's VERIFIED readings only.

Every alert cites real numbers from the data. Keys are stable
(rule + subject, not values) so a dismissal persists across reloads
until the underlying subject changes.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import date, timedelta

from .insights import LABELS, _group_key

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def _num(row, field):
    value = row.get(field)
    if isinstance(value, (int, float)) and not isinstance(value, bool) \
            and math.isfinite(value):
        return float(value)
    return None


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or "x"


def _date(row):
    ts = row.get("timestamp")
    if not ts:
        return None
    match = _DATE_RE.match(str(ts))
    if not match:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def _alert(key, severity, title, detail, context=None):
    return {"key": key, "severity": severity, "title": title,
            "detail": detail, "context": context or {}}


def _metric(rows):
    if any(_num(r, "energy_kwh") is not None for r in rows):
        return "energy_kwh", "kWh"
    if any(_num(r, "power_w") is not None for r in rows):
        return "power_w", "W"
    return None, ""


def _underperforming(rows, alerts):
    field, unit = _metric(rows)
    if not field:
        return
    for kind in ("plant", "location"):
        groups: dict[str, list[float]] = defaultdict(list)
        for row in rows:
            key, value = _group_key(row, kind), _num(row, field)
            if key and value is not None:
                groups[key].append(value)
        groups = {k: v for k, v in groups.items() if len(v) >= 2}
        if len(groups) < 2:
            continue
        averages = {k: statistics.fmean(v) for k, v in groups.items()}
        fleet = statistics.fmean(averages.values())
        if fleet <= 0:
            return
        for name, avg in sorted(averages.items(), key=lambda kv: kv[1]):
            ratio = avg / fleet
            if ratio < 0.7:
                severity = "critical" if ratio < 0.5 else "warning"
                alerts.append(_alert(
                    f"underperforming-{kind}-{_slug(name)}", severity,
                    f"{name} is underperforming",
                    f"{name} averages {avg:,.2f} {unit} per reading, "
                    f"{(1 - ratio) * 100:.0f}% below the {kind} "
                    f"average of {fleet:,.2f} {unit} "
                    f"({len(groups[name])} reading(s)). Check for "
                    "shading, soiling, faults or sensor issues.",
                    {kind: name, "average": round(avg, 4),
                     "fleet_average": round(fleet, 4), "unit": unit}))
        return  # one grouping (plant preferred) is enough


def _efficiency_alerts(rows, alerts):
    eff = [(r, _num(r, "panel_efficiency_pct")) for r in rows]
    eff = [(r, v) for r, v in eff if v is not None]
    if not eff:
        return
    low = [(r, v) for r, v in eff if v < 10]
    if low:
        alerts.append(_alert(
            "low-efficiency", "warning", "Low panel efficiency readings",
            f"{len(low)} of {len(eff)} efficiency reading(s) are "
            f"below 10% (lowest {min(v for _, v in low):.1f}%, "
            f"overall average "
            f"{statistics.fmean([v for _, v in eff]):.1f}%). Low "
            "values can mean heavy cloud, shading, soiling or a "
            "sensor problem.",
            {"low_count": len(low), "total": len(eff)}))
    timed = sorted(((str(r["timestamp"]), v) for r, v in eff
                    if r.get("timestamp")), key=lambda t: t[0])
    if len(timed) >= 8:
        half = len(timed) // 2
        first = statistics.fmean(v for _, v in timed[:half])
        second = statistics.fmean(v for _, v in timed[half:])
        if first > 0 and second < 0.8 * first:
            alerts.append(_alert(
                "efficiency-drop", "warning", "Efficiency is dropping",
                f"Average panel efficiency fell from {first:.1f}% in "
                f"the earlier half of your readings to {second:.1f}% "
                f"in the later half "
                f"({(second - first) / first * 100:.0f}%). Compare "
                "irradiance/weather, then check panels for dust or "
                "degradation.",
                {"earlier_average": round(first, 3),
                 "later_average": round(second, 3)}))


def _outlier_alerts(rows, alerts):
    for field in ("power_w", "energy_kwh", "irradiance_w_m2"):
        pairs = [(r, _num(r, field)) for r in rows]
        pairs = [(r, v) for r, v in pairs if v is not None]
        if len(pairs) < 8:
            continue
        values = [v for _, v in pairs]
        mean, sd = statistics.fmean(values), statistics.pstdev(values)
        if not sd:
            continue
        outliers = [(r, v) for r, v in pairs if abs(v - mean) > 3 * sd]
        if outliers:
            examples = ", ".join(
                f"{v:,.2f}" + (f" ({r['timestamp']})"
                               if r.get("timestamp") else "")
                for r, v in outliers[:3])
            alerts.append(_alert(
                f"outliers-{field}", "warning",
                f"Unusual {LABELS[field]} readings",
                f"{len(outliers)} {LABELS[field]} reading(s) are over "
                f"3 standard deviations from the mean "
                f"({mean:,.2f}): {examples}. Verify these rows; if "
                "wrong, delete the import and re-import corrected "
                "data.",
                {"field": field, "count": len(outliers)}))


def _gap_alerts(rows, alerts):
    dates = sorted({d for d in (_date(r) for r in rows) if d})
    if len(dates) >= 3:
        gaps = []
        missing_total = 0
        for prev, nxt in zip(dates, dates[1:]):
            missing = (nxt - prev).days - 1
            if missing > 0:
                missing_total += missing
                gaps.append((prev + timedelta(days=1),
                             nxt - timedelta(days=1), missing))
        if gaps:
            shown = "; ".join(
                f"{start.isoformat()}" if start == end else
                f"{start.isoformat()} to {end.isoformat()}"
                for start, end, _ in gaps[:3])
            alerts.append(_alert(
                "missing-data-gaps",
                "warning" if missing_total >= 7 else "info",
                "Missing data days",
                f"No readings on {missing_total} day(s) between "
                f"{dates[0].isoformat()} and {dates[-1].isoformat()} "
                f"({shown}"
                + (f"; +{len(gaps) - 3} more gap(s)"
                   if len(gaps) > 3 else "")
                + "). Gaps can hide faults and skew averages.",
                {"missing_days": missing_total,
                 "from": dates[0].isoformat(),
                 "to": dates[-1].isoformat()}))
    # Plants/locations missing on the latest date.
    if dates:
        latest = dates[-1]
        for kind in ("plant", "location"):
            all_groups = {_group_key(r, kind) for r in rows}
            all_groups.discard(None)
            if len(all_groups) < 2:
                continue
            present_latest = {_group_key(r, kind) for r in rows
                              if _date(r) == latest}
            missing = sorted(all_groups - present_latest)
            if missing:
                alerts.append(_alert(
                    f"missing-on-latest-{kind}", "info",
                    f"Some {kind}s missing on the latest date",
                    f"No readings on {latest.isoformat()} for: "
                    + ", ".join(missing[:8])
                    + (f" (+{len(missing) - 8} more)"
                       if len(missing) > 8 else "")
                    + ". Check whether those "
                    f"{kind}s reported that day.",
                    {"date": latest.isoformat(), "missing": missing[:20]}))
            break


def _duplicate_alerts(rows, alerts):
    keys = []
    for row in rows:
        ts = row.get("timestamp")
        if not ts:
            continue
        group = _group_key(row, "plant") or _group_key(row, "location")
        if group:
            keys.append((str(ts), group))
        else:
            keys.append((str(ts), _num(row, "energy_kwh"),
                         _num(row, "power_w"),
                         _num(row, "irradiance_w_m2")))
    dupes = {k: c for k, c in Counter(keys).items() if c > 1}
    if dupes:
        examples = ", ".join(str(k[0]) for k in list(dupes)[:3])
        alerts.append(_alert(
            "duplicate-readings", "warning", "Possible duplicate readings",
            f"{len(dupes)} timestamp/group combination(s) appear "
            f"more than once (e.g. {examples}). This can happen if "
            "the same file was imported twice; duplicates inflate "
            "totals.",
            {"duplicate_groups": len(dupes)}))


def build_alerts(rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    alerts: list[dict] = []
    _underperforming(rows, alerts)
    _efficiency_alerts(rows, alerts)
    _outlier_alerts(rows, alerts)
    _gap_alerts(rows, alerts)
    _duplicate_alerts(rows, alerts)
    alerts.sort(key=lambda a: (SEVERITY_ORDER[a["severity"]],
                               a["title"]))
    return alerts


def summarise_alerts(alerts: list[dict]) -> str:
    if not alerts:
        return ("No alerts: no underperforming plants, efficiency "
                "problems, outliers, data gaps or duplicates were "
                "found in your verified data.")
    counts = Counter(a["severity"] for a in alerts)
    parts = [f"You have {len(alerts)} active alert(s) "
             f"({counts.get('critical', 0)} critical, "
             f"{counts.get('warning', 0)} warning, "
             f"{counts.get('info', 0)} info):"]
    parts += [f"• [{a['severity']}] {a['title']}: {a['detail']}"
              for a in alerts[:6]]
    if len(alerts) > 6:
        parts.append(f"…and {len(alerts) - 6} more in the Alerts "
                     "section of your dashboard.")
    return "\n".join(parts)
