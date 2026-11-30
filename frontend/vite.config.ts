import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const pages = [
  "index",
  "home",
  "copilot",
  "financial",
  "geography-import",
  "automation",
  "operations",
  "incidents",
  "navigation",
  "registry-settings",
  "anomalies",
  "simulation-scenarios",
  "login",
  "registry",
  "office-forecast",
  "simulation-history",
  "office-energy",
  "simulation",
  "passport",
  "resources",
  "savings-portfolio",
];

export default defineConfig({
  plugins: [react()],
  base: "/frontend-assets/",
  build: {
    rollupOptions: {
      input: Object.fromEntries(
        pages.map((page) => [
          page,
          fileURLToPath(new URL(`./${page}.html`, import.meta.url)),
        ]),
      ),
    },
  },
});
