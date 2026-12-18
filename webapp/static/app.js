"use strict";
/* SolarPulse Analytics dashboard.
   Talks only to the authenticated API of this same site.
   No sample/demo data: everything shown comes from the signed-in
   user's own verified imports. */

function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)solarpulse_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

async function api(path, options) {
  const opts = options || {};
  opts.headers = Object.assign({}, opts.headers || {});
  if (opts.method && opts.method !== "GET") {
    opts.headers["X-CSRF-Token"] = csrfToken();
  }
  const response = await fetch(path, opts);
  let data = {};
  try { data = await response.json(); } catch (e) { /* non-JSON */ }
  if (!response.ok) {
    throw new Error(data.error || ("Request failed (" + response.status + ")"));
  }
  return data;
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

let currentPreview = null;
let selectedFile = null;

const DOWNLOAD_FORMATS = ["csv", "tsv", "json", "xml", "md", "txt", "xlsx", "pdf"];

function downloadButtons(container, baseUrl) {
  container.textContent = "";
  DOWNLOAD_FORMATS.forEach(function (fmt) {
    const a = el("a", fmt.toUpperCase(), "button button-small button-secondary");
    a.href = baseUrl + "?format=" + fmt;
    a.setAttribute("download", "");
    container.appendChild(a);
  });
}

function formatFileSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(2) + " MB";
}

function setStep(step) {
  document.querySelectorAll("#import-steps li").forEach(function (li) {
    const n = Number(li.dataset.step);
    li.classList.toggle("step-active", n === step);
    li.classList.toggle("step-done", n < step);
  });
}

function chooseFile(file) {
  selectedFile = file;
  document.getElementById("chosen-file-info").textContent =
    "📄 " + file.name + " (" + formatFileSize(file.size) + ")";
  document.getElementById("chosen-file").hidden = false;
  document.getElementById("upload-status").textContent =
    "File chosen. Click Analyse file to run the solar check and " +
    "extract a preview, or Remove to clear it.";
  setStep(1);
}

function resetUploadUI(message) {
  selectedFile = null;
  currentPreview = null;
  const input = document.getElementById("file-input");
  if (input) input.value = "";
  document.getElementById("chosen-file").hidden = true;
  document.getElementById("preview").hidden = true;
  document.getElementById("upload-status").textContent = message || "";
  setStep(1);
}

async function clearChosenFile() {
  // Discard the server-side pending preview too, if one exists.
  if (currentPreview && currentPreview.pending_id) {
    try {
      await api("/api/imports/" + currentPreview.pending_id + "/preview",
        { method: "DELETE" });
    } catch (err) { /* already gone/expired: clearing UI is still right */ }
  }
  resetUploadUI("File cleared. Choose another file to start again.");
}

async function uploadFile(file) {
  const status = document.getElementById("upload-status");
  const analyse = document.getElementById("analyse-button");
  if (analyse) { analyse.disabled = true; analyse.textContent = "⏳ Analysing..."; }
  setStep(2);
  status.textContent = "⏳ Analysing whether " + file.name +
    " is solar data and extracting a preview ...";
  const form = new FormData();
  form.append("file", file);
  try {
    const data = await api("/api/imports/upload", { method: "POST", body: form });
    currentPreview = data;
    status.textContent = "";
    renderPreview(data);
  } catch (err) {
    // Keep the chosen-file bar so the user can retry or Remove.
    status.textContent = "❌ " + err.message;
    setStep(1);
  } finally {
    if (analyse) { analyse.disabled = false; analyse.textContent = "Analyse file"; }
  }
}

function renderSolarPanel(data) {
  const panel = document.getElementById("solar-panel");
  panel.textContent = "";
  const solar = data.solar || {};
  panel.className = "solar-panel solar-" + (solar.verdict || "unknown");
  panel.appendChild(el("h4",
    (solar.label || "Solar check") + " — score " +
    (solar.score !== undefined ? solar.score : "?") + "/100"));
  if (solar.reasons && solar.reasons.length) {
    const list = el("ul");
    solar.reasons.forEach(function (r) { list.appendChild(el("li", r)); });
    panel.appendChild(list);
  }
  if (solar.missing_signals && solar.missing_signals.length) {
    panel.appendChild(el("p",
      "Missing signals: " + solar.missing_signals.join("; ") + ".",
      "muted"));
  }
  if (solar.verdict === "not_solar") {
    panel.appendChild(el("p",
      "Import is blocked: this cannot enter solar analytics. " +
      "Clear the file and upload solar data instead."));
  } else if (solar.requires_acknowledgement) {
    panel.appendChild(el("p",
      "The check is not certain. Review the preview below and tick " +
      "\"I confirm this is solar data\" if it really is solar."));
  }
}

function updateVerifiedState() {
  const button = document.getElementById("confirm-button");
  const badge = document.getElementById("verified-badge");
  if (!currentPreview) { badge.hidden = true; return; }
  const reviewed = document.getElementById("confirm-checkbox").checked;
  const ackNeeded = !!(currentPreview.solar &&
    currentPreview.solar.requires_acknowledgement);
  const acked = document.getElementById("solar-ack-checkbox").checked;
  const verified = reviewed && (!ackNeeded || acked) &&
    currentPreview.importable;
  badge.hidden = !verified;
  button.disabled = !verified;
}

