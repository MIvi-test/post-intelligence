"use strict";

const navigationForm = document.querySelector("#navigation-form");
const navigationCase = navigationForm.elements.case;
const navigationResults = document.querySelector("#navigation-results");
const dispatchParams = new URLSearchParams(location.search);
const incidentIds = dispatchParams.getAll("incident_id");
const startOfficeId = dispatchParams.get("start_office_id");

navigationForm.addEventListener("change", () => {
  if (!navigationResults.hidden) {
    navigationResults.hidden = true;
    document.querySelector("#navigation-status").textContent = "Параметры изменились. Запустите новый расчёт.";
  }
  const reference = navigationCase.value === "reference";
  for (const field of navigationForm.querySelectorAll("[data-reference-field]")) {
    field.querySelector("input").disabled = !reference;
    field.hidden = !reference;
  }
});

if (incidentIds.length && startOfficeId) {
  navigationCase.add(new Option("Выезды из реестра инцидентов", "incidents", true, true));
  navigationForm.dispatchEvent(new Event("change"));
}

fetch("/api/demo/navigation/options")
  .then((response) => {
    if (!response.ok) throw new Error("options unavailable");
    return response.json();
  })
  .then((options) => {
    navigationCase.querySelector('[value="archive"]').disabled = !options.archive_available;
    document.querySelector("#navigation-options").textContent = options.archive_available
      ? "" : "Для архивного маршрута нужен доступ ко всем трём ОПС.";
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
  const rows = plan.steps.map((step, index) => {
    const deadlines = [
      ["прибытие", step.arrival_deadline_hours], ["завершение", step.completion_deadline_hours],
      ["целевое завершение", step.completion_target_hours],
    ].filter(([, limit]) => limit !== null).map(([label, limit]) => `${label} до ${labMetric(limit, "hour")}`);
    return labRow(`${index + 1}. ${step.label}`, [step.node,
      labMetric(step.arrival_hours, "hour"), labMetric(step.completion_hours, "hour"),
      deadlines.join(" · ") || "—", labMetric(step.travel_hours, "hour"), labMetric(step.distance_km),
      labMetric(step.loss_rub, "RUB"), labMetric(step.penalty_rub, "RUB")]);
  });
  document.querySelector(selector).replaceChildren(...rows);
}

function renderNavigation(result) {
  const start = result.source.plan_start ? ` Начало планирования: ${result.source.plan_start}.` : "";
  const shiftEnd = result.inputs.crew.shift_end_hours;
  const shift = shiftEnd == null ? "" : ` Доступность бригады до ${labMetric(shiftEnd, "hour")} ч от начала расчёта.`;
  document.querySelector("#navigation-context").textContent = `Бригада ${result.crew_id}. Допустимо ${result.feasible_orders} из ${result.evaluated_orders} проверенных порядков.${start}${shift}`;
  navigationList("#navigation-notes", result.source.notes || [], "Дополнительные допущения источника не указаны.");
  navigationList("#navigation-unassigned", result.unassigned.map((job) =>
    `${job.id} · ${job.label}: ${job.reasons.join("; ") || "причина не указана"}`), "Нераспределённых работ нет.");
  const feasible = result.status === "succeeded" && result.plans.shortest && result.plans.economic;
  document.querySelector("#navigation-plans").hidden = !feasible;
  document.querySelector("#navigation-outcome").textContent = feasible
    ? `Разница в пользу маршрута с минимумом затрат — ${labMetric(result.savings_rub, "RUB")} ₽.`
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
  read: (form) => {
    const { case: option, speed_kmh: speed, loss_d: loss, shift_hours: shift } = form.elements;
    if (option.value === "archive") return { case: "archive" };
    if (option.value === "incidents") {
      return { case: "incidents", incident_ids: incidentIds, start_office_id: startOfficeId };
    }
    const payload = { case: "reference", speed_kmh: speed.valueAsNumber, loss_d: loss.valueAsNumber };
    if (shift.value !== "") payload.shift_hours = shift.valueAsNumber;
    return payload;
  },
  render: renderNavigation,
  describe: (result) => `Источник: ${result.source.label} (${result.source.id}) · Модель: ${result.model_version}`,
});
