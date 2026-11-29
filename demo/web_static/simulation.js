"use strict";

const staffingLabels = [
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
const agingLabels = [
  ["expected_failures", "Ожидаемые первые отказы за год"],
  ["failure_rate", "Заявки из-за отказов, за раб. день"],
  ["arrival_rate", "Всего заявок, за раб. день"],
  ["repair_mean_wait", "Среднее ожидание ремонта, раб. дн."],
];
const formats = {
  workday: { maximumFractionDigits: 5 },
  failures: { maximumFractionDigits: 4 },
  "jobs/workday": { maximumFractionDigits: 5 },
  "RUB/workday": { maximumFractionDigits: 2 },
  probability: { style: "percent", maximumFractionDigits: 4 },
  ratio: { style: "percent", maximumFractionDigits: 2 },
};

function formatMetric(value, unit, delta = false) {
  if (value === null) return "н/д";
  if (delta && (unit === "probability" || unit === "ratio")) {
    return `${new Intl.NumberFormat("ru-RU", { signDisplay: "exceptZero", maximumFractionDigits: 4 }).format(value * 100)} п. п.`;
  }
  return new Intl.NumberFormat("ru-RU", {
    ...formats[unit], signDisplay: delta ? "exceptZero" : "auto",
  }).format(value);
}

function comparisonRow(label, values) {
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

function renderMetrics(target, labels, comparison) {
  const rows = labels.map(([key, label]) => {
    const { baseline, variant, delta, unit } = comparison[key];
    return comparisonRow(label, [formatMetric(baseline.value, unit), formatMetric(variant.value, unit),
      formatMetric(delta, unit, true)]);
  });
  document.querySelector(target).replaceChildren(...rows);
}

function renderStaffing(result) {
  renderMetrics("#staffing-metrics", staffingLabels, result.comparison);
  document.querySelector("#staffing-overload").hidden = result.variant.analytical.queue.stable;
  const best = result.variant.analytical.best_crews;
  document.querySelector("#staffing-optimum").textContent = best === null
    ? "Оптимум не найден: допустимых вариантов нет."
    : `Число бригад с минимальными затратами среди допустимых вариантов — ${best}.`;
  const options = result.variant.analytical.options.filter((option) => option.feasible);
  document.querySelector("#staffing-no-options").hidden = options.length > 0;
  document.querySelector("#staffing-options-wrap").hidden = options.length === 0;
  document.querySelector("#staffing-options").replaceChildren(...options.map((option) =>
    comparisonRow(String(option.crews), [formatMetric(option.staffing_cost, "RUB/workday"),
      formatMetric(option.delay_cost, "RUB/workday"), formatMetric(option.total_cost, "RUB/workday"),
      formatMetric(option.queue.wait_breach, "probability")])));
}

function renderAging(result) {
  renderMetrics("#aging-metrics", agingLabels, result.comparison);
  const before = new Map(result.baseline.analytical.risks.map(({ id, probability }) => [id, probability]));
  const after = new Map(result.variant.analytical.risks.map(({ id, probability }) => [id, probability]));
  const ages = new Map(result.variant.state.inputs.assets.map(({ id, age_years }) => [id, age_years]));
  const rows = result.baseline.state.inputs.assets.map(({ id, office_id, age_years }) => {
    const baseRisk = before.get(id);
    const scenarioRisk = after.get(id);
    return comparisonRow(`${id} · ${office_id}`, [
      `${age_years} → ${ages.get(id)}`,
      formatMetric(baseRisk, "probability"),
      formatMetric(scenarioRisk, "probability"),
      formatMetric(scenarioRisk - baseRisk, "probability", true),
    ]);
  });
  document.querySelector("#aging-assets").replaceChildren(...rows);
}

function bindScenario(name, field, endpoint, render) {
  const form = document.querySelector(`#${name}-form`);
  const status = document.querySelector(`#${name}-status`);
  const results = document.querySelector(`#${name}-results`);
  const versions = document.querySelector(`#${name}-versions`);
  const button = form.querySelector("button");
  let lastRun;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = { [field]: form.elements[field].valueAsNumber };
    if (name === "staffing") {
      for (const limit of ["budget", "max_wait_breach"]) {
        const input = form.elements[limit];
        if (input.value !== "") {
          const value = input.valueAsNumber;
          if (!Number.isFinite(value) || value < 0 || (limit === "max_wait_breach" && value > 100)) {
            status.dataset.tone = "error";
            status.textContent = "Проверьте ограничения бюджета и SLA.";
            return;
          }
          payload[limit] = limit === "max_wait_breach" ? value / 100 : value;
        }
      }
    }
    button.disabled = true;
    results.hidden = true;
    lastRun = null;
    status.dataset.tone = "";
    status.textContent = "Идёт расчёт…";
    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result = await response.json();
      if (!response.ok) {
        status.dataset.tone = "error";
        status.textContent = result.error || "Расчёт завершился ошибкой.";
        return;
      }
      render(result);
      versions.textContent = `Снимок ${result.snapshot_id}/${result.snapshot_version} · ${result.horizon.working_days} рабочих дней · Модели ${result.versions.analytical}, ${result.versions.runner}`;
      lastRun = result;
      results.hidden = false;
      status.textContent = "Расчёт завершён.";
    } catch {
      status.dataset.tone = "error";
      status.textContent = "Не удалось получить результат. Повторите расчёт.";
    } finally {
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

bindScenario("staffing", "crews", "/api/demo/simulation", renderStaffing);
bindScenario("aging", "extra_years", "/api/demo/simulation/aging", renderAging);