function renderPreview(data) {
  const box = document.getElementById("preview");
  box.hidden = false;
  document.getElementById("preview-title").textContent =
    "Extraction preview: " + data.filename;
  renderSolarPanel(data);
  document.getElementById("preview-meta").textContent =
    "Detected format: " + data.detected_format +
    " | Classification: " + data.category.replace(/_/g, " ") +
    " | " + data.classification_reason +
    " | Rows extracted: " + data.total_rows +
    (data.preview_truncated ? " (showing first " + data.rows.length + " for editing)" : "");

  const warnings = document.getElementById("preview-warnings");
  warnings.textContent = "";
  if (data.warnings && data.warnings.length) {
    const list = el("ul", null, "warning-list");
    data.warnings.forEach(function (w) { list.appendChild(el("li", w)); });
    warnings.appendChild(list);
  }
  if (data.errors && data.errors.length) {
    const list = el("ul", null, "error-list");
    data.errors.forEach(function (e) { list.appendChild(el("li", e)); });
    warnings.appendChild(list);
  }

  const validation = document.getElementById("preview-validation");
  validation.textContent = "";
  if (data.validation) {
    validation.appendChild(el("p",
      "Validation: " + data.validation.row_count + " row(s), " +
      data.validation.numeric_measurement_rows + " numeric measurement row(s), " +
      data.validation.issues.length + " issue(s)."));
    if (data.validation.issues.length) {
      const list = el("ul", null, "warning-list");
      data.validation.issues.slice(0, 20).forEach(function (issue) {
        list.appendChild(el("li",
          "[" + issue.severity + "] " + issue.field + ": " + issue.message));
      });
      validation.appendChild(list);
    }
  }

  const table = document.getElementById("preview-table");
  table.textContent = "";
  if (data.rows && data.rows.length && data.columns.length) {
    const head = el("tr");
    data.columns.forEach(function (col) {
      const mapped = data.suggested_mapping[col];
      head.appendChild(el("th", mapped ? col + " -> " + mapped : col));
    });
    table.appendChild(head);
    data.rows.forEach(function (row, rowIndex) {
      const tr = el("tr");
      data.columns.forEach(function (col) {
        const td = el("td");
        const input = document.createElement("input");
        input.value = row[col] === null || row[col] === undefined ? "" : row[col];
        input.dataset.row = String(rowIndex);
        input.dataset.col = col;
        input.setAttribute("aria-label", col + " row " + (rowIndex + 1));
        td.appendChild(input);
        tr.appendChild(td);
      });
      table.appendChild(tr);
    });
  }

  const textWrap = document.getElementById("preview-text-wrap");
  const textBox = document.getElementById("preview-text");
  if (data.text_preview) {
    textWrap.hidden = false;
    textBox.textContent = data.text_preview;
  } else {
    textWrap.hidden = true;
    textBox.textContent = "";
  }
  downloadButtons(document.getElementById("preview-downloads"),
    "/api/imports/" + data.pending_id + "/download");

  document.getElementById("confirm-checkbox").checked = false;
  document.getElementById("solar-ack-checkbox").checked = false;
  document.getElementById("solar-ack-label").hidden =
    !(data.solar && data.solar.requires_acknowledgement);
  const button = document.getElementById("confirm-button");
  button.textContent = data.importable
    ? "Confirm import of all " + data.total_rows + " row(s)"
    : (data.solar && data.solar.verdict === "not_solar"
        ? "Blocked: not solar data"
        : "This file cannot be imported into analytics");
  setStep(3);
  updateVerifiedState();
}

async function confirmImport() {
  const status = document.getElementById("upload-status");
  if (!currentPreview) return;
  if (!document.getElementById("confirm-checkbox").checked) {
    status.textContent =
      "Please review the data and tick the confirmation box first.";
    return;
  }
  const ackNeeded = !!(currentPreview.solar &&
    currentPreview.solar.requires_acknowledgement);
  const acked = document.getElementById("solar-ack-checkbox").checked;
  if (ackNeeded && !acked) {
    status.textContent =
      "Please tick \"I confirm this is solar data\" first.";
    return;
  }
  const rows = currentPreview.rows.map(function (row) {
    return Object.assign({}, row);
  });
  document.querySelectorAll("#preview-table td input").forEach(function (input) {
    rows[Number(input.dataset.row)][input.dataset.col] = input.value;
  });
  const button = document.getElementById("confirm-button");
  button.disabled = true;
  const originalLabel = button.textContent;
  button.textContent = "⏳ Importing " + currentPreview.total_rows + " rows...";
  status.textContent = "Importing " + currentPreview.total_rows +
    " verified row(s)... large imports can take a few seconds.";
  try {
    const data = await api(
      "/api/imports/" + currentPreview.pending_id + "/confirm",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_confirmed: true, rows: rows,
        solar_acknowledged: acked }),
      });
    const importedRows = data.rows_imported;
    resetUploadUI("✅ Verified & imported " + importedRows +
      " row(s) into your account. See the Analytics and History pages.");
    setStep(4);
    await refreshDashboard();
  } catch (err) {
    status.textContent = "❌ " + err.message;
    button.textContent = originalLabel;
    updateVerifiedState();
  }
}

