"use strict";
/* Dashboard overview: summary KPIs, alerts/health counts, recent
   imports. Each panel loads independently; failures stay local. */

async function overviewApi(path) {
  const response = await fetch(path, { headers: { Accept: "application/json" } });
  const data = await response.json().catch(function () { return {}; });
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

function overviewKpi(value, label) {
  const card = document.createElement("div");
  card.className = "kpi";
  const v = document.createElement("div");
  v.className = "value";
  v.textContent = value;
  const l = document.createElement("div");
  l.className = "label";
  l.textContent = label;
  card.appendChild(v);
  card.appendChild(l);
  return card;
}

async function loadOverviewKpis() {
  const box = document.getElementById("overview-kpis");
  if (!box) return;
  try {
    const data = await overviewApi("/api/analytics");
    box.textContent = "";
    if (!data.summary || !data.summary.row_count) {
      const p = document.createElement("p");
      p.className = "muted";
      p.innerHTML = "No verified readings yet. " +
        '<a href="/import">Import your first file</a> to unlock ' +
        "analytics, prediction and insights.";
      box.appendChild(p);
      return;
    }
    box.appendChild(overviewKpi(data.summary.row_count, "Verified readings"));
    const energy = data.summary.fields.energy_kwh;
    if (energy) {
      const total = Object.values(data.daily_energy || {})
        .reduce(function (a, b) { return a + b; }, 0);
      box.appendChild(overviewKpi(total.toFixed(2) + " kWh",
        "Total recorded energy"));
    }
    const power = data.summary.fields.power_w;
    if (power) {
      box.appendChild(overviewKpi(power.max.toFixed(1) + " W", "Peak power"));
    }
    const eff = data.summary.fields.panel_efficiency_pct;
    if (eff) {
      box.appendChild(overviewKpi(eff.mean.toFixed(1) + "%",
        "Average efficiency"));
    }
  } catch (err) {
    box.textContent = err.message;
  }
}

async function loadOverviewAlerts() {
  const box = document.getElementById("overview-alerts");
  if (!box) return;
  try {
    const data = await overviewApi("/api/alerts");
    const active = data.counts ? data.counts.active : 0;
    box.textContent = active === 0
      ? "✅ No active alerts. Your plants look healthy."
      : "⚠️ " + active + " active alert(s) need attention.";
    const badge = document.getElementById("alerts-badge");
    if (badge) {
      badge.hidden = active === 0;
      badge.textContent = active;
    }
  } catch (err) {
    box.textContent = err.message;
  }
}

async function loadOverviewHealth() {
  const box = document.getElementById("overview-health");
  if (!box) return;
  try {
    const data = await overviewApi("/api/health-scores");
    if (!data.ok || !data.groups || !data.groups.length) {
      box.textContent = data.message ||
        "Import data to see panel health scores.";
      return;
    }
    const sorted = data.groups.slice().sort(function (a, b) {
      return b.score - a.score;
    });
    const best = sorted[0];
    const worst = sorted[sorted.length - 1];
    box.textContent = "Best: " + best.name + " (" + best.score +
      "/100, grade " + best.grade + ")" +
      (sorted.length > 1
        ? " · Needs attention: " + worst.name + " (" + worst.score +
          "/100, grade " + worst.grade + ")"
        : "");
  } catch (err) {
    box.textContent = err.message;
  }
}

async function loadOverviewRecent() {
  const box = document.getElementById("overview-recent");
  if (!box) return;
  try {
    const data = await overviewApi("/api/history");
    box.textContent = "";
    if (!data.imports.length) {
      box.textContent = "No imports yet.";
      return;
    }
    const list = document.createElement("ul");
    list.className = "recent-list";
    data.imports.slice(0, 5).forEach(function (item) {
      const li = document.createElement("li");
      li.textContent = item.filename + " — " + item.row_count + " row(s)" +
        (item.created_at
          ? " · " + new Date(item.created_at).toLocaleDateString()
          : "");
      list.appendChild(li);
    });
    box.appendChild(list);
  } catch (err) {
    box.textContent = err.message;
  }
}

document.addEventListener("DOMContentLoaded", function () {
  loadOverviewKpis();
  loadOverviewAlerts();
  loadOverviewHealth();
  loadOverviewRecent();
});
