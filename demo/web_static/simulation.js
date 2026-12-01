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

function kpiTile(label, value, meta) {
  const tile = document.createElement("div");
  tile.className = "lab-kpi";
  const heading = document.createElement("span");
  heading.className = "lab-kpi-label";
  heading.textContent = label;
  const strong = document.createElement("strong");
  strong.className = "lab-kpi-value";
  strong.textContent = value;
  const caption = document.createElement("span");
  caption.className = "lab-kpi-meta";
  caption.textContent = meta;
  tile.append(heading, strong, caption);
  return tile;
}

function renderStaffingCostChart(options, best) {
  const container = document.querySelector("#staffing-cost-chart");
  if (!container) return;
  if (!options.length) {
    container.hidden = true;
    container.replaceChildren();
    return;
  }
  const peak = Math.max(1, ...options.map((option) => option.total_cost || 0));
  const title = document.createElement("div");
  title.className = "cost-chart-title";
  const heading = document.createElement("h3");
  heading.textContent = "Структура полных затрат по вариантам (₽/раб. день)";
  const legend = document.createElement("div");
  legend.className = "legend";
  legend.style.borderTop = "0";
  legend.style.paddingTop = "0";
  legend.style.marginTop = "0";
  for (const [cls, text] of [["series-current", "Стоимость бригад"], ["series-elevated", "Потери от ожидания"]]) {
    const item = document.createElement("span");
    const swatch = document.createElement("i");
    swatch.className = cls;
    item.append(swatch, document.createTextNode(text));
    legend.append(item);
  }
  title.append(heading, legend);

  const rows = options.map((option) => {
    const row = document.createElement("div");
    row.className = option.crews === best ? "cost-row is-optimum" : "cost-row";
    const crewsLabel = document.createElement("span");
    crewsLabel.className = "cost-crews";
    crewsLabel.textContent = `${option.crews} бриг.${option.crews === best ? " ★" : ""}`;
    const track = document.createElement("div");
    track.className = "cost-track";
    const staffBar = document.createElement("div");
    staffBar.className = "cost-staffing";
    staffBar.style.width = `${(option.staffing_cost / peak) * 100}%`;
    staffBar.title = `Бригады: ${labMetric(option.staffing_cost, "RUB/workday")} ₽`;
    const delayBar = document.createElement("div");
    delayBar.className = "cost-delay";
    delayBar.style.width = `${(option.delay_cost / peak) * 100}%`;
    delayBar.title = `Ожидание: ${labMetric(option.delay_cost, "RUB/workday")} ₽`;
    track.append(staffBar, delayBar);
    const total = document.createElement("span");
    total.className = "cost-total";
    total.textContent = `${labMetric(option.total_cost, "RUB/workday")} ₽`;
    row.append(crewsLabel, track, total);
    return row;
  });
  container.replaceChildren(title, ...rows);
  container.hidden = false;
}

function renderStaffing(result) {
  document.querySelector("#staffing-metrics").replaceChildren(...labComparisonRows(staffingLabels, result.comparison));
  const stable = result.variant.analytical.queue.stable;
  document.querySelector("#staffing-overload").hidden = stable;
  const best = result.variant.analytical.best_crews;
  const kpis = document.querySelector("#staffing-kpis");
  if (kpis) {
    const c = result.comparison;
    kpis.replaceChildren(
      kpiTile("Загрузка бригад", labMetric(c.repair_rho.variant.value, "ratio"),
        `База: ${labMetric(c.repair_rho.baseline.value, "ratio")}`),
      kpiTile("Среднее ожидание", stable ? `${labMetric(c.repair_mean_wait.variant.value, "workday")} дн.` : "Перегрузка",
        `База: ${labMetric(c.repair_mean_wait.baseline.value, "workday")} дн.`),
      kpiTile("Полные затраты", stable ? `${labMetric(c.repair_total_cost.variant.value, "RUB/workday")} ₽/д` : "н/д",
        `База: ${labMetric(c.repair_total_cost.baseline.value, "RUB/workday")} ₽/д`),
      kpiTile("Оптимум по затратам", best === null ? "Нет решения" : `${best} бригад`,
        best === null ? "Проверьте бюджет и SLA" : "Минимум суточных затрат"),
    );
  }
  const optimum = document.querySelector("#staffing-optimum");
  optimum.hidden = best === null;
  optimum.textContent = `Число бригад с минимальными затратами среди допустимых вариантов — ${best}.`;
  const options = result.variant.analytical.options.filter((option) => option.feasible);
  document.querySelector("#staffing-no-options").hidden = options.length > 0;
  document.querySelector("#staffing-options-wrap").hidden = options.length === 0;
  renderStaffingCostChart(options, best);
  document.querySelector("#staffing-options").replaceChildren(...options.map((option) => {
    const row = labRow(String(option.crews), [labMetric(option.staffing_cost, "RUB/workday"),
      labMetric(option.delay_cost, "RUB/workday"), labMetric(option.total_cost, "RUB/workday"),
      labMetric(option.queue.wait_breach, "probability")]);
    if (option.crews === best) row.classList.add("is-optimum");
    return row;
  }));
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