/* ---- Charts (hand-rolled SVG, theme-aware via CSS variables) ---- */
const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  Object.keys(attrs || {}).forEach(function (k) {
    node.setAttribute(k, attrs[k]);
  });
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function fmtNum(value) {
  if (value === null || value === undefined) return "—";
  const n = Number(value);
  return Math.abs(n) >= 1000
    ? n.toLocaleString(undefined, { maximumFractionDigits: 1 })
    : String(Math.round(n * 100) / 100);
}

function chartEmpty(container, message) {
  container.textContent = "";
  container.appendChild(el("p", message || "Not enough data yet.",
    "muted chart-empty"));
}

function chartTable(container, headers, rows) {
  container.textContent = "";
  if (!rows.length) {
    container.appendChild(el("p", "No data.", "muted"));
    return;
  }
  const table = el("table");
  const head = el("tr");
  headers.forEach(function (h) { head.appendChild(el("th", h)); });
  table.appendChild(head);
  rows.slice(0, 100).forEach(function (row) {
    const tr = el("tr");
    row.forEach(function (v) { tr.appendChild(el("td", v)); });
    table.appendChild(tr);
  });
  const wrap = el("div", null, "table-wrap chart-table-wrap");
  wrap.appendChild(table);
  container.appendChild(wrap);
  if (rows.length > 100) {
    container.appendChild(el("p",
      "Showing first 100 of " + rows.length + " rows.", "muted"));
  }
}

function axisScales(svg, width, height, pad, yMax, yUnit) {
  for (let i = 0; i <= 4; i++) {
    const y = height - pad - (i / 4) * (height - 2 * pad);
    svg.appendChild(svgEl("line", {
      x1: pad, x2: width - pad, y1: y, y2: y, "class": "chart-grid",
    }));
    svg.appendChild(svgEl("text", {
      x: pad - 6, y: y + 4, "text-anchor": "end", "class": "chart-axis",
    }, fmtNum(yMax * i / 4)));
  }
  svg.appendChild(svgEl("text", {
    x: pad, y: 16, "class": "chart-axis",
  }, yUnit));
}

function renderLineChart(container, points, unit, label) {
  container.textContent = "";
  const width = 640, height = 280, pad = 52;
  const max = Math.max.apply(null,
    points.map(function (p) { return p.value; }).concat([0])) || 1;
  const yMax = max * 1.1;
  const svg = svgEl("svg", {
    viewBox: "0 0 " + width + " " + height, role: "img",
    "aria-label": label + " line chart",
  });
  axisScales(svg, width, height, pad, yMax, unit);
  const stepX = points.length > 1
    ? (width - 2 * pad) / (points.length - 1) : 0;
  const coords = points.map(function (p, i) {
    return [pad + i * stepX,
            height - pad - (p.value / yMax) * (height - 2 * pad)];
  });
  if (coords.length > 1) {
    const area = coords.map(function (c) {
      return c[0].toFixed(1) + "," + c[1].toFixed(1);
    }).join(" ") + " " + coords[coords.length - 1][0].toFixed(1) + "," +
      (height - pad) + " " + pad + "," + (height - pad);
    svg.appendChild(svgEl("polygon",
      { points: area, "class": "chart-area" }));
    svg.appendChild(svgEl("polyline", {
      points: coords.map(function (c) {
        return c[0].toFixed(1) + "," + c[1].toFixed(1);
      }).join(" "),
      "class": "chart-line",
    }));
  }
  const dotEvery = Math.max(1, Math.ceil(points.length / 40));
  points.forEach(function (p, i) {
    if (i % dotEvery !== 0 && i !== points.length - 1) return;
    const dot = svgEl("circle", {
      cx: coords[i][0], cy: coords[i][1], r: 3.5, "class": "chart-dot",
    });
    dot.appendChild(svgEl("title", {},
      p.date + ": " + fmtNum(p.value) + " " + unit +
      " (" + p.readings + " reading(s))"));
    svg.appendChild(dot);
  });
  const labelEvery = Math.max(1, Math.ceil(points.length / 6));
  points.forEach(function (p, i) {
    if (i % labelEvery !== 0 && i !== points.length - 1) return;
    svg.appendChild(svgEl("text", {
      x: coords[i][0], y: height - pad + 18, "text-anchor": "middle",
      "class": "chart-axis",
    }, p.date));
  });
  container.appendChild(svg);
}

