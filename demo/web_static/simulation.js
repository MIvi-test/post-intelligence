"use strict";

const staffingForm = document.querySelector("#staffing-form");
const staffingStatus = document.querySelector("#staffing-status");
const staffingResults = document.querySelector("#staffing-results");
const staffingRows = document.querySelector("#staffing-metrics");
const submitStaffing = staffingForm.querySelector("button");
const metricLabels = [
  ["crews", "Бригады"],
  ["repair_rho", "Загрузка бригад"],
  ["repair_mean_wait", "Среднее ожидание, раб. дн."],
  ["repair_mean_system", "Ожидание и ремонт, раб. дн."],
  ["repair_lq", "Средняя длина очереди, заявок"],
  ["repair_p_wait", "Вероятность ожидания"],
  ["repair_wait_breach", "Вероятность ожидания дольше 1 раб. дня"],
  ["repair_wait_quantile", "95-й процентиль ожидания, раб. дн."],
  ["staffing_cost", "Стоимость бригад, ₽/раб. день"],
  ["repair_delay_cost", "Потери от ожидания, ₽/раб. день"],
  ["repair_total_cost", "Полные затраты, ₽/раб. день"],
];
const formats = {
  workday: { maximumFractionDigits: 5 },
  "RUB/workday": { maximumFractionDigits: 2 },
  probability: { style: "percent", maximumFractionDigits: 4 },
  ratio: { style: "percent", maximumFractionDigits: 2 },
};
let lastRun;

function formatMetric(value, unit, delta = false) {
  if (value === null) return "н/д";
  if (delta && (unit === "probability" || unit === "ratio")) {
    return `${new Intl.NumberFormat("ru-RU", { signDisplay: "exceptZero", maximumFractionDigits: 4 }).format(value * 100)} п. п.`;
  }
  return new Intl.NumberFormat("ru-RU", {
    ...formats[unit], signDisplay: delta ? "exceptZero" : "auto",
  }).format(value);
}

function renderStaffing(result) {
  const rows = metricLabels.map(([key, label]) => {
    const { baseline, variant, delta, unit } = result.comparison[key];
    const row = document.createElement("tr");
    const heading = document.createElement("th");
    heading.scope = "row";
    heading.textContent = label;
    row.append(heading);
    for (const [index, value] of [baseline.value, variant.value, delta].entries()) {
      const cell = document.createElement("td");
      cell.textContent = formatMetric(value, unit, index === 2);
      row.append(cell);
    }
    return row;
  });
  staffingRows.replaceChildren(...rows);
  document.querySelector("#staffing-overload").hidden = result.variant.analytical.queue.stable;
  const best = result.variant.analytical.best_crews;
  document.querySelector("#staffing-optimum").textContent = `Число бригад с минимальными затратами среди 3–11 — ${best}.`;
  document.querySelector("#staffing-versions").textContent =
    `Снимок ${result.snapshot_id}/${result.snapshot_version} · ${result.horizon.working_days} рабочих дней · Модели ${result.versions.analytical}, ${result.versions.runner}`;
  staffingResults.hidden = false;
}

staffingForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  submitStaffing.disabled = true;
  staffingResults.hidden = true;
  lastRun = null;
  staffingStatus.dataset.tone = "";
  staffingStatus.textContent = "Идёт расчёт…";
  try {
    const response = await fetch("/api/demo/simulation", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ crews: staffingForm.elements.crews.valueAsNumber }),
    });
    const result = await response.json();
    if (!response.ok) {
      staffingStatus.dataset.tone = "error";
      staffingStatus.textContent = result.error || "Расчёт завершился ошибкой.";
      return;
    }
    renderStaffing(result);
    lastRun = result;
    staffingStatus.textContent = "Расчёт завершён.";
  } catch {
    staffingStatus.dataset.tone = "error";
    staffingStatus.textContent = "Не удалось получить результат. Повторите расчёт.";
  } finally {
    submitStaffing.disabled = false;
  }
});

document.querySelector("#staffing-export").addEventListener("click", () => {
  if (!lastRun) return;
  const file = new Blob([JSON.stringify(lastRun, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = "pei-staffing-simulation.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
});
