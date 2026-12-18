"use strict";
/* Innovative features UI: Solar Twin, impact, health, map,
   leaderboard, recommendations, forecast, photo analysis, voice.
   Uses api()/el() from app.js. Everything shown comes from the
   signed-in user's verified data or labelled estimates. */

function inr(value) {
  return "₹" + Number(value || 0).toLocaleString("en-IN",
    { maximumFractionDigits: 2 });
}
function num(value, digits) {
  if (value === null || value === undefined) return "—";
  return Number(value).toLocaleString("en-IN",
    { maximumFractionDigits: digits === undefined ? 2 : digits });
}
function kpiCard(label, value, sub) {
  const card = el("div", null, "kpi");
  card.appendChild(el("div", label, "kpi-label"));
  const val = el("div", value, "kpi-value");
  card.appendChild(val);
  if (sub) card.appendChild(el("div", sub, "muted"));
  return card;
}
function animateCounter(node, target, formatter) {
  const start = performance.now();
  const duration = 900;
  function frame(now) {
    const t = Math.min((now - start) / duration, 1);
    node.textContent = formatter(target * (1 - Math.pow(1 - t, 3)));
    if (t < 1) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

/* ---------------- Solar Twin simulator ---------------- */
const SIM_FIELDS = ["additional_panels_pct", "tilt_change_deg",
  "soiling_pct", "cloud_cover_pct", "temperature_change_c"];
let simTimer = null;

async function runSimulation() {
  const result = document.getElementById("twin-result");
  const baselineBox = document.getElementById("twin-baseline");
  if (!result) return;
  const payload = { cleaning: document.getElementById("sim-cleaning").checked };
  SIM_FIELDS.forEach(function (field) {
    payload[field] = Number(document.getElementById("sim-" + field).value);
  });
  const manual = document.getElementById("sim-manual_baseline_kwh").value;
  if (manual !== "") payload.manual_baseline_kwh = Number(manual);
  try {
    const data = await api("/api/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!data.ok) {
      baselineBox.textContent = data.message;
      result.textContent = "";
      return;
    }
    baselineBox.textContent = "Baseline: " + num(data.baseline.daily_kwh) +
      " kWh/day (" + data.baseline_source + "). Tariff " +
      inr(data.tariff_inr_per_kwh) + "/kWh.";
    result.textContent = "";
    const grid = el("div", null, "kpis");
    grid.appendChild(kpiCard("Baseline daily",
      num(data.baseline.daily_kwh) + " kWh",
      num(data.baseline.monthly_kwh) + " kWh/month · " +
      inr(data.baseline.monthly_value_inr) + "/month"));
    grid.appendChild(kpiCard("Scenario daily",
      num(data.scenario.daily_kwh) + " kWh",
      num(data.scenario.monthly_kwh) + " kWh/month · " +
      inr(data.scenario.monthly_value_inr) + "/month"));
    const delta = data.scenario.delta_pct;
    grid.appendChild(kpiCard("Change",
      (delta >= 0 ? "+" : "") + num(delta, 1) + "%",
      (data.scenario.delta_daily_kwh >= 0 ? "+" : "") +
      num(data.scenario.delta_daily_kwh) + " kWh/day · " +
      (data.scenario.delta_monthly_inr >= 0 ? "+" : "") +
      inr(data.scenario.delta_monthly_inr) + "/month"));
    result.appendChild(grid);
    // Mini comparison bars
    const maxVal = Math.max(data.baseline.daily_kwh,
      data.scenario.daily_kwh, 0.001);
    [["Baseline", data.baseline.daily_kwh, "sim-bar-base"],
     ["Scenario", data.scenario.daily_kwh, "sim-bar-scenario"]]
      .forEach(function (row) {
        const wrap = el("div", null, "sim-bar-row");
        wrap.appendChild(el("span", row[0], "sim-bar-label"));
        const track = el("div", null, "sim-bar-track");
        const fill = el("div", null, "sim-bar-fill " + row[2]);
        fill.style.width = (100 * row[1] / maxVal) + "%";
        track.appendChild(fill);
        wrap.appendChild(track);
        wrap.appendChild(el("span", num(row[1]) + " kWh/day"));
        result.appendChild(wrap);
      });
    result.appendChild(el("p", data.note, "muted"));
    const formulas = document.getElementById("twin-formulas");
    formulas.textContent = "";
    const list = el("ul");
    data.formulas.forEach(function (f) { list.appendChild(el("li", f)); });
    formulas.appendChild(list);
  } catch (err) {
    result.textContent = "❌ " + err.message;
  }
}
function queueSimulation() {
  if (!document.getElementById("twin")) return;
  document.getElementById("sim-panels-value").textContent =
    document.getElementById("sim-additional_panels_pct").value + "%";
  document.getElementById("sim-tilt-value").textContent =
    document.getElementById("sim-tilt_change_deg").value + "°";
  document.getElementById("sim-soiling-value").textContent =
    document.getElementById("sim-soiling_pct").value + "%";
  document.getElementById("sim-cloud-value").textContent =
    document.getElementById("sim-cloud_cover_pct").value + "%";
  document.getElementById("sim-temp-value").textContent =
    document.getElementById("sim-temperature_change_c").value + "°C";
  clearTimeout(simTimer);
  simTimer = setTimeout(runSimulation, 250);
}

/* ---------------- Carbon + money impact ---------------- */
let lastImpact = null;
async function loadImpact() {
  const body = document.getElementById("impact-body");
  if (!body) return;
  try {
    const data = await api("/api/impact");
    lastImpact = data;
    document.getElementById("impact-tariff").value =
      data.settings.tariff_inr_per_kwh;
    document.getElementById("impact-co2").value =
      data.settings.co2_kg_per_kwh;
    body.textContent = "";
    if (!data.ok) {
      body.appendChild(el("p", data.message));
      return;
    }
    const grid = el("div", null, "kpis");
    const cards = [
      ["☀️ Energy generated", data.total_energy_kwh,
        function (v) { return num(v) + " kWh"; }, "verified total"],
      ["🌍 CO₂ avoided", data.co2_avoided_kg,
        function (v) { return num(v, 1) + " kg"; },
        num(data.co2_avoided_tonnes, 3) + " tonnes"],
      ["🌳 Trees equivalent", data.trees_equivalent,
        function (v) { return num(v, 1); }, "for one year"],
      ["🏠 Homes powered", data.homes_powered_year_equiv,
        function (v) { return num(v, 2); }, "home-years (assumption)"],
      ["💰 Money saved", data.money_saved_inr,
        function (v) { return inr(v); },
        "at " + inr(data.settings.tariff_inr_per_kwh) + "/kWh"],
    ];
    cards.forEach(function (card) {
      const node = kpiCard(card[0], "0", card[3]);
      grid.appendChild(node);
      animateCounter(node.querySelector(".kpi-value"), card[1], card[2]);
    });
    body.appendChild(grid);
    const details = el("details", null, "chart-data");
    details.appendChild(el("summary", "Assumptions"));
    const list = el("ul");
    data.assumptions.forEach(function (a) {
      list.appendChild(el("li", a));
    });
    details.appendChild(list);
    body.appendChild(details);
    body.appendChild(el("p", data.note, "muted"));
  } catch (err) {
    body.textContent = "❌ " + err.message;
  }
}
function downloadAchievementCard() {
  const status = document.getElementById("impact-status");
  if (!lastImpact || !lastImpact.ok) {
    status.textContent = "Import verified energy data first, then " +
      "your achievement card can be created.";
    return;
  }
  const canvas = document.createElement("canvas");
  canvas.width = 1200; canvas.height = 630;
  const ctx = canvas.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 1200, 630);
  grad.addColorStop(0, "#0b1226"); grad.addColorStop(1, "#7c2d12");
  ctx.fillStyle = grad; ctx.fillRect(0, 0, 1200, 630);
  ctx.fillStyle = "#f59e0b";
  ctx.beginPath(); ctx.arc(1050, 110, 70, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 54px system-ui, sans-serif";
  ctx.fillText("☀️ SolarPulse Achievement", 60, 110);
  ctx.font = "34px system-ui, sans-serif";
  const lines = [
    "Energy generated: " + num(lastImpact.total_energy_kwh) + " kWh",
    "CO₂ avoided: " + num(lastImpact.co2_avoided_kg, 1) + " kg",
    "Trees equivalent: " + num(lastImpact.trees_equivalent, 1),
    "Money saved: " + inr(lastImpact.money_saved_inr),
  ];
  lines.forEach(function (line, i) {
    ctx.fillText(line, 60, 220 + i * 70);
  });
  ctx.font = "24px system-ui, sans-serif";
  ctx.fillStyle = "#cbd5e1";
  ctx.fillText("Verified data only · assumptions stated in SolarPulse",
    60, 560);
  const a = document.createElement("a");
  a.href = canvas.toDataURL("image/png");
  a.download = "solarpulse-achievement.png";
  a.click();
  status.textContent = "Achievement card downloaded 🎉";
}

/* ---------------- Panel health ---------------- */
async function loadHealth() {
  const body = document.getElementById("health-body");
  const plantListOnly = document.getElementById("photo-plant-list");
  if (!body && !plantListOnly) return;
  try {
    const data = await api("/api/health-scores");
    if (!body) {
      /* Photo page: only populate the plant datalist. */
      if (data.ok && plantListOnly) {
        plantListOnly.textContent = "";
        data.groups.forEach(function (g) {
          const opt = document.createElement("option");
          opt.value = g.name;
          plantListOnly.appendChild(opt);
        });
      }
      return;
    }
    body.textContent = "";
    if (!data.ok) { body.appendChild(el("p", data.message)); return; }
    const grid = el("div", null, "health-grid");
    const plantList = document.getElementById("photo-plant-list");
    if (plantList) plantList.textContent = "";
    data.groups.forEach(function (g) {
      const card = el("div", null, "health-card");
      const head = el("div", null, "health-head");
      head.appendChild(el("strong", g.name));
      head.appendChild(el("span", g.score + "/100 · " + g.grade,
        "health-grade grade-" + g.grade));
      card.appendChild(head);
      const track = el("div", null, "sim-bar-track");
      const fill = el("div", null, "sim-bar-fill health-fill");
      fill.style.width = g.score + "%";
      track.appendChild(fill);
      card.appendChild(track);
      if (g.location) card.appendChild(el("p", "📍 " + g.location, "muted"));
      const reasons = el("ul");
      g.reasons.forEach(function (r) { reasons.appendChild(el("li", r)); });
      card.appendChild(reasons);
      const actions = el("ul", null, "health-actions");
      g.actions.forEach(function (a) {
        actions.appendChild(el("li", "→ " + a));
      });
      card.appendChild(actions);
      if (g.confidence !== "normal") {
        card.appendChild(el("p", "Confidence: " + g.confidence, "muted"));
      }
      grid.appendChild(card);
      if (plantList) {
        const opt = document.createElement("option");
        opt.value = g.name;
        plantList.appendChild(opt);
      }
    });
    body.appendChild(grid);
    body.appendChild(el("p", data.method, "muted"));
  } catch (err) {
    body.textContent = "❌ " + err.message;
  }
}

/* ---------------- Plant map ---------------- */
// Stylised India outline as [lon, lat] points (approximate silhouette).
const INDIA_OUTLINE = [
  [68.2, 23.7], [69.5, 22.2], [70.2, 20.7], [72.6, 19.0], [72.9, 18.9],
  [73.5, 16.0], [74.8, 13.3], [76.0, 10.3], [77.4, 8.1], [78.2, 9.2],
  [79.3, 10.3], [80.3, 13.4], [80.3, 15.9], [82.3, 16.5], [84.9, 18.3],
  [86.4, 20.1], [87.0, 21.6], [88.1, 21.7], [89.0, 22.2], [88.4, 23.8],
  [88.0, 25.2], [88.1, 26.6], [89.6, 26.3], [92.0, 26.9], [94.7, 27.9],
  [96.2, 29.4], [97.4, 28.2], [95.0, 27.0], [94.6, 24.0], [92.3, 23.9],
  [92.3, 21.9], [91.0, 22.9], [88.9, 24.0], [87.9, 26.4], [84.9, 27.3],
  [81.0, 28.2], [79.2, 30.7], [78.0, 32.5], [77.6, 34.6], [74.8, 34.5],
  [74.0, 33.0], [72.6, 31.0], [70.1, 29.0], [69.6, 27.0], [68.9, 24.7],
];
async function loadMap() {
  const body = document.getElementById("map-body");
  if (!body) return;
  try {
    const data = await api("/api/map");
    body.textContent = "";
    const unknown = document.getElementById("map-unknown");
    unknown.textContent = "";
    if (!data.markers.length && !data.unknown_locations.length) {
      body.appendChild(el("p",
        "No plant locations yet. Import data with a Location " +
        "column (e.g. Bhopal, Chennai, Lucknow) to see your map."));
      return;
    }
    const W = 520, H = 560, b = data.bounds;
    function x(lon) { return (lon - b.lon_min) / (b.lon_max - b.lon_min) * W; }
    function y(lat) { return H - (lat - b.lat_min) / (b.lat_max - b.lat_min) * H; }
    const svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H,
      "class": "plant-map", role: "img",
      "aria-label": "Stylised map of India with plant markers" });
    const points = INDIA_OUTLINE.map(function (p) {
      return x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1);
    }).join(" ");
    svg.appendChild(svgEl("polygon", { points: points,
      "class": "india-shape" }));
    data.markers.forEach(function (m) {
      const circle = svgEl("circle", {
        cx: x(m.lon), cy: y(m.lat), r: 11,
        "class": "map-marker marker-" + m.performance,
        tabindex: "0", role: "button",
        "aria-label": m.name + " at " + (m.location || ""),
      });
      circle.appendChild(svgEl("title", {},
        m.name + " · " + (m.location || "") + " · " +
        num(m.avg_daily_energy_kwh) + " kWh/day"));
      function show() {
        const details = document.getElementById("map-details");
        details.textContent = "";
        const card = el("div", null, "map-detail-card");
        card.appendChild(el("strong",
          "📍 " + m.name + (m.location ? " — " + m.location : "")));
        card.appendChild(el("p",
          "Average " + num(m.avg_daily_energy_kwh) + " kWh/day · " +
          "total " + num(m.total_energy_kwh) + " kWh · efficiency " +
          num(m.avg_efficiency_pct, 1) + "% · health " +
          (m.health_score === null ? "—"
            : m.health_score + "/100 (" + m.health_grade + ")") +
          " · performance: " + m.performance));
        details.appendChild(card);
      }
      circle.addEventListener("click", show);
      circle.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault(); show();
        }
      });
      svg.appendChild(circle);
      svg.appendChild(svgEl("text", {
        x: x(m.lon) + 14, y: y(m.lat) + 4, "class": "map-label",
      }, m.location || m.name));
    });
    body.appendChild(svg);
    const legend = el("p", null, "muted");
    legend.textContent = "🟢 good · 🟡 average · 🔴 needs attention · " +
      "⚪ unknown — compared with your fleet median. " + data.note;
    body.appendChild(legend);
    if (data.unknown_locations.length) {
      unknown.appendChild(el("p",
        "Not on the map (location not in built-in city list): " +
        data.unknown_locations.map(function (u) {
          return u.name + (u.location ? " (" + u.location + ")" : "");
        }).join(", ")));
    }
  } catch (err) {
    body.textContent = "❌ " + err.message;
  }
}