function renderBarChart(container, bars, unit, valueKey, label) {
  container.textContent = "";
  const rowH = 30, width = 640, padL = 150, padR = 90;
  const height = Math.max(120, bars.length * rowH + 36);
  const max = Math.max.apply(null,
    bars.map(function (b) { return b[valueKey]; }).concat([0])) || 1;
  const svg = svgEl("svg", {
    viewBox: "0 0 " + width + " " + height, role: "img",
    "aria-label": label + " bar chart",
  });
  bars.forEach(function (bar, i) {
    const y = 14 + i * rowH;
    const w = Math.max(2, (bar[valueKey] / max) * (width - padL - padR));
    svg.appendChild(svgEl("text", {
      x: padL - 8, y: y + 16, "text-anchor": "end",
      "class": "chart-axis",
    }, String(bar.label).slice(0, 22)));
    const rect = svgEl("rect", {
      x: padL, y: y, width: w, height: 20, rx: 5,
      "class": "chart-bar",
    });
    rect.appendChild(svgEl("title", {},
      bar.label + ": total " + fmtNum(bar.total) + " " + unit +
      ", average " + fmtNum(bar.average) + " " + unit +
      " (" + bar.readings + " reading(s))"));
    svg.appendChild(rect);
    svg.appendChild(svgEl("text", {
      x: padL + w + 7, y: y + 16, "class": "chart-axis",
    }, fmtNum(bar[valueKey]) + " " + unit));
  });
  container.appendChild(svg);
}

function renderScatter(container, scatter) {
  container.textContent = "";
  const width = 640, height = 300, pad = 56;
  const points = scatter.points;
  const xMax = Math.max.apply(null,
    points.map(function (p) { return p.x; }).concat([1])) * 1.05;
  const yMax = Math.max.apply(null,
    points.map(function (p) { return p.y; }).concat([0])) * 1.1 || 1;
  const svg = svgEl("svg", {
    viewBox: "0 0 " + width + " " + height, role: "img",
    "aria-label": "Scatter chart of " + scatter.y_label +
      " against irradiance",
  });
  axisScales(svg, width, height, pad, yMax, scatter.y_label);
  for (let i = 0; i <= 4; i++) {
    const x = pad + (i / 4) * (width - 2 * pad);
    svg.appendChild(svgEl("text", {
      x: x, y: height - pad + 18, "text-anchor": "middle",
      "class": "chart-axis",
    }, fmtNum(xMax * i / 4)));
  }
  svg.appendChild(svgEl("text", {
    x: width - pad, y: height - 8, "text-anchor": "end",
    "class": "chart-axis",
  }, scatter.x_label));
  function sx(x) { return pad + (x / xMax) * (width - 2 * pad); }
  function sy(y) {
    return height - pad - (Math.max(0, y) / yMax) * (height - 2 * pad);
  }
  if (scatter.trend) {
    svg.appendChild(svgEl("line", {
      x1: sx(scatter.trend.x_min), y1: sy(scatter.trend.y_at_min),
      x2: sx(scatter.trend.x_max), y2: sy(scatter.trend.y_at_max),
      "class": "chart-trend",
    }));
  }
  points.forEach(function (p) {
    const dot = svgEl("circle", {
      cx: sx(p.x), cy: sy(p.y), r: 3.2, "class": "chart-scatter-dot",
    });
    dot.appendChild(svgEl("title", {},
      fmtNum(p.x) + " W/m² → " + fmtNum(p.y) + " " + scatter.unit));
    svg.appendChild(dot);
  });
  container.appendChild(svg);
  if (scatter.trend) {
    container.appendChild(el("p",
      "Trend line correlation r = " + scatter.trend.correlation +
      " over " + scatter.points_total + " paired reading(s)" +
      (scatter.points_shown < scatter.points_total
        ? " (showing " + scatter.points_shown + " points)" : "") + ".",
      "muted"));
  }
}

