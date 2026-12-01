"use strict";

const labFormats = {
  workday: { maximumFractionDigits: 5 },
  hour: { maximumFractionDigits: 4 },
  failures: { maximumFractionDigits: 4 },
  jobs: { maximumFractionDigits: 5 },
  "jobs/workday": { maximumFractionDigits: 5 },
  "RUB/workday": { maximumFractionDigits: 2 },
  RUB: { maximumFractionDigits: 2 },
  probability: { style: "percent", maximumFractionDigits: 4 },
  ratio: { style: "percent", maximumFractionDigits: 2 },
};

function labMetric(value, unit, delta = false) {
  if (value == null) return "н/д";
  if (delta && (unit === "probability" || unit === "ratio")) {
    const points = new Intl.NumberFormat("ru-RU", { signDisplay: "exceptZero", maximumFractionDigits: 4 });
    return `${points.format(value * 100)} п. п.`;
  }
  return new Intl.NumberFormat("ru-RU", {
    ...labFormats[unit], signDisplay: delta ? "exceptZero" : "auto",
  }).format(value);
}

function labRow(label, values) {
  const row = document.createElement("tr");
  const heading = document.createElement("th");
  heading.scope = "row";
  heading.textContent = label;
  row.append(heading);
  for (const value of values) {
    const cell = document.createElement("td");
    cell.textContent = value;
    row.append(cell);
  }
  return row;
}

function labComparisonRows(labels, comparison) {
  return labels.map(([key, label]) => {
    const { baseline, variant, delta, unit } = comparison[key];
    const row = labRow(label, [labMetric(baseline.value, unit), labMetric(variant.value, unit)]);
    const cell = document.createElement("td");
    const formatted = labMetric(delta, unit, true);
    if (delta == null) {
      cell.textContent = formatted;
    } else {
      const badge = document.createElement("span");
      badge.className = "delta-pill";
      badge.dataset.dir = delta > 0 ? "up" : delta < 0 ? "down" : "zero";
      badge.textContent = formatted;
      cell.append(badge);
    }
    row.append(cell);
    return row;
  });
}

function describeLabSnapshot(result) {
  const models = Object.values(result.versions).join(", ");
  return `Снимок ${result.snapshot_id}/${result.snapshot_version} · ${result.horizon.working_days} рабочих дней · Модели ${models}`;
}

function bindLabScenario({ name, endpoint, read, render, describe = describeLabSnapshot, freezeForm = false }) {
  const form = document.querySelector(`#${name}-form`);
  const status = document.querySelector(`#${name}-status`);
  const results = document.querySelector(`#${name}-results`);
  const versions = document.querySelector(`#${name}-versions`);
  const button = form.querySelector("button[type=submit]");
  let lastRun;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    if (freezeForm) form.inert = true;
    results.hidden = true;
    lastRun = null;
    status.dataset.tone = "";
    status.textContent = "Идёт расчёт…";
    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(read(form)),
      });
      const result = await response.json();
      if (!response.ok) {
        status.dataset.tone = "error";
        status.textContent = result.error || "Расчёт завершился ошибкой.";
        return;
      }
      render(result);
      versions.textContent = describe(result);
      lastRun = result;
      results.hidden = false;
      status.textContent = "Расчёт завершён.";
    } catch {
      status.dataset.tone = "error";
      status.textContent = "Не удалось получить результат. Повторите расчёт.";
    } finally {
      if (freezeForm) form.inert = false;
      button.disabled = false;
    }
  });

  document.querySelector(`#${name}-export`).addEventListener("click", () => {
    if (!lastRun) return;
    const file = new Blob([JSON.stringify(lastRun, null, 2)], { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = `pei-${name}-simulation.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });
}
