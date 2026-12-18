"""Professional reports (PDF / XLSX / CSV summary) from VERIFIED data.

Built only from the signed-in user's readings, insights and alerts.
Missing values stay blank — never invented.
"""
from __future__ import annotations

import csv
import io
import statistics
import textwrap
from collections import defaultdict
from datetime import datetime, timezone

from .charts import build_charts
from .exporter import columns_of
from .insights import _group_key, build_insights

REPORT_FORMATS = {
    "pdf": ("pdf", "application/pdf"),
    "xlsx": ("xlsx",
             "application/vnd.openxmlformats-officedocument."
             "spreadsheetml.sheet"),
    "csv": ("csv", "text/csv; charset=utf-8"),
}
MAX_READING_ROWS = 20000


def _num(row, field):
    value = row.get(field)
    return float(value) if isinstance(value, (int, float)) \
        and not isinstance(value, bool) else None


def _fmt(value, unit=""):
    if value is None:
        return "—"
    text = f"{value:,.3f}".rstrip("0").rstrip(".")
    return f"{text} {unit}".strip()


def report_data(rows, user, alerts, model=None):
    """Assemble everything a report needs (shared by all formats)."""
    energy = [v for v in (_num(r, "energy_kwh") for r in rows)
              if v is not None]
    power = [v for v in (_num(r, "power_w") for r in rows)
             if v is not None]
    eff = [v for v in (_num(r, "panel_efficiency_pct") for r in rows)
           if v is not None]
    irr = [v for v in (_num(r, "irradiance_w_m2") for r in rows)
           if v is not None]
    stamps = sorted(str(r["timestamp"]) for r in rows
                    if r.get("timestamp"))
    charts = build_charts(rows)
    insights = build_insights(rows)
    groups = charts["group_comparison"]
    best = worst = None
    if groups.get("available") and groups["bars"]:
        by_avg = sorted(groups["bars"], key=lambda b: b["average"],
                        reverse=True)
        best, worst = by_avg[0], by_avg[-1]
    kpis = [
        ("Verified readings", f"{len(rows):,}"),
        ("Date range", f"{stamps[0]} to {stamps[-1]}" if stamps else "—"),
        ("Total recorded energy",
         _fmt(sum(energy), "kWh") if energy else "—"),
        ("Average energy per reading",
         _fmt(statistics.fmean(energy), "kWh") if energy else "—"),
        ("Peak power", _fmt(max(power), "W") if power else "—"),
        ("Average power",
         _fmt(statistics.fmean(power), "W") if power else "—"),
        ("Average panel efficiency",
         _fmt(statistics.fmean(eff), "%") if eff else "—"),
        ("Peak irradiance", _fmt(max(irr), "W/m²") if irr else "—"),
        ("Active alerts", str(len(alerts))),
    ]
    if best:
        kind = groups["kind"]
        kpis.append((f"Best {kind} (avg {groups['label'].lower()})",
                     f"{best['label']} — "
                     f"{_fmt(best['average'], groups['unit'])}"))
        kpis.append((f"Lowest {kind} (avg {groups['label'].lower()})",
                     f"{worst['label']} — "
                     f"{_fmt(worst['average'], groups['unit'])}"))
    if model and model.get("ok"):
        kpis.append(("Prediction model",
                     f"{model['target_label']} from "
                     + ", ".join(f["label"]
                                 for f in model["features"])
                     + f"; held-out R² {model['test']['r2']}, "
                       f"MAE {_fmt(model['test']['mae'], model['unit'])}"
                       f" ({model['rows_used']} verified rows)"))
    return {
        "user": user, "rows": rows, "alerts": alerts, "kpis": kpis,
        "charts": charts, "insights": insights,
        "generated_at": datetime.now(timezone.utc)
        .strftime("%Y-%m-%d %H:%M UTC"),
        "date_range": (stamps[0], stamps[-1]) if stamps else None,
    }


def _daily_rows(data):
    series = data["charts"]["energy_over_time"]
    if not series.get("available"):
        return []
    return [[p["date"], p["value"], p["readings"]]
            for p in series["points"]]


