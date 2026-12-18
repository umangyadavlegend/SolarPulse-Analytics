"use strict";
(function () {
  var toggle = document.querySelector(".nav-toggle");
  var nav = document.getElementById("main-nav");
  if (toggle && nav) {
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("nav-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    nav.addEventListener("click", function (event) {
      if (event.target.closest("a")) {
        nav.classList.remove("nav-open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }
})();

/* Innovate dropdown menu. */
(function () {
  var toggle = document.getElementById("innovate-toggle");
  var menu = document.getElementById("innovate-menu");
  if (!toggle || !menu) return;
  function close() {
    menu.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
  }
  toggle.addEventListener("click", function (event) {
    event.stopPropagation();
    var open = menu.hidden;
    menu.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  });
  menu.addEventListener("click", function (event) {
    if (event.target.closest("a")) close();
  });
  document.addEventListener("click", function (event) {
    if (!menu.hidden && !event.target.closest(".nav-dropdown")) close();
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") close();
  });
})();

/* Backward compatibility: old /dashboard#section links now open the
   feature's own page. */
(function () {
  if (window.location.pathname !== "/dashboard") return;
  var map = {
    "#import": "/import", "#analytics": "/analytics",
    "#alerts": "/alerts", "#prediction": "/prediction",
    "#forecast": "/forecast", "#twin": "/twin", "#impact": "/impact",
    "#health": "/panel-health", "#plant-map": "/map",
    "#leaderboard": "/leaderboard",
    "#recommendations": "/recommendations", "#photo": "/photo",
    "#ai-assistant": "/assistant", "#history": "/history"
  };
  var target = map[window.location.hash];
  if (target) window.location.replace(target);
})();

/* Alerts badge in the nav (pages without their own alerts loader). */
(function () {
  var badge = document.getElementById("alerts-badge");
  if (!badge || document.getElementById("alerts-body") ||
      document.getElementById("overview-alerts")) return;
  fetch("/api/alerts", { headers: { Accept: "application/json" } })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (data) {
      if (!data || !data.counts) return;
      badge.hidden = data.counts.active === 0;
      badge.textContent = data.counts.active;
      badge.setAttribute("aria-label",
        data.counts.active + " active alert(s)");
    })
    .catch(function () { /* badge stays hidden */ });
})();
