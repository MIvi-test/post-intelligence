"use strict";

const portfolioEndpoint = "/api/demo/savings-portfolio";
const portfolioResources = {
  electricity: "Электроэнергия",
  heat: "Тепло",
  water: "Вода",
};
const portfolioForm = document.querySelector("#portfolio-form");
const portfolioResults = document.querySelector("#portfolio-results");
let portfolioDataset;

function portfolioNumber(value, unit) {
  return labMetric(value == null ? null : Number(value), unit);
}

function portfolioCheckbox(name, candidate, checked) {
  const input = document.createElement("input");
  input.type = "checkbox";
  input.name = name;
  input.value = candidate.id;
  input.checked = checked;
  const action = name === "candidate_ids" ? "Учитывать" : "Обязательное мероприятие";
  input.setAttribute("aria-label", `${action} — ${candidate.title}, ${candidate.office_id}`);
  const cell = document.createElement("td");
  cell.append(input);
  return cell;
}

function portfolioCandidateRow(candidate) {
  const row = labRow(candidate.title, [
    candidate.office_id,
    portfolioResources[candidate.resource] || candidate.resource,
    portfolioNumber(candidate.capex_rub, "RUB"),
    portfolioNumber(candidate.annual_net_savings_rub, "RUB"),
  ]);
  const included = portfolioCheckbox("candidate_ids", candidate, true);
  const required = portfolioCheckbox("required_ids", candidate, false);
  const includedInput = included.firstElementChild;
  const requiredInput = required.firstElementChild;
  includedInput.addEventListener("change", () => {
    requiredInput.disabled = !includedInput.checked;
    if (!includedInput.checked) requiredInput.checked = false;
  });
  row.append(included, required);
  return row;
}

function portfolioRows(selector, rows, emptyText, columns) {
  const body = document.querySelector(selector);
  if (rows.length) {
    body.replaceChildren(...rows);
    return;
  }
  const row = document.createElement("tr");
  const cell = document.createElement("td");
  cell.colSpan = columns;
  cell.textContent = emptyText;
  row.append(cell);
  body.replaceChildren(row);
}

function renderPortfolio(result) {
  const infeasible = result.status === "infeasible";
  const manual = result.mode === "manual";
  const outcome = document.querySelector("#portfolio-outcome");
  outcome.dataset.tone = infeasible ? "error" : "success";
  if (infeasible) {
    outcome.textContent = manual
      ? "Ручной набор нарушает ограничения."
      : "Подобрать портфель с заданными ограничениями не удалось.";
  } else {
    outcome.textContent = manual ? "Ручной набор допустим." : "Оптимальный портфель рассчитан.";
  }
  const metrics = [
    ["Бюджет, ₽", portfolioNumber(result.budget_rub, "RUB")],
    ["Горизонт, мес.", labMetric(result.horizon_months)],
    ["Вложения, ₽", portfolioNumber(result.capex_rub, "RUB")],
    ["Остаток бюджета, ₽", portfolioNumber(result.remaining_budget_rub, "RUB")],
    ["Чистая экономия, ₽/год", portfolioNumber(result.annual_net_savings_rub, "RUB")],
    ["Чистый эффект за горизонт с учётом вложений, ₽", portfolioNumber(result.horizon_net_effect_rub, "RUB")],
    ["Простая окупаемость, мес.", portfolioNumber(result.payback_months)],
  ];
  document.querySelector("#portfolio-metrics").replaceChildren(...metrics.map(([label, value]) => labRow(label, [value])));
  portfolioRows("#portfolio-selected", result.selected.map((candidate) => labRow(candidate.title, [
    candidate.office_id,
    portfolioNumber(candidate.capex_rub, "RUB"),
    portfolioNumber(candidate.annual_net_savings_rub, "RUB"),
    candidate.required ? "Обязательное" : "Выбрано",
  ])), "Нет выбранных мероприятий.", 5);
  portfolioRows("#portfolio-excluded", result.excluded.map((candidate) => labRow(candidate.title, [
    candidate.office_id,
    candidate.reason,
  ])), "Нет исключённых мероприятий.", 3);
  const warnings = document.querySelector("#portfolio-warnings");
  warnings.replaceChildren(...result.warnings.map((warning) => {
    const item = document.createElement("li");
    item.textContent = warning;
    return item;
  }));
  warnings.hidden = result.warnings.length === 0;
}

bindLabScenario({
  name: "portfolio",
  endpoint: portfolioEndpoint,
  freezeForm: true,
  read: (form) => {
    const selections = new FormData(form);
    return {
      budget_rub: form.elements.budget_rub.value,
      horizon_months: form.elements.horizon_months.valueAsNumber,
      mode: form.elements.mode.value,
      candidate_ids: selections.getAll("candidate_ids"),
      required_ids: selections.getAll("required_ids"),
    };
  },
  render: renderPortfolio,
  describe: (result) => `Модель ${result.model_version} · Проверено наборов ${labMetric(result.checked_combinations)}`,
});

portfolioForm.addEventListener("change", () => {
  if (portfolioResults.hidden) return;
  portfolioResults.hidden = true;
  document.querySelector("#portfolio-status").textContent = "Параметры изменились. Запустите новый расчёт.";
});

async function loadPortfolioOptions() {
  const status = document.querySelector("#portfolio-status");
  const evidenceStatus = document.querySelector("#portfolio-evidence-status");
  try {
    const response = await fetch(`${portfolioEndpoint}/options`);
    const options = await response.json();
    if (!response.ok) {
      status.textContent = options.error || "Не удалось загрузить каталог мероприятий.";
      status.dataset.tone = "error";
      evidenceStatus.textContent = "Не удалось загрузить оценки за прошлые периоды.";
      return;
    }
    portfolioDataset = options.dataset_id;
    portfolioRows("#portfolio-candidates", options.candidates.map(portfolioCandidateRow), "Нет доступных мероприятий.", 7);
    portfolioRows("#portfolio-evidence", options.evidence.map((item) => labRow(item.title, [
      item.office_id,
      `С ${displayCalendarDate(item.period_start)} до ${displayCalendarDate(item.period_end)} (не включительно)`,
      portfolioNumber(item.expected_kwh),
      portfolioNumber(item.paired_kwh),
      portfolioNumber(item.paired_rub, "RUB"),
      `${labMetric(item.covered_days)} из ${labMetric(item.total_days)}`,
      portfolioNumber(item.capex_rub, "RUB"),
      item.origin === "paired_synthetic_model" ? "Синтетический архив" : item.origin,
    ])), "Нет оценок за прошлые периоды.", 9);
    status.textContent = `Каталог загружен · Набор данных ${portfolioDataset}`;
    portfolioForm.querySelector("button[type=submit]").disabled = !options.candidates.length;
  } catch {
    status.dataset.tone = "error";
    status.textContent = "Не удалось загрузить каталог мероприятий. Обновите страницу.";
    evidenceStatus.textContent = "Не удалось загрузить оценки за прошлые периоды.";
  }
}

loadPortfolioOptions();
