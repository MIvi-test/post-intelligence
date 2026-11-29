"use strict";

function renderModernization(result) {
  const { office_id: officeId } = result.baseline.analytical.risks[0];
  const baseline = result.baseline.offices[officeId].risks[0];
  const variant = result.variant.offices[officeId].risks[0];
  const risk = labRow("Риск первого отказа за период", [
    labMetric(baseline.probability, "probability"),
    labMetric(variant.probability, "probability"),
    labMetric(variant.probability - baseline.probability, "probability", true),
  ]);
  const novelty = labRow("Индекс новизны к концу года", [
    labMetric(baseline.novelty_pct / 100, "ratio"),
    labMetric(variant.novelty_pct / 100, "ratio"),
    labMetric((variant.novelty_pct - baseline.novelty_pct) / 100, "ratio", true),
  ]);
  const metrics = labComparisonRows([
    ["expected_failures", "Ожидаемые первые отказы"],
    ["failure_rate", "Заявки из-за отказов, за раб. день"],
    ["arrival_rate", "Всего заявок, за раб. день"],
    ["repair_mean_wait", "Среднее ожидание ремонта, раб. дн."],
    ["capex", "Капитальные затраты, ₽"],
  ], result.comparison);
  document.querySelector("#modernization-metrics").replaceChildren(risk, novelty, ...metrics);
}

bindLabScenario({
  name: "modernization",
  endpoint: "/api/demo/simulation/modernization",
  read: (form) => ({ date: form.elements.date.value, capex: form.elements.capex.valueAsNumber }),
  render: renderModernization,
});
