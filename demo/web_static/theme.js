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
  let button;

  function applyTheme() {
    const resolved = mode === "system" ? (system.matches ? "dark" : "light") : mode;
    document.documentElement.dataset.theme = resolved;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", resolved === "dark" ? "#11121c" : "#f5f6fa");
    document.querySelectorAll("[data-theme-picker]").forEach((picker) => { picker.value = mode; });
    if (button) {
      const next = resolved === "dark" ? "светлую" : "тёмную";
      button.textContent = resolved === "dark" ? "☀" : "☾";
      button.setAttribute("aria-label", `Включить ${next} тему`);
      button.title = `Включить ${next} тему`;
    }
  }

  applyTheme();
  system.addEventListener("change", applyTheme);
  window.addEventListener("storage", (event) => {
    if (event.key !== storageKey && event.key !== null) return;
    mode = savedTheme();
    applyTheme();
  });
  function setMode(value) {
      mode = value;
      applyTheme();
      try {
        localStorage.setItem(storageKey, mode);
      } catch {
        // The selected theme still applies to this page.
      }
  }
  function setup() {
    const topbar = document.querySelector(".topbar");
    const oldPicker = topbar?.querySelector(".theme-picker");
    if (oldPicker && !button) {
      oldPicker.hidden = true;
      button = document.createElement("button");
      button.type = "button";
      button.className = "button button-subtle theme-toggle";
      button.addEventListener("click", () => setMode(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
      oldPicker.after(button);
    }
    applyTheme();
  }
  document.addEventListener("change", (event) => {
    if (event.target.matches("[data-theme-picker]")) setMode(event.target.value);
  });
  document.addEventListener("DOMContentLoaded", setup);
  document.addEventListener("pei:theme-controls", setup);
})();
