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
      " row(s) into your account. Analytics and history updated below.");
    setStep(4);
    await Promise.all([loadAnalytics(), loadHistory(), loadInsights()]);
  } catch (err) {
    status.textContent = "❌ " + err.message;
    button.textContent = originalLabel;
    updateVerifiedState();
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
    renderChart(data.series || []);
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
    document.getElementById("delete-status").textContent =
      "✅ Deleted " + item.filename + " (" + data.readings_deleted +
      " reading(s) removed).";
    await Promise.all([loadAnalytics(), loadHistory(), loadInsights()]);
  } catch (err) {
    document.getElementById("delete-status").textContent = "❌ " + err.message;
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
    await Promise.all([loadAnalytics(), loadHistory(), loadInsights()]);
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
  "Which location is best?",
  "Any anomalies in my data?",
  "What is irradiance?",
  "How do I download my data?",
  "How do I delete an import?",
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
  renderSuggestions(SUGGESTED_QUESTIONS);
  const helpInput = document.getElementById("help-question");
  if (helpInput) helpInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") askHelp();
  });
  loadAnalytics();
  loadHistory();
  loadInsights();
});
