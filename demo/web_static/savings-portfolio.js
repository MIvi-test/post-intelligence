"use strict";

const portfolioEndpoint = "/api/demo/savings-portfolio";
const portfolioResources = {
  electricity: "Электроэнергия",
  heat: "Тепло",
  water: "Вода",
};
let portfolioDataset;

function portfolioDecimal(value) {
  return labMetric(value == null ? null : Number(value), "RUB");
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
    portfolioDecimal(candidate.capex_rub),
    portfolioDecimal(candidate.annual_net_savings_rub),
    candidate.overlap_key || "—",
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
    ["Бюджет, ₽", portfolioDecimal(result.budget_rub)],
    ["Горизонт, мес.", labMetric(result.horizon_months)],
    ["Вложения, ₽", portfolioDecimal(result.capex_rub)],
    ["Остаток бюджета, ₽", portfolioDecimal(result.remaining_budget_rub)],
    ["Чистая экономия, ₽/год", portfolioDecimal(result.annual_net_savings_rub)],
    ["Чистый эффект за горизонт с учётом вложений, ₽", portfolioDecimal(result.horizon_net_effect_rub)],
    ["Простая окупаемость, мес.", result.payback_months == null ? "—" : portfolioDecimal(result.payback_months)],
  ];
  document.querySelector("#portfolio-metrics").replaceChildren(...metrics.map(([label, value]) => labRow(label, [value])));
  portfolioRows("#portfolio-selected", result.selected.map((candidate) => labRow(candidate.title, [
    candidate.office_id,
    portfolioDecimal(candidate.capex_rub),
    portfolioDecimal(candidate.annual_net_savings_rub),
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
      budget_rub: form.elements.budget_rub.valueAsNumber,
      horizon_months: form.elements.horizon_months.valueAsNumber,
      mode: form.elements.mode.value,
      candidate_ids: selections.getAll("candidate_ids"),
      required_ids: selections.getAll("required_ids"),
    };
  },
  render: renderPortfolio,
  describe: (result) => `Данные ${portfolioDataset} · Модель ${result.model_version} · Проверено наборов ${labMetric(result.checked_combinations)}`,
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
    portfolioRows("#portfolio-candidates", options.candidates.map(portfolioCandidateRow), "Нет доступных мероприятий.", 8);
    portfolioRows("#portfolio-evidence", options.evidence.map((item) => labRow(item.title, [
      item.office_id,
      `С ${item.period_start} до ${item.period_end} (не включительно)`,
      portfolioDecimal(item.expected_kwh),
      portfolioDecimal(item.paired_kwh),
      portfolioDecimal(item.paired_rub),
      `${labMetric(item.covered_days)} из ${labMetric(item.total_days)}`,
      portfolioDecimal(item.capex_rub),
      item.origin,
    ])), "Нет оценок за прошлые периоды.", 9);
    status.textContent = `Каталог загружен · Набор данных ${portfolioDataset}`;
    document.querySelector("#portfolio-form button[type=submit]").disabled = false;
  } catch {
    status.dataset.tone = "error";
    status.textContent = "Не удалось загрузить каталог мероприятий. Обновите страницу.";
    evidenceStatus.textContent = "Не удалось загрузить оценки за прошлые периоды.";
  }
}

loadPortfolioOptions();