/* ---------------- Leaderboard ---------------- */
async function loadLeaderboard() {
  const body = document.getElementById("leaderboard-body");
  if (!body) return;
  try {
    const data = await api("/api/leaderboard");
    body.textContent = "";
    if (!data.ok) { body.appendChild(el("p", data.message)); return; }
    if (data.weekly_champion) {
      body.appendChild(el("p",
        "👑 Weekly champion: " + data.weekly_champion.name + " — " +
        num(data.weekly_champion.week_energy_kwh) + " kWh (" +
        data.weekly_champion.period + ")", "champion-banner"));
    }
    const wrap = el("div", null, "table-wrap");
    const table = el("table");
    const head = el("tr");
    ["Rank", "Plant", "Avg kWh/day", "Total kWh", "Efficiency",
     "Health", "🔥 Streak", "Badges"].forEach(function (h) {
      head.appendChild(el("th", h));
    });
    table.appendChild(head);
    data.entries.forEach(function (e) {
      const row = el("tr");
      [e.medal || ("#" + e.rank),
       e.name + (e.location ? " (" + e.location + ")" : ""),
       num(e.avg_daily_energy_kwh), num(e.total_energy_kwh),
       e.avg_efficiency_pct === null ? "—"
         : num(e.avg_efficiency_pct, 1) + "%",
       e.health_score === null ? "—"
         : e.health_score + " (" + e.health_grade + ")",
       e.good_day_streak + " day(s)",
       e.badges.join(" ") || "—"].forEach(function (cell) {
        row.appendChild(el("td", cell));
      });
      table.appendChild(row);
    });
    wrap.appendChild(table);
    body.appendChild(wrap);
    body.appendChild(el("p", data.method, "muted"));
  } catch (err) {
    body.textContent = "❌ " + err.message;
  }
}

