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
function renderStaffing(result) {
  document.querySelector("#staffing-metrics").replaceChildren(...labComparisonRows(staffingLabels, result.comparison));
  document.querySelector("#staffing-overload").hidden = result.variant.analytical.queue.stable;
  const best = result.variant.analytical.best_crews;
  const optimum = document.querySelector("#staffing-optimum");
  optimum.hidden = best === null;
  optimum.textContent = `Число бригад с минимальными затратами среди допустимых вариантов — ${best}.`;
  const options = result.variant.analytical.options.filter((option) => option.feasible);
  document.querySelector("#staffing-no-options").hidden = options.length > 0;
  document.querySelector("#staffing-options-wrap").hidden = options.length === 0;
  document.querySelector("#staffing-options").replaceChildren(...options.map((option) =>
    labRow(String(option.crews), [labMetric(option.staffing_cost, "RUB/workday"),
      labMetric(option.delay_cost, "RUB/workday"), labMetric(option.total_cost, "RUB/workday"),
      labMetric(option.queue.wait_breach, "probability")])));
}

function renderAging(result) {
  document.querySelector("#aging-metrics").replaceChildren(...labComparisonRows(agingLabels, result.comparison));
  const before = new Map(result.baseline.analytical.risks.map(({ id, probability }) => [id, probability]));
  const after = new Map(result.variant.analytical.risks.map(({ id, probability }) => [id, probability]));
  const ages = new Map(result.variant.state.inputs.assets.map(({ id, age_years }) => [id, age_years]));
  const rows = result.baseline.state.inputs.assets.map(({ id, office_id, age_years }) => {
    const baseRisk = before.get(id);
    const scenarioRisk = after.get(id);
    return labRow(`${id} · ${office_id}`, [
      `${age_years} → ${ages.get(id)}`,
      labMetric(baseRisk, "probability"),
      labMetric(scenarioRisk, "probability"),
      labMetric(scenarioRisk - baseRisk, "probability", true),
    ]);
  });
  document.querySelector("#aging-assets").replaceChildren(...rows);
}

function readStaffing(form) {
  const { crews, budget, max_wait_breach: maxWaitBreach } = form.elements;
  const payload = { crews: crews.valueAsNumber };
  if (budget.value !== "") payload.budget = budget.valueAsNumber;
  if (maxWaitBreach.value !== "") payload.max_wait_breach = maxWaitBreach.valueAsNumber / 100;
  return payload;
}

bindLabScenario({
  name: "staffing", endpoint: "/api/demo/simulation",
  read: readStaffing, render: renderStaffing,
});

bindLabScenario({
  name: "aging", endpoint: "/api/demo/simulation/aging",
  read: (form) => ({ extra_years: form.elements.extra_years.valueAsNumber }),
  render: renderAging,
});