async function loadCharts() {
  const energyBox = document.getElementById("chart");
  if (!energyBox) return;
  try {
    const data = await api("/api/charts");
    const energy = data.energy_over_time;
    document.getElementById("chart-energy-title").textContent =
      (energy.label || "Energy generation") + " over time" +
      (energy.unit ? " (" + energy.unit + ")" : "");
    if (energy.available) {
      renderLineChart(energyBox, energy.points, energy.unit,
        energy.label);
      chartTable(document.getElementById("chart-energy-table"),
        ["Date", energy.label + " (" + energy.unit + ")", "Readings"],
        energy.points.map(function (p) {
          return [p.date, fmtNum(p.value), p.readings];
        }));
    } else {
      chartEmpty(energyBox, energy.message);
      chartTable(document.getElementById("chart-energy-table"), [], []);
    }

    const groups = data.group_comparison;
    const groupsBox = document.getElementById("chart-groups");
    document.getElementById("chart-groups-title").textContent =
      groups.available
        ? (groups.kind === "plant" ? "Plant" : "Location") +
          " comparison — total " + groups.label.toLowerCase() +
          " (" + groups.unit + ")"
        : "Plant / location comparison";
    if (groups.available) {
      renderBarChart(groupsBox, groups.bars, groups.unit, "total",
        "Group comparison");
      chartTable(document.getElementById("chart-groups-table"),
        [groups.kind, "Total (" + groups.unit + ")",
         "Average (" + groups.unit + ")", "Readings"],
        groups.bars.map(function (b) {
          return [b.label, fmtNum(b.total), fmtNum(b.average),
                  b.readings];
        }));
    } else {
      chartEmpty(groupsBox, groups.message);
      chartTable(document.getElementById("chart-groups-table"), [], []);
    }

    const scatter = data.scatter;
    const scatterBox = document.getElementById("chart-scatter");
    document.getElementById("chart-scatter-title").textContent =
      "Irradiance vs " + (scatter.y_label || "output");
    if (scatter.available) {
      renderScatter(scatterBox, scatter);
      chartTable(document.getElementById("chart-scatter-table"),
        [scatter.x_label, scatter.y_label],
        scatter.points.map(function (p) {
          return [fmtNum(p.x), fmtNum(p.y)];
        }));
    } else {
      chartEmpty(scatterBox, scatter.message);
      chartTable(document.getElementById("chart-scatter-table"), [], []);
    }

    const eff = data.efficiency;
    const effBox = document.getElementById("chart-efficiency");
    if (eff.available && eff.mode === "time") {
      renderLineChart(effBox, eff.points, "%", "Panel efficiency");
      chartTable(document.getElementById("chart-efficiency-table"),
        ["Date", "Average efficiency (%)", "Readings"],
        eff.points.map(function (p) {
          return [p.date, fmtNum(p.value), p.readings];
        }));
    } else if (eff.available && eff.mode === "group") {
      renderBarChart(effBox, eff.bars, "%", "average",
        "Panel efficiency by group");
      chartTable(document.getElementById("chart-efficiency-table"),
        [eff.kind, "Average efficiency (%)", "Readings"],
        eff.bars.map(function (b) {
          return [b.label, fmtNum(b.average), b.readings];
        }));
    } else {
      chartEmpty(effBox, eff.message);
      chartTable(document.getElementById("chart-efficiency-table"), [], []);
    }
  } catch (err) {
    chartEmpty(energyBox, err.message);
  }
}

/* ---- ML prediction ---- */
let predictionModel = null;
const PREDICT_FIELDS = ["irradiance_w_m2", "temperature_c",
  "humidity_pct", "wind_speed_ms"];

async function loadPrediction() {
  const box = document.getElementById("prediction-model");
  if (!box) return;
  const button = document.getElementById("predict-button");
  try {
    const model = await api("/api/predict/model");
    predictionModel = model;
    box.textContent = "";
    box.classList.remove("muted");
    const scenarioBox = document.getElementById("prediction-scenario");
    scenarioBox.textContent = "";
    if (!model.ok) {
      box.appendChild(el("p", model.message, "muted"));
      PREDICT_FIELDS.forEach(function (f) {
        document.getElementById("predict-" + f).disabled = true;
      });
      if (button) button.disabled = true;
      return;
    }
    const card = el("div", null, "insight-card");
    card.appendChild(el("h3",
      "Model: " + model.target_label + " (" + model.unit + ") from " +
      model.features.map(function (f) { return f.label; }).join(", ")));
    card.appendChild(el("p",
      "Trained on " + model.rows_used + " verified rows · held-out " +
      "R² = " + model.test.r2 + " · MAE = " + model.test.mae + " " +
      model.unit + " · RMSE = " + model.test.rmse + " " + model.unit +
      " (" + model.engine + ")."));
    card.appendChild(el("p", model.formula, "muted"));
    card.appendChild(el("p", model.note, "muted"));
    box.appendChild(card);
    if (model.scenario) {
      const s = el("div", null, "insight-card scenario-card");
      s.appendChild(el("h3", model.scenario.label + ": " +
        fmtNum(model.scenario.prediction) + " " + model.scenario.unit));
      s.appendChild(el("p", model.scenario.basis, "muted"));
      scenarioBox.appendChild(s);
    }
    PREDICT_FIELDS.forEach(function (f) {
      const input = document.getElementById("predict-" + f);
      const used = model.feature_fields.indexOf(f) !== -1;
      input.disabled = !used;
      input.placeholder = used ? input.placeholder
        : "Not used by your model";
      if (used && model.scenario && model.scenario.inputs[f] !== undefined
          && !input.value) {
        input.value = model.scenario.inputs[f];
      }
    });
    if (button) button.disabled = false;
  } catch (err) {
    box.textContent = err.message;
    if (button) button.disabled = true;
  }
}

