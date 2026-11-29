"use strict";

(() => {
  const storageKey = "pei-theme";
  const modes = ["system", "light", "dark"];
  const system = window.matchMedia("(prefers-color-scheme: dark)");

  function savedTheme() {
    try {
      const value = localStorage.getItem(storageKey);
      if (modes.includes(value)) return value;
    } catch {
      // Storage can be unavailable in restricted browsing contexts.
    }
    return "system";
  }

  let mode = savedTheme();
  let picker;

  function applyTheme() {
    document.documentElement.dataset.theme = mode === "system" ? (system.matches ? "dark" : "light") : mode;
    if (picker) picker.value = mode;
  }

  applyTheme();
  system.addEventListener("change", applyTheme);
  window.addEventListener("storage", (event) => {
    if (event.key !== storageKey && event.key !== null) return;
    mode = savedTheme();
    applyTheme();
  });
  document.addEventListener("DOMContentLoaded", () => {
    picker = document.querySelector("[data-theme-picker]");
    applyTheme();
    picker.addEventListener("change", () => {
      mode = picker.value;
      applyTheme();
      try {
        localStorage.setItem(storageKey, mode);
      } catch {
        // The selected theme still applies to this page.
      }
    });
  });
})();