def _group_rows(data):
    groups = data["charts"]["group_comparison"]
    if not groups.get("available"):
        return [], "Plant/Location"
    return ([[b["label"], b["total"], b["average"], b["readings"]]
             for b in groups["bars"]],
            (groups["kind"] or "group").title())


def _reading_rows(rows):
    flat = []
    for row in rows[:MAX_READING_ROWS]:
        item = {"timestamp": row.get("timestamp")}
        for field in ("irradiance_w_m2", "temperature_c", "humidity_pct",
                      "wind_speed_ms", "voltage_v", "current_a",
                      "power_w", "energy_kwh", "panel_efficiency_pct",
                      "cloud_cover_pct"):
            item[field] = row.get(field)
        for key, value in (row.get("extra") or {}).items():
            item.setdefault(key, value)
        flat.append(item)
    return flat


def _csv_report(data) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["SolarPulse Analytics report"])
    writer.writerow(["Prepared for", data["user"].get("name", ""),
                     data["user"].get("email", "")])
    writer.writerow(["Generated", data["generated_at"]])
    writer.writerow([])
    writer.writerow(["Key figures"])
    for label, value in data["kpis"]:
        writer.writerow([label, value])
    writer.writerow([])
    writer.writerow(["Insights (from verified data only)"])
    for insight in data["insights"]["insights"]:
        writer.writerow([insight["title"], insight["body"]])
    for warning in data["insights"]["warnings"]:
        writer.writerow(["Warning", warning])
    writer.writerow([])
    writer.writerow(["Alerts"])
    if data["alerts"]:
        writer.writerow(["Severity", "Alert", "Detail"])
        for alert in data["alerts"]:
            writer.writerow([alert["severity"], alert["title"],
                             alert["detail"]])
    else:
        writer.writerow(["No active alerts."])
    daily = _daily_rows(data)
    if daily:
        series = data["charts"]["energy_over_time"]
        writer.writerow([])
        writer.writerow([f"{series['label']} by {series['granularity']} "
                         f"({series['unit']})"])
        writer.writerow(["Date", series["label"], "Readings"])
        writer.writerows(daily)
    groups, kind = _group_rows(data)
    if groups:
        unit = data["charts"]["group_comparison"]["unit"]
        writer.writerow([])
        writer.writerow([f"Comparison by {kind} ({unit})"])
        writer.writerow([kind, "Total", "Average", "Readings"])
        writer.writerows(groups)
    return buf.getvalue().encode("utf-8")


