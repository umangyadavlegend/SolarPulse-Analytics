"use strict";
/* PWA: register the service worker + install prompt handling. */
(function () {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {
        /* PWA is progressive enhancement; site works without it. */
      });
    });
  }
  var deferredPrompt = null;
  var button = document.getElementById("install-app-button");
  var status = document.getElementById("install-status");
  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    deferredPrompt = event;
    if (status) status.textContent = " — ready to install.";
  });
  window.addEventListener("appinstalled", function () {
    deferredPrompt = null;
    if (status) status.textContent = " — installed. 🎉";
    if (button) button.hidden = true;
  });
  if (button) {
    button.addEventListener("click", function () {
      if (deferredPrompt) {
        deferredPrompt.prompt();
        deferredPrompt.userChoice.then(function (choice) {
          if (status) {
            status.textContent = choice.outcome === "accepted"
              ? " — installing…" : " — install dismissed.";
          }
          deferredPrompt = null;
        });
      } else if (status) {
        var ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
        status.textContent = ios
          ? " — on iPhone/iPad: Share → Add to Home Screen."
          : " — use your browser menu → Install app / " +
            "Add to Home screen (Chrome/Edge). If already " +
            "installed, open SolarPulse from your home screen.";
      }
    });
  }
})();