/* ---------------- Recommendations ---------------- */
async function loadRecommendations() {
  const body = document.getElementById("recommendations-body");
  if (!body) return;
  try {
    const data = await api("/api/recommendations");
    body.textContent = "";
    if (!data.ok) { body.appendChild(el("p", data.message)); return; }
    data.recommendations.forEach(function (r) {
      const card = el("div", null, "rec-card");
      card.appendChild(el("strong",
        r.priority + ". " + r.title));
      card.appendChild(el("p", r.detail));
      const meta = el("p", null, "muted");
      meta.textContent =
        (r.estimated_gain_kwh_per_day
          ? "Estimated gain: +" + num(r.estimated_gain_kwh_per_day) +
            " kWh/day (" + inr(r.estimated_gain_inr_per_month) +
            "/month) · "
          : "No energy gain claimed · ") +
        "Effort: " + r.effort + " · Confidence: " + r.confidence;
      card.appendChild(meta);
      card.appendChild(el("p", "Method: " + r.method, "muted"));
      if (r.link) {
        const a = el("a", "Open Solar Twin →", "button button-small");
        a.href = r.link;
        card.appendChild(a);
      }
      body.appendChild(card);
    });
    body.appendChild(el("p", data.note, "muted"));
  } catch (err) {
    body.textContent = "❌ " + err.message;
  }
}

