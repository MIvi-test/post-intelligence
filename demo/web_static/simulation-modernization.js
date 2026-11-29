"use strict";

function render(result) {
  const baseRisk = result.baseline.analytical.risks[0].probability;
  const variantRisk = result.variant.analytical.risks[0].probability;
  const rows = [labRow("Риск первого отказа за период", [labMetric(baseRisk, "probability"), labMetric(variantRisk, "probability"), labMetric(variantRisk - baseRisk, "probability", true)])];
  for (const [key, label] of [["expected_failures", "Ожидаемые первые отказы"], ["failure_rate", "Заявки из-за отказов, за раб. день"], ["arrival_rate", "Всего заявок, за раб. день"], ["repair_mean_wait", "Среднее ожидание ремонта, раб. дн."], ["capex", "CAPEX, ₽"]]) {
    const metric = result.comparison[key];
    rows.push(labRow(label, [labMetric(metric.baseline.value, metric.unit), labMetric(metric.variant.value, metric.unit), labMetric(metric.delta, metric.unit, true)]));
  }
  document.querySelector("#modernization-metrics").replaceChildren(...rows);
  document.querySelector("#modernization-versions").textContent = `Снимок ${result.snapshot_id}/${result.snapshot_version} · ${result.horizon.working_days} рабочих дней · Модели ${result.versions.analytical}, ${result.versions.runner}`;
}


bindLabScenario({
  name: "modernization",
  endpoint: "/api/demo/simulation/modernization",
  read: (form) => ({ date: form.elements.date.value, capex: form.elements.capex.valueAsNumber }),
  render,
});