async function submitPrediction(event) {
  event.preventDefault();
  const result = document.getElementById("prediction-result");
  const button = document.getElementById("predict-button");
  if (!predictionModel || !predictionModel.ok) {
    result.textContent = "No trained model yet — import more " +
      "verified readings first.";
    return;
  }
  const payload = {};
  for (const field of predictionModel.feature_fields) {
    const value = document.getElementById("predict-" + field).value;
    if (value === "") {
      result.textContent = "Please fill in every enabled field.";
      return;
    }
    payload[field] = Number(value);
  }
  button.disabled = true;
  button.textContent = "⏳ Predicting...";
  try {
    const data = await api("/api/predict", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    result.textContent = "🔮 Predicted " + data.target_label +
      ": " + fmtNum(data.prediction) + " " + data.unit +
      " (model held-out R² " + data.model_test_r2 + ", average " +
      "error ±" + data.model_test_mae + " " + data.unit + "). " +
      data.note;
  } catch (err) {
    result.textContent = "❌ " + err.message;
  } finally {
    button.disabled = false;
    button.textContent = "Predict";
  }
}

/* ---- Alerts ---- */
async function loadAlerts() {
  const box = document.getElementById("alerts-body");
  if (!box) return;
  try {
    const data = await api("/api/alerts");
    const badge = document.getElementById("alerts-badge");
    const count = document.getElementById("alerts-count");
    [badge, count].forEach(function (node) {
      if (!node) return;
      node.hidden = data.counts.active === 0;
      node.textContent = data.counts.active;
      node.setAttribute("aria-label",
        data.counts.active + " active alert(s)");
    });
    const restore = document.getElementById("alerts-restore-button");
    if (restore) {
      restore.hidden = data.counts.dismissed === 0;
      restore.textContent = "Restore dismissed alerts (" +
        data.counts.dismissed + ")";
    }
    box.textContent = "";
    box.classList.remove("muted");
    if (!data.row_count) {
      box.appendChild(el("p",
        "No verified data yet. Import solar data and alerts will " +
        "check it automatically.", "muted"));
      return;
    }
    if (!data.alerts.length) {
      box.appendChild(el("p",
        "✅ No active alerts. No underperforming plants, efficiency " +
        "problems, outliers, missing days or duplicates found in " +
        "your verified data.", "alert-ok"));
      return;
    }
    data.alerts.forEach(function (alert) {
      const card = el("div", null,
        "alert-card alert-" + alert.severity);
      const head = el("div", null, "alert-head");
      head.appendChild(el("span", alert.severity.toUpperCase(),
        "alert-severity alert-severity-" + alert.severity));
      head.appendChild(el("h3", alert.title));
      const dismiss = el("button", "Dismiss",
        "button button-small button-secondary");
      dismiss.type = "button";
      dismiss.addEventListener("click", function () {
        dismissAlert(alert, dismiss);
      });
      head.appendChild(dismiss);
      card.appendChild(head);
      card.appendChild(el("p", alert.detail));
      box.appendChild(card);
    });
  } catch (err) {
    box.textContent = err.message;
  }
}

async function dismissAlert(alert, button) {
  button.disabled = true;
  button.textContent = "Dismissing...";
  try {
    await api("/api/alerts/dismiss", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: alert.key }),
    });
    document.getElementById("alerts-status").textContent =
      "Dismissed: " + alert.title + ". It stays hidden for your " +
      "account until you restore dismissed alerts.";
    await loadAlerts();
  } catch (err) {
    document.getElementById("alerts-status").textContent =
      "❌ " + err.message;
    button.disabled = false;
    button.textContent = "Dismiss";
  }
}

async function restoreAlerts() {
  const button = document.getElementById("alerts-restore-button");
  button.disabled = true;
  try {
    const data = await api("/api/alerts/restore-all",
      { method: "POST" });
    document.getElementById("alerts-status").textContent =
      "Restored " + data.restored + " dismissed alert(s).";
    await loadAlerts();
  } catch (err) {
    document.getElementById("alerts-status").textContent =
      "❌ " + err.message;
  } finally {
    button.disabled = false;
  }
}

function reportButtons() {
  const box = document.getElementById("report-downloads");
  if (!box) return;
  box.textContent = "";
  [["pdf", "PDF report"], ["xlsx", "Excel report"],
   ["csv", "CSV summary"]].forEach(function (pair) {
    const a = el("a", pair[1], "button button-small");
    a.href = "/api/report?format=" + pair[0];
    a.setAttribute("download", "");
    box.appendChild(a);
  });
}

async function refreshDashboard() {
  await Promise.all([loadAnalytics(), loadHistory(), loadInsights(),
    loadCharts(), loadAlerts(), loadPrediction()]);
  if (window.refreshInnovate) window.refreshInnovate();
}

async function loadAnalytics() {
  if (!document.getElementById("analytics-empty")) return;
  try {
    const data = await api("/api/analytics");
    const empty = document.getElementById("analytics-empty");
    const box = document.getElementById("analytics-body");
    if (!data.summary || !data.summary.row_count) {
      empty.hidden = false; box.hidden = true; return;
    }
    empty.hidden = true; box.hidden = false;
    const kpis = document.getElementById("analytics-kpis");
    kpis.textContent = "";
    function kpi(value, label) {
      const card = el("div", null, "kpi");
      card.appendChild(el("div", value, "value"));
      card.appendChild(el("div", label, "label"));
      kpis.appendChild(card);
    }
    kpi(data.summary.row_count, "Verified readings");
    const power = data.summary.fields.power_w;
    if (power) {
      kpi(power.max.toFixed(1) + " W", "Peak power");
      kpi(power.mean.toFixed(1) + " W", "Average power");
    }
    const energy = data.summary.fields.energy_kwh;
    if (energy) {
      const total = Object.values(data.daily_energy || {})
        .reduce(function (a, b) { return a + b; }, 0);
      kpi(total.toFixed(3) + " kWh", "Total recorded energy");
    }
    if (data.correlation_irradiance_power !== null &&
        data.correlation_irradiance_power !== undefined) {
      kpi(data.correlation_irradiance_power, "Irradiance-power correlation");
    }
    reportButtons();
    downloadButtons(document.getElementById("all-downloads"),
      "/api/my-data/download");
    const details = document.getElementById("analytics-details");
    details.textContent = "";
    if (data.prediction && data.prediction.ok) {
      details.appendChild(el("p",
        "Power prediction model (" + data.prediction.engine + "): " +
        data.prediction.formula + " | test R2 = " + data.prediction.test.r2 +
        ", MAE = " + data.prediction.test.mae + " W. " + data.prediction.note));
    } else if (data.prediction) {
      details.appendChild(el("p", data.prediction.message, "muted"));
    }
  } catch (err) {
    document.getElementById("analytics-empty").textContent = err.message;
  }
}