/* ---------------- Weather forecast ---------------- */
async function loadForecast(city) {
  const body = document.getElementById("forecast-body");
  if (!body) return;
  body.textContent = "Fetching forecast…";
  try {
    const data = await api("/api/forecast" +
      (city ? "?city=" + encodeURIComponent(city) : ""));
    body.textContent = "";
    if (!data.locations || !data.locations.length) {
      body.appendChild(el("p", data.message || "No forecast available."));
      return;
    }
    const grid = el("div", null, "health-grid");
    data.locations.forEach(function (loc) {
      const card = el("div", null, "health-card");
      card.appendChild(el("strong",
        "📍 " + (loc.location || loc.name)));
      if (!loc.available) {
        card.appendChild(el("p", loc.message));
      } else {
        const w = loc.weather;
        card.appendChild(el("p",
          "Tomorrow (" + w.date + "): irradiance ~" +
          num(w.irradiance_w_m2, 0) + " W/m² daylight avg (peak " +
          num(w.peak_irradiance_w_m2, 0) + "), " +
          num(w.temperature_c, 1) + "°C, humidity " +
          num(w.humidity_pct, 0) + "%, wind " +
          num(w.wind_speed_ms, 1) + " m/s, cloud " +
          num(w.cloud_cover_pct, 0) + "%, ~" + w.sunshine_hours +
          " sunshine hours."));
        if (loc.prediction) {
          card.appendChild(el("p",
            "🔮 Predicted generation: " + num(loc.prediction.value) +
            " " + loc.prediction.unit + " (range " +
            num(loc.prediction.low) + "–" + num(loc.prediction.high) +
            " " + loc.prediction.unit + ")", "forecast-prediction"));
          card.appendChild(el("p", loc.prediction.basis, "muted"));
        } else if (loc.prediction_note) {
          card.appendChild(el("p", loc.prediction_note, "muted"));
        }
      }
      grid.appendChild(card);
    });
    body.appendChild(grid);
    body.appendChild(el("p", data.note, "muted"));
  } catch (err) {
    body.textContent = "❌ " + err.message;
  }
}

