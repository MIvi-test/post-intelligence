"use strict";

function renderMonteCarlo(result) {
  document.querySelector("#monte-carlo-summary").textContent = `Завершено пар: ${result.completed_pairs} из ${result.n}; seed ${result.seed}.`;
  const rows = [];
  for (const [key, label, unit] of [["restoration", "Восстановление, ч", "hour"], ["loss", "Потери, ₽", "RUB"]]) {
    for (const [side, title] of [["baseline", "база"], ["variant", "вариант"], ["delta", "дельта"]]) {
      const s = result.metrics[key][side];
      const fmt = (value) => labMetric(value, unit, side === "delta");
      const e = s.exceedance;
      rows.push(labRow(`${label}: ${title}`, [s.count, fmt(s.mean), fmt(s.median), fmt(s.p95), fmt(s.p99),
        `${fmt(s.min)} – ${fmt(s.max)}`, e ? `${e.count}/${e.denominator} (${labMetric(e.frequency, "probability")}); порог ${fmt(e.threshold)}` : "—"]));
    }
  }
  document.querySelector("#monte-carlo-rows").replaceChildren(...rows);
}

bindLabScenario({
  name: "monte-carlo", endpoint: "/api/demo/simulation/monte-carlo",
  read: (form) => Object.fromEntries(["seed", "n", "repair_low", "repair_high", "delay", "sla", "loss_rate", "budget"].map((key) => [key, Number(form.elements[key].value)])),
  render: renderMonteCarlo,
  describe: (result) => `Снимок ${result.snapshot_id}/${result.snapshot_version} · Модели ${Object.values(result.versions).join(", ")} · Seed ${result.seed}`,
});