async function loadHistory() {
  const box = document.getElementById("history-body");
  if (!box) return;
  try {
    const data = await api("/api/history");
    if (!data.imports.length) {
      box.textContent = "No imports yet.";
      return;
    }
    box.textContent = "";
    const table = el("table");
    const head = el("tr");
    ["File", "Format", "Classification", "Rows", "Status", "When", "Actions"]
      .forEach(function (h) { head.appendChild(el("th", h)); });
    table.appendChild(head);
    data.imports.forEach(function (item) {
      const tr = el("tr");
      [item.filename, item.detected_format,
       item.category.replace(/_/g, " "), item.row_count, item.status,
       item.created_at ? new Date(item.created_at).toLocaleString() : ""]
        .forEach(function (v) { tr.appendChild(el("td", v)); });
      const actions = el("td", null, "actions-cell");
      const select = document.createElement("select");
      select.setAttribute("aria-label", "Download format for " + item.filename);
      DOWNLOAD_FORMATS.forEach(function (fmt) {
        const opt = el("option", fmt.toUpperCase());
        opt.value = fmt;
        select.appendChild(opt);
      });
      const dl = el("a", "Download", "button button-small button-secondary");
      dl.href = "/api/imports/" + item.id + "/download?format=csv";
      dl.setAttribute("download", "");
      select.addEventListener("change", function () {
        dl.href = "/api/imports/" + item.id + "/download?format=" + select.value;
      });
      const del = el("button", "Delete", "button button-small button-danger");
      del.type = "button";
      del.addEventListener("click", function () { deleteImport(item, del); });
      actions.appendChild(select);
      actions.appendChild(dl);
      actions.appendChild(del);
      tr.appendChild(actions);
      table.appendChild(tr);
    });
    const wrap = el("div", null, "table-wrap");
    wrap.appendChild(table);
    box.appendChild(wrap);
  } catch (err) {
    box.textContent = err.message;
  }
}

async function deleteImport(item, button) {
  if (!window.confirm("Delete import \"" + item.filename + "\" and its " +
      item.row_count + " reading(s)? This cannot be undone.")) return;
  button.disabled = true;
  button.textContent = "Deleting...";
  try {
    const data = await api("/api/imports/" + item.id, { method: "DELETE" });
    const delStatus = document.getElementById("delete-status");
    if (delStatus) delStatus.textContent =
      "✅ Deleted " + item.filename + " (" + data.readings_deleted +
      " reading(s) removed).";
    await refreshDashboard();
  } catch (err) {
    const delStatus2 = document.getElementById("delete-status");
    if (delStatus2) delStatus2.textContent = "❌ " + err.message;
    button.disabled = false;
    button.textContent = "Delete";
  }
}

async function deleteAllData() {
  const typed = window.prompt(
    "This permanently deletes ALL your imports and readings. " +
    "Type DELETE to confirm:");
  if (typed !== "DELETE") return;
  const button = document.getElementById("delete-all-button");
  const status = document.getElementById("delete-status");
  button.disabled = true;
  button.textContent = "⏳ Deleting all my data...";
  try {
    const data = await api("/api/my-data", {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: "DELETE" }),
    });
    status.textContent = "✅ Deleted " + data.imports_deleted +
      " import(s) and " + data.readings_deleted + " reading(s).";
    await refreshDashboard();
  } catch (err) {
    status.textContent = "❌ " + err.message;
  } finally {
    button.disabled = false;
    button.textContent = "Delete all my imported data";
  }
}

async function loadInsights() {
  const box = document.getElementById("insights");
  if (!box) return;
  try {
    const data = await api("/api/insights");
    box.textContent = "";
    box.classList.remove("muted");
    if (data.ai_summary) {
      const card = el("div", null, "insight-card");
      card.appendChild(el("h3", "AI summary"));
      card.appendChild(el("p", data.ai_summary));
      box.appendChild(card);
    }
    (data.insights || []).forEach(function (insight) {
      const card = el("div", null, "insight-card");
      card.appendChild(el("h3", insight.title));
      card.appendChild(el("p", insight.body));
      box.appendChild(card);
    });
    (data.warnings || []).forEach(function (warning) {
      box.appendChild(el("p", "⚠️ " + warning, "warning-list"));
    });
    box.appendChild(el("p", data.note || "", "muted"));
  } catch (err) {
    box.textContent = err.message;
  }
}

