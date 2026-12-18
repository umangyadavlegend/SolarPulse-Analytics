"use strict";
/* SolarPulse service worker.
   Caches ONLY the app shell (static assets + offline page).
   API and authenticated page responses are NEVER cached, so no
   user data is stored on the device by this worker. */
var CACHE = "solarpulse-shell-v2";
var SHELL = [
  "/offline",
  "/static/styles.css",
  "/static/theme.js",
  "/static/nav.js",
  "/static/pwa.js",
  "/static/overview.js",
  "/static/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png"
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE).then(function (cache) {
      return cache.addAll(SHELL);
    }).then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.map(function (key) {
        return key === CACHE ? null : caches.delete(key);
      }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET") return;
  var url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // API: network only, never cached (private user data).
  if (url.pathname.indexOf("/api/") === 0) return;
  // Page navigations: network first, offline fallback.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(function () {
        return caches.match("/offline");
      })
    );
    return;
  }
  // Static shell assets: stale-while-revalidate.
  if (url.pathname.indexOf("/static/") === 0 ||
      url.pathname.indexOf("/icons/") === 0) {
    event.respondWith(
      caches.match(request).then(function (cached) {
        var network = fetch(request).then(function (response) {
          if (response.ok) {
            var copy = response.clone();
            caches.open(CACHE).then(function (cache) {
              cache.put(request, copy);
            });
          }
          return response;
        }).catch(function () { return cached; });
        return cached || network;
      })
    );
  }
});