/* ---------------- Panel photo analysis ---------------- */
function renderPhotoResult(container, result) {
  container.textContent = "";
  const card = el("div", null, "health-card");
  card.appendChild(el("strong",
    "Visual score: " + result.visual_score + "/100 — " +
    result.verdict));
  const m = result.metrics;
  card.appendChild(el("p",
    "Dust-like colour " + m.dust_like_pct + "% · dark/shaded " +
    m.dark_region_pct + "% · blue panel " + m.blue_panel_pct +
    "% · brightness " + m.brightness + " · contrast " + m.contrast +
    " · sharpness " + m.sharpness + (m.blurry ? " (blurry)" : "") +
    " · " + result.width + "×" + result.height + " px"));
  const list = el("ul");
  result.recommendations.forEach(function (r) {
    list.appendChild(el("li", "→ " + r));
  });
  card.appendChild(list);
  card.appendChild(el("p", result.method, "muted"));
  card.appendChild(el("p", "⚠️ " + result.disclaimer, "muted"));
  container.appendChild(card);
}
async function loadPhotoHistory() {
  const body = document.getElementById("photo-history");
  if (!body) return;
  try {
    const data = await api("/api/photo-analysis");
    body.textContent = "";
    if (!data.history.length) {
      body.appendChild(el("p",
        "No photo analyses yet. " + data.note));
      return;
    }
    data.history.forEach(function (item) {
      const row = el("p");
      row.textContent = "📸 " + (item.plant || "Panel") + " · " +
        item.filename + " · score " +
        (item.result.visual_score ?? "—") + "/100 · " +
        (item.result.verdict || "") + " · " +
        (item.created_at || "").slice(0, 10);
      body.appendChild(row);
    });
    body.appendChild(el("p", data.note, "muted"));
  } catch (err) {
    body.textContent = "❌ " + err.message;
  }
}
async function submitPhoto(event) {
  event.preventDefault();
  const status = document.getElementById("photo-status");
  const input = document.getElementById("photo-input");
  const button = document.getElementById("photo-button");
  if (!input.files.length) {
    status.textContent = "Please choose a panel photo first.";
    return;
  }
  const form = new FormData();
  form.append("photo", input.files[0]);
  form.append("plant", document.getElementById("photo-plant").value);
  button.disabled = true;
  status.textContent = "Analysing photo…";
  try {
    const data = await api("/api/photo-analysis",
      { method: "POST", body: form });
    renderPhotoResult(document.getElementById("photo-result"), data);
    status.textContent = "✅ Analysis complete. Photo not stored.";
    loadPhotoHistory();
  } catch (err) {
    status.textContent = "❌ " + err.message;
  } finally {
    button.disabled = false;
  }
}