const SUGGESTED_QUESTIONS = [
  "Summarize my data",
  "How much energy have I generated?",
  "Which plant is best?",
  "Any alerts for my data?",
  "Predict my energy generation",
  "Any anomalies in my data?",
  "What is irradiance?",
  "How do I download a report?",
];

function addChatMessage(who, text) {
  const chat = document.getElementById("help-chat");
  if (!chat) return;
  const bubble = el("div", null, "chat-bubble chat-" + who);
  bubble.appendChild(el("strong", who === "user" ? "You: " : "🤖 Assistant: "));
  bubble.appendChild(el("span", text));
  chat.appendChild(bubble);
  chat.scrollTop = chat.scrollHeight;
}

function renderSuggestions(questions) {
  const box = document.getElementById("help-suggestions");
  if (!box) return;
  box.textContent = "";
  (questions || SUGGESTED_QUESTIONS).forEach(function (q) {
    const chip = el("button", q, "button button-small button-secondary help-chip");
    chip.type = "button";
    chip.addEventListener("click", function () {
      document.getElementById("help-question").value = q;
      askHelp();
    });
    box.appendChild(chip);
  });
}

async function askHelp() {
  const input = document.getElementById("help-question");
  const answer = document.getElementById("help-answer");
  const button = document.getElementById("help-button");
  const question = input.value.trim();
  if (!question) { answer.textContent = "Please type a question."; return; }
  addChatMessage("user", question);
  input.value = "";
  answer.textContent = "Thinking...";
  if (button) button.disabled = true;
  try {
    const data = await api("/api/help", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: question }),
    });
    addChatMessage("assistant", data.answer);
    answer.textContent = (data.assistant || "Built-in AI assistant") +
      " · " + (data.note || "");
    if (data.suggestions) renderSuggestions(data.suggestions);
  } catch (err) {
    addChatMessage("assistant", "❌ " + err.message);
    answer.textContent = err.message;
  } finally {
    if (button) button.disabled = false;
    input.focus();
  }
}

document.addEventListener("DOMContentLoaded", function () {
  const input = document.getElementById("file-input");
  const zone = document.getElementById("drop-zone");
  if (input) {
    input.addEventListener("change", function () {
      if (input.files.length) chooseFile(input.files[0]);
    });
  }
  if (zone) {
    ["dragenter", "dragover"].forEach(function (eventName) {
      zone.addEventListener(eventName, function (event) {
        event.preventDefault(); zone.classList.add("dragging");
      });
    });
    ["dragleave", "drop"].forEach(function (eventName) {
      zone.addEventListener(eventName, function (event) {
        event.preventDefault(); zone.classList.remove("dragging");
      });
    });
    zone.addEventListener("keydown", function (event) {
      if ((event.key === "Enter" || event.key === " ") && input) {
        event.preventDefault(); input.click();
      }
    });
    zone.addEventListener("drop", function (event) {
      const files = event.dataTransfer.files;
      if (files.length) chooseFile(files[0]);
    });
  }
  const confirm = document.getElementById("confirm-button");
  if (confirm) confirm.addEventListener("click", confirmImport);
  const analyse = document.getElementById("analyse-button");
  if (analyse) analyse.addEventListener("click", function () {
    if (selectedFile) uploadFile(selectedFile);
  });
  const remove = document.getElementById("remove-file-button");
  if (remove) remove.addEventListener("click", clearChosenFile);
  const clearPreview = document.getElementById("clear-preview-button");
  if (clearPreview) clearPreview.addEventListener("click", clearChosenFile);
  ["confirm-checkbox", "solar-ack-checkbox"].forEach(function (id) {
    const box = document.getElementById(id);
    if (box) box.addEventListener("change", updateVerifiedState);
  });
  const deleteAll = document.getElementById("delete-all-button");
  if (deleteAll) deleteAll.addEventListener("click", deleteAllData);
  const helpButton = document.getElementById("help-button");
  if (helpButton) helpButton.addEventListener("click", askHelp);
  const insightsRefresh = document.getElementById("insights-refresh-button");
  if (insightsRefresh) insightsRefresh.addEventListener("click", loadInsights);
  const helpClear = document.getElementById("help-clear-button");
  if (helpClear) helpClear.addEventListener("click", function () {
    document.getElementById("help-chat").textContent = "";
    document.getElementById("help-answer").textContent = "";
  });
  const alertsRefresh = document.getElementById("alerts-refresh-button");
  if (alertsRefresh) alertsRefresh.addEventListener("click", loadAlerts);
  const alertsRestore = document.getElementById("alerts-restore-button");
  if (alertsRestore) alertsRestore.addEventListener("click", restoreAlerts);
  const predictionForm = document.getElementById("prediction-form");
  if (predictionForm) predictionForm.addEventListener("submit", submitPrediction);
  renderSuggestions(SUGGESTED_QUESTIONS);
  const helpInput = document.getElementById("help-question");
  if (helpInput) helpInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") askHelp();
  });
  refreshDashboard();
});
