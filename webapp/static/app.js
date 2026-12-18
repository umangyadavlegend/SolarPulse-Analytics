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

async function uploadFile(file) {
  const status = document.getElementById("upload-status");
  status.textContent = "Uploading and extracting " + file.name + " ...";
  const form = new FormData();
  form.append("file", file);
  try {
    const data = await api("/api/imports/upload", { method: "POST", body: form });
    currentPreview = data;
    status.textContent = "";
    renderPreview(data);
  } catch (err) {
    status.textContent = err.message;
  }
}

function renderPreview(data) {
  const box = document.getElementById("preview");
  box.hidden = false;
  document.getElementById("preview-title").textContent =
    "Extraction preview: " + data.filename;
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

  const textBox = document.getElementById("preview-text");
  if (data.text_preview) {
    textBox.hidden = false;
    textBox.textContent = data.text_preview;
  } else {
    textBox.hidden = true;
  }

  document.getElementById("confirm-checkbox").checked = false;
  const button = document.getElementById("confirm-button");
  button.disabled = !data.importable;
  button.textContent = data.importable
    ? "Confirm import"
    : "This file cannot be imported into analytics";
}

async function confirmImport() {
  const status = document.getElementById("upload-status");
  if (!currentPreview) return;
  if (!document.getElementById("confirm-checkbox").checked) {
    status.textContent =
      "Please review the data and tick the confirmation box first.";
    return;
  }
  const rows = currentPreview.rows.map(function (row) {
    return Object.assign({}, row);
  });
  document.querySelectorAll("#preview-table td input").forEach(function (input) {
    rows[Number(input.dataset.row)][input.dataset.col] = input.value;
  });
  status.textContent = "Importing verified data ...";
  try {
    const data = await api(
      "/api/imports/" + currentPreview.pending_id + "/confirm",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_confirmed: true, rows: rows }),
      });
    status.textContent = "Imported " + data.rows_imported +
      " verified row(s) into your account.";
    document.getElementById("preview").hidden = true;
    currentPreview = null;
    await Promise.all([loadAnalytics(), loadHistory()]);
  } catch (err) {
    status.textContent = err.message;
  }
}

function renderChart(series) {
  const chart = document.getElementById("chart");
  chart.textContent = "";
  if (!series.length) return;
  const width = 900, height = 260, pad = 36;
  const max = Math.max.apply(null, series.map(function (p) { return p.power_w; })) || 1;
  const stepX = series.length > 1 ? (width - 2 * pad) / (series.length - 1) : 0;
  const points = series.map(function (p, i) {
    const x = pad + i * stepX;
    const y = height - pad - (p.power_w / max) * (height - 2 * pad);
    return x.toFixed(1) + "," + y.toFixed(1);
  }).join(" ");
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 " + width + " " + height);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Line chart of power output over time");
  const axis = document.createElementNS(svgNS, "line");
  axis.setAttribute("x1", pad); axis.setAttribute("x2", width - pad);
  axis.setAttribute("y1", height - pad); axis.setAttribute("y2", height - pad);
  axis.setAttribute("stroke", "#cbd5e1");
  svg.appendChild(axis);
  const line = document.createElementNS(svgNS, "polyline");
  line.setAttribute("points", points);
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "#d97706");
  line.setAttribute("stroke-width", "2.5");
  svg.appendChild(line);
  const label = document.createElementNS(svgNS, "text");
  label.setAttribute("x", pad); label.setAttribute("y", 20);
  label.setAttribute("fill", "#64748b"); label.setAttribute("font-size", "13");
  label.textContent = "Power output (W), peak " + max.toFixed(1) + " W";
  svg.appendChild(label);
  chart.appendChild(svg);
}

async function loadAnalytics() {
  try {
    const data = await api("/api/analytics");
    const empty = document.getElementById("analytics-empty");
    const box = document.getElementById("analytics");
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
    renderChart(data.series || []);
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
  const box = document.getElementById("history");
  try {
    const data = await api("/api/history");
    if (!data.imports.length) {
      box.textContent = "No imports yet.";
      return;
    }
    box.textContent = "";
    const table = el("table");
    const head = el("tr");
    ["File", "Format", "Classification", "Rows", "Status", "When"]
      .forEach(function (h) { head.appendChild(el("th", h)); });
    table.appendChild(head);
    data.imports.forEach(function (item) {
      const tr = el("tr");
      [item.filename, item.detected_format,
       item.category.replace(/_/g, " "), item.row_count, item.status,
       item.created_at ? new Date(item.created_at).toLocaleString() : ""]
        .forEach(function (v) { tr.appendChild(el("td", v)); });
      table.appendChild(tr);
    });
    const wrap = el("div", null, "table-wrap");
    wrap.appendChild(table);
    box.appendChild(wrap);
  } catch (err) {
    box.textContent = err.message;
  }
}

document.addEventListener("DOMContentLoaded", function () {
  const input = document.getElementById("file-input");
  const zone = document.getElementById("drop-zone");
  if (input) {
    input.addEventListener("change", function () {
      if (input.files.length) uploadFile(input.files[0]);
      input.value = "";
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
    zone.addEventListener("drop", function (event) {
      const files = event.dataTransfer.files;
      if (files.length) uploadFile(files[0]);
    });
  }
  const confirm = document.getElementById("confirm-button");
  if (confirm) confirm.addEventListener("click", confirmImport);
  loadAnalytics();
  loadHistory();
});