def _xlsx_report(data) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    navy = PatternFill("solid", fgColor="0B1226")
    amber = PatternFill("solid", fgColor="F59E0B")
    header_font = Font(bold=True, color="FFFFFF")
    title_font = Font(bold=True, size=16, color="0B1226")
    bold = Font(bold=True)

    def style_header(ws, row, cols):
        for col in range(1, cols + 1):
            cell = ws.cell(row=row, column=col)
            cell.fill = navy
            cell.font = header_font
            cell.alignment = Alignment(horizontal="left", wrap_text=True)

    def widths(ws, sizes):
        for i, size in enumerate(sizes, 1):
            ws.column_dimensions[get_column_letter(i)].width = size

    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "SolarPulse Analytics report"
    ws["A1"].font = title_font
    ws["A2"] = (f"Prepared for {data['user'].get('name', '')} "
                f"({data['user'].get('email', '')}) · Generated "
                f"{data['generated_at']} · Verified data only")
    ws.merge_cells("A1:B1")
    ws.merge_cells("A2:B2")
    row = 4
    ws.cell(row=row, column=1, value="Key figure")
    ws.cell(row=row, column=2, value="Value")
    style_header(ws, row, 2)
    for label, value in data["kpis"]:
        row += 1
        ws.cell(row=row, column=1, value=label).font = bold
        ws.cell(row=row, column=2, value=value)
    row += 2
    ws.cell(row=row, column=1, value="Insights").font = bold
    ws.cell(row=row, column=1).fill = amber
    for insight in data["insights"]["insights"]:
        row += 1
        ws.cell(row=row, column=1, value=insight["title"]).font = bold
        cell = ws.cell(row=row, column=2, value=insight["body"])
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[row].height = 42
    for warning in data["insights"]["warnings"]:
        row += 1
        ws.cell(row=row, column=1, value="Warning").font = bold
        cell = ws.cell(row=row, column=2, value=warning)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[row].height = 42
    widths(ws, [38, 95])
    ws.freeze_panes = "A5"
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    daily = _daily_rows(data)
    ws = wb.create_sheet("Daily")
    series = data["charts"]["energy_over_time"]
    ws.append(["Date", f"{series.get('label', 'Value')} "
                        f"({series.get('unit', '')})", "Readings"])
    style_header(ws, 1, 3)
    for item in daily:
        ws.append(item)
    widths(ws, [18, 28, 14])
    ws.freeze_panes = "A2"

    groups, kind = _group_rows(data)
    ws = wb.create_sheet("Plants")
    unit = data["charts"]["group_comparison"].get("unit", "")
    ws.append([kind, f"Total ({unit})", f"Average ({unit})", "Readings"])
    style_header(ws, 1, 4)
    for item in groups:
        ws.append(item)
    widths(ws, [28, 20, 20, 14])
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Alerts")
    ws.append(["Severity", "Alert", "Detail"])
    style_header(ws, 1, 3)
    if data["alerts"]:
        for alert in data["alerts"]:
            ws.append([alert["severity"], alert["title"],
                       alert["detail"]])
    else:
        ws.append(["—", "No active alerts", ""])
    for r in ws.iter_rows(min_row=2, max_col=3):
        r[2].alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[r[0].row].height = 45
    widths(ws, [14, 36, 100])
    ws.freeze_panes = "A2"

    readings = _reading_rows(data["rows"])
    ws = wb.create_sheet("Readings")
    cols = columns_of(readings)
    ws.append(cols)
    style_header(ws, 1, len(cols))
    for item in readings:
        ws.append([item.get(c) for c in cols])
    if len(data["rows"]) > MAX_READING_ROWS:
        ws.append([f"Note: showing first {MAX_READING_ROWS:,} of "
                   f"{len(data['rows']):,} readings; download CSV "
                   "data export for every row."])
    widths(ws, [20] + [16] * max(0, len(cols) - 1))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _pdf_report(data) -> bytes:
    import fitz  # PyMuPDF, already a dependency

    doc = fitz.open()
    page_w, page_h = 595, 842  # A4 portrait
    margin = 42
    navy = (0.043, 0.071, 0.149)
    amber = (0.961, 0.620, 0.043)
    grey = (0.36, 0.42, 0.51)
    state = {"page": None, "y": margin}

    def new_page():
        state["page"] = doc.new_page(width=page_w, height=page_h)
        state["y"] = margin
        return state["page"]

    def ensure(height):
        if state["y"] + height > page_h - margin:
            new_page()

    def text(value, size=10, bold=False, color=(0.06, 0.09, 0.16),
             gap=4, indent=0):
        page = state["page"]
        for line in textwrap.wrap(str(value),
                                  width=max(30, int(105 - indent))) \
                or [""]:
            ensure(size + gap)
            page = state["page"]
            page.insert_text((margin + indent, state["y"]), line,
                             fontsize=size, color=color,
                             fontname="hebo" if bold else "helv")
            state["y"] += size + gap

    def heading(value):
        ensure(30)
        state["y"] += 8
        text(value, size=13, bold=True, color=navy, gap=6)
        page = state["page"]
        page.draw_line((margin, state["y"] - 4),
                       (page_w - margin, state["y"] - 4),
                       color=amber, width=1.6)
        state["y"] += 6

    page = new_page()
    page.draw_rect(fitz.Rect(0, 0, page_w, 92), color=navy, fill=navy)
    page.insert_text((margin, 42), "SolarPulse Analytics report",
                     fontsize=20, color=(1, 1, 1), fontname="hebo")
    page.insert_text(
        (margin, 64),
        f"Prepared for {data['user'].get('name', '')} "
        f"({data['user'].get('email', '')})",
        fontsize=10.5, color=(0.86, 0.90, 0.95), fontname="helv")
    page.insert_text((margin, 80),
                     f"Generated {data['generated_at']} · "
                     "verified data only",
                     fontsize=9.5, color=(0.86, 0.90, 0.95),
                     fontname="helv")
    state["y"] = 118

    heading("Key figures")
    for label, value in data["kpis"]:
        ensure(16)
        page = state["page"]
        page.insert_text((margin, state["y"]), label, fontsize=10,
                         fontname="hebo", color=navy)
        page.insert_text((margin + 215, state["y"]), str(value)[:72],
                         fontsize=10, fontname="helv")
        state["y"] += 16

    # Daily bar chart (vector drawing).
    daily = _daily_rows(data)
    series = data["charts"]["energy_over_time"]
    if daily:
        heading(f"{series['label']} by {series['granularity']} "
                f"({series['unit']})")
        shown = daily[-31:]
        chart_h, chart_w = 150, page_w - 2 * margin
        ensure(chart_h + 34)
        page = state["page"]
        top = state["y"]
        peak = max(v for _, v, _ in shown) or 1
        slot = chart_w / len(shown)
        for i, (date, value, _) in enumerate(shown):
            h = max(1.5, value / peak * (chart_h - 18))
            x = margin + i * slot
            page.draw_rect(
                fitz.Rect(x + 1, top + chart_h - h,
                          x + max(slot - 2, 2), top + chart_h),
                color=amber, fill=amber)
        page.draw_line((margin, top + chart_h),
                       (margin + chart_w, top + chart_h),
                       color=grey, width=0.8)
        page.insert_text((margin, top + chart_h + 14),
                         shown[0][0], fontsize=8, color=grey)
        page.insert_text((margin + chart_w - 62, top + chart_h + 14),
                         shown[-1][0], fontsize=8, color=grey)
        page.insert_text((margin, top - 4),
                         f"Peak {peak:,.3f} {series['unit']}"
                         + (" (last 31 periods)" if len(daily) > 31
                            else ""),
                         fontsize=8.5, color=grey)
        state["y"] = top + chart_h + 26
        for date, value, count in shown[-10:]:
            text(f"{date}: {_fmt(value, series['unit'])} "
                 f"({count} reading(s))", size=9, gap=3, indent=8)

    groups, kind = _group_rows(data)
    if groups:
        unit = data["charts"]["group_comparison"]["unit"]
        heading(f"Comparison by {kind.lower()} ({unit})")
        for name, total, average, count in groups:
            text(f"{name}: total {_fmt(total, unit)}, average "
                 f"{_fmt(average, unit)} ({count} reading(s))",
                 size=9.5, gap=3, indent=8)

    heading("Insights")
    for insight in data["insights"]["insights"]:
        text(insight["title"], size=10.5, bold=True, color=navy, gap=2)
        text(insight["body"], size=9.5, gap=6, indent=8)
    for warning in data["insights"]["warnings"]:
        text(f"Warning: {warning}", size=9.5, gap=6, indent=8)

    heading("Alerts")
    if data["alerts"]:
        for alert in data["alerts"]:
            text(f"[{alert['severity'].upper()}] {alert['title']}",
                 size=10.5, bold=True, color=navy, gap=2)
            text(alert["detail"], size=9.5, gap=6, indent=8)
    else:
        text("No active alerts.", size=9.5)

    ensure(28)
    state["y"] += 10
    text("Generated by SolarPulse Analytics from user-verified "
         "readings only. Missing values are never invented.",
         size=8.5, color=grey)
    result = doc.tobytes()
    doc.close()
    return result


def build_report(rows, user, alerts, fmt, model=None):
    """Return (bytes, extension, content_type). Raises ValueError."""
    fmt = (fmt or "pdf").strip().lower().lstrip(".")
    if fmt == "excel":
        fmt = "xlsx"
    if fmt not in REPORT_FORMATS:
        raise ValueError("Report format must be pdf, xlsx or csv.")
    if not rows:
        raise ValueError("Import verified data first — there is "
                         "nothing to report yet.")
    data = report_data(rows, user, alerts, model=model)
    ext, ctype = REPORT_FORMATS[fmt]
    if fmt == "pdf":
        return _pdf_report(data), ext, ctype
    if fmt == "xlsx":
        return _xlsx_report(data), ext, ctype
    return _csv_report(data), ext, ctype
