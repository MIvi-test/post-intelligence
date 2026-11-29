"use strict";

const navigationForm = document.querySelector("#navigation-form");
const navigationCase = navigationForm.elements.case;

function updateNavigationFields() {
  const reference = navigationCase.value === "reference";
  for (const name of ["speed_kmh", "loss_d"]) {
    navigationForm.elements[name].disabled = !reference;
    document.querySelector(name === "speed_kmh" ? "#navigation-speed-field" : "#navigation-loss-field").hidden = !reference;
  }
}
navigationCase.addEventListener("change", updateNavigationFields);

fetch("/api/demo/navigation/options")
  .then((response) => {
    if (!response.ok) throw new Error("options unavailable");
    return response.json();
  })
  .then((options) => {
    navigationCase.querySelector('[value="archive"]').disabled = !options.archive_available;
    document.querySelector("#navigation-options").textContent = options.archive_available
      ? "Архивный набор доступен." : "Архивный набор пока недоступен.";
  })
  .catch(() => { document.querySelector("#navigation-options").textContent = "Не удалось проверить доступность архивного набора."; });

function navigationList(selector, items, empty) {
  const list = document.querySelector(selector);
  const entries = items.length ? items : [empty];
  list.replaceChildren(...entries.map((entry) => {
    const item = document.createElement("li");
    item.textContent = entry;
    return item;
  }));
}

function navigationSteps(selector, plan) {
  document.querySelector(selector).replaceChildren(...plan.steps.map((step, index) =>
    labRow(`${index + 1}. ${step.id} · ${step.label}`, [step.node,
      labMetric(step.arrival_hours, "hour"), labMetric(step.completion_hours, "hour"),
      labMetric(step.travel_hours, "hour"), labMetric(step.distance_km),
      labMetric(step.loss_rub, "RUB"), labMetric(step.penalty_rub, "RUB")]))) ;
}

function renderNavigation(result) {
  const start = result.source.plan_start ? ` Начало планирования: ${result.source.plan_start}.` : "";
  document.querySelector("#navigation-context").textContent = `Бригада: ${result.crew_id || "не назначена"}. Проверено порядков: ${result.evaluated_orders}; допустимых: ${result.feasible_orders}.${start} Возврат на базу не включён.`;
  navigationList("#navigation-notes", result.source.notes || [], "Дополнительные допущения источника не указаны.");
  navigationList("#navigation-unassigned", result.unassigned.map((job) =>
    `${job.id} · ${job.label}: ${job.reasons.join("; ") || "причина не указана"}`), "Нераспределённых работ нет.");
  const feasible = result.status === "succeeded" && result.plans.shortest && result.plans.economic;
  document.querySelector("#navigation-plans").hidden = !feasible;
  document.querySelector("#navigation-outcome").textContent = feasible
    ? `Экономия относительно кратчайшего маршрута: ${labMetric(result.savings_rub, "RUB")} ₽.`
    : "Нет допустимого плана. Проверьте причины ниже и рассмотрите эскалацию или привлечение дополнительной бригады.";
  if (!feasible) return;
  const { shortest, economic } = result.plans;
  const metrics = [
    ["distance_km", "Расстояние, км", undefined], ["travel_hours", "Время в пути, ч", "hour"],
    ["restoration_hours", "Время до завершения всех работ, ч", "hour"], ["loss_rub", "Потери, ₽", "RUB"],
    ["travel_cost_rub", "Стоимость поездок, ₽", "RUB"], ["penalty_rub", "Штрафы, ₽", "RUB"],
    ["total_cost_rub", "Общая стоимость, ₽", "RUB"],
  ];
  document.querySelector("#navigation-metrics").replaceChildren(...metrics.map(([key, label, unit]) =>
    labRow(label, [labMetric(shortest[key], unit), labMetric(economic[key], unit)])));
  navigationSteps("#navigation-shortest", shortest);
  navigationSteps("#navigation-economic", economic);
}

bindLabScenario({
  name: "navigation",
  endpoint: "/api/demo/navigation",
  freezeForm: true,
  read: (form) => form.elements.case.value === "reference"
    ? { case: "reference", speed_kmh: form.elements.speed_kmh.valueAsNumber, loss_d: form.elements.loss_d.valueAsNumber }
    : { case: "archive" },
  render: renderNavigation,
  describe: (result) => `Источник: ${result.source.label} (${result.source.id}) · Модель: ${result.model_version}`,
});