/* ---------------- Voice AI ---------------- */
let speakAnswers = false;
function speak(text) {
  if (!speakAnswers || !("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = "en-IN";
  window.speechSynthesis.speak(utterance);
}
function setupVoice() {
  const voiceButton = document.getElementById("voice-button");
  const speakToggle = document.getElementById("speak-toggle");
  const status = document.getElementById("voice-status");
  if (!voiceButton) return;
  const Recognition = window.SpeechRecognition ||
    window.webkitSpeechRecognition;
  if (!Recognition) {
    voiceButton.addEventListener("click", function () {
      status.textContent = "🎙️ Voice input is not supported in " +
        "this browser — try Chrome. Typing works everywhere.";
    });
  } else {
    let listening = false;
    voiceButton.addEventListener("click", function () {
      if (listening) return;
      const recognition = new Recognition();
      recognition.lang = "en-IN";
      recognition.interimResults = false;
      listening = true;
      voiceButton.setAttribute("aria-pressed", "true");
      status.textContent = "🎙️ Listening… speak your question.";
      recognition.onresult = function (event) {
        const transcript = event.results[0][0].transcript;
        document.getElementById("help-question").value = transcript;
        status.textContent = "Heard: “" + transcript + "”";
        askHelp();
      };
      recognition.onerror = function (event) {
        status.textContent = "🎙️ Voice error (" + event.error +
          "). Check microphone permission, or type instead.";
      };
      recognition.onend = function () {
        listening = false;
        voiceButton.setAttribute("aria-pressed", "false");
      };
      recognition.start();
    });
  }
  if (speakToggle) {
    speakToggle.addEventListener("click", function () {
      speakAnswers = !speakAnswers;
      speakToggle.setAttribute("aria-pressed", String(speakAnswers));
      speakToggle.textContent = speakAnswers
        ? "🔊 Speak: on" : "🔇 Speak: off";
      if (!speakAnswers && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
      status.textContent = speakAnswers
        ? "Answers will be spoken aloud."
        : "Spoken answers off.";
    });
  }
  // Speak assistant answers when they appear in the chat.
  const chat = document.getElementById("help-chat");
  if (chat && "MutationObserver" in window) {
    new MutationObserver(function (mutations) {
      mutations.forEach(function (mutation) {
        mutation.addedNodes.forEach(function (node) {
          if (node.classList &&
              node.classList.contains("chat-assistant")) {
            const span = node.querySelector("span");
            if (span) speak(span.textContent);
          }
        });
      });
    }).observe(chat, { childList: true });
  }
}

/* ---------------- Wiring ---------------- */
let innovateReady = false;
window.refreshInnovate = function () {
  if (!innovateReady) return;  // initial load handled below
  runSimulation();
  loadImpact();
  loadHealth();
  loadMap();
  loadLeaderboard();
  loadRecommendations();
  loadForecast();
  loadPhotoHistory();
};

document.addEventListener("DOMContentLoaded", function () {
  /* Per-page wiring: each feature initialises only if its elements
     are on this page, so separate pages load only their own data. */
  if (document.getElementById("twin")) {
    SIM_FIELDS.forEach(function (field) {
      document.getElementById("sim-" + field)
        .addEventListener("input", queueSimulation);
    });
    document.getElementById("sim-cleaning")
      .addEventListener("change", queueSimulation);
    document.getElementById("sim-manual_baseline_kwh")
      .addEventListener("input", queueSimulation);
    queueSimulation();
  }

  const settingsForm = document.getElementById("impact-settings");
  if (settingsForm) {
    settingsForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const status = document.getElementById("impact-status");
      try {
        await api("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            tariff_inr_per_kwh: Number(
              document.getElementById("impact-tariff").value),
            co2_kg_per_kwh: Number(
              document.getElementById("impact-co2").value),
          }),
        });
        status.textContent = "✅ Settings saved for your account.";
        loadImpact();
        runSimulation();
        loadRecommendations();
      } catch (err) {
        status.textContent = "❌ " + err.message;
      }
    });
    document.getElementById("impact-card-button")
      .addEventListener("click", downloadAchievementCard);
    loadImpact();
  }

  const healthRefresh = document.getElementById("health-refresh-button");
  if (healthRefresh) {
    healthRefresh.addEventListener("click", loadHealth);
    loadHealth();
  }
  if (document.getElementById("map-body")) loadMap();
  if (document.getElementById("leaderboard-body")) loadLeaderboard();

  const recRefresh =
    document.getElementById("recommendations-refresh-button");
  if (recRefresh) {
    recRefresh.addEventListener("click", loadRecommendations);
    loadRecommendations();
  }

  const forecastForm = document.getElementById("forecast-form");
  if (forecastForm) {
    forecastForm.addEventListener("submit", function (event) {
      event.preventDefault();
      loadForecast(document.getElementById("forecast-city")
        .value.trim());
    });
    loadForecast();
  }

  const photoForm = document.getElementById("photo-form");
  if (photoForm) {
    photoForm.addEventListener("submit", submitPhoto);
    loadPhotoHistory();
    /* Populate the plant datalist from health groups. */
    loadHealth();
  }

  setupVoice();
  innovateReady = true;
});
