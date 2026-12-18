"use strict";
/* SolarPulse theme: loaded in <head> so the correct theme is applied
   before first paint (no flash). CSP-safe: external file only. */
(function () {
  var KEY = "solarpulse-theme";
  function stored() {
    try { return window.localStorage.getItem(KEY); } catch (e) { return null; }
  }
  function systemTheme() {
    return window.matchMedia &&
      window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark" : "light";
  }
  function apply(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    var btn = document.getElementById("theme-toggle");
    if (btn) {
      var dark = theme === "dark";
      btn.textContent = dark ? "☀️" : "🌙";
      btn.setAttribute("aria-label",
        dark ? "Switch to light mode" : "Switch to dark mode");
      btn.setAttribute("aria-pressed", dark ? "true" : "false");
      btn.title = dark ? "Light mode" : "Dark mode";
    }
  }
  apply(stored() === "dark" || stored() === "light" ? stored() : systemTheme());

  document.addEventListener("DOMContentLoaded", function () {
    apply(document.documentElement.getAttribute("data-theme") || systemTheme());
    var btn = document.getElementById("theme-toggle");
    if (btn) {
      btn.addEventListener("click", function () {
        var next = document.documentElement.getAttribute("data-theme") === "dark"
          ? "light" : "dark";
        try { window.localStorage.setItem(KEY, next); } catch (e) { /* private mode */ }
        apply(next);
      });
    }
  });
})();
