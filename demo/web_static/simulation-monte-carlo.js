"use strict";

const monteCarloFields = ["seed", "n", "repair_low", "repair_high", "delay", "sla", "loss_rate", "budget"];

function renderMonteCarlo(result) {
  document.querySelector("#monte-carlo-summary").textContent = `Завершено ${result.completed_pairs} из ${result.n} пар.`;
  const rows = [];
  for (const [key, label, unit] of [["restoration", "Восстановление, ч", "hour"], ["loss", "Потери, ₽", "RUB"]]) {
    for (const [side, title] of [["baseline", "база"], ["variant", "вариант"], ["delta", "дельта"]]) {
      const summary = result.metrics[key][side];
      const format = (value) => labMetric(value, unit, side === "delta");
      const { exceedance } = summary;
      const frequency = exceedance
        ? `${exceedance.count}/${exceedance.denominator} (${labMetric(exceedance.frequency, "probability")})`
        : "—";
      rows.push(labRow(`${label} · ${title}`, [summary.count, format(summary.mean), format(summary.median),
        format(summary.p95), format(summary.p99), `${format(summary.min)} – ${format(summary.max)}`, frequency]));
    }
  }
  document.querySelector("#monte-carlo-rows").replaceChildren(...rows);
}

bindLabScenario({
  name: "monte-carlo", endpoint: "/api/demo/simulation/monte-carlo",
  read: (form) => Object.fromEntries(monteCarloFields.map((key) => [key, form.elements[key].valueAsNumber])),
  render: renderMonteCarlo,
  describe: (result) => `Снимок ${result.snapshot_id}/${result.snapshot_version} · Модели ${Object.values(result.versions).join(", ")} · Seed ${result.seed}`,
});
