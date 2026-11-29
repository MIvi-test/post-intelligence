"use strict";

const officeForm = document.querySelector("#office-form");
const officeSelect = officeForm.elements.office_id;
const officeDate = officeForm.elements.as_of;
const assetSelect = officeForm.elements.asset_id;
const replacementDate = officeForm.elements.replacement_date;
const catalogStatus = document.querySelector("#office-catalog-status");
const officeSubmit = officeForm.querySelector("button[type=submit]");
let catalogSequence = 0;

function officeOption(value, label) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = label;
  return option;
}

function updateReplacementDate() {
  const selected = Boolean(assetSelect.value);
  replacementDate.disabled = !selected;
  replacementDate.required = selected;
  if (selected && (!replacementDate.value || replacementDate.value < replacementDate.min || replacementDate.value > replacementDate.max)) {
    replacementDate.value = replacementDate.min;
  }
  if (!selected) replacementDate.value = "";
}

async function loadOfficeAssets() {
  const sequence = ++catalogSequence;
  assetSelect.replaceChildren(officeOption("", "Без замены — только прогноз"));
  assetSelect.disabled = true;
  officeSubmit.disabled = true;
  updateReplacementDate();
  if (!officeSelect.value || !officeDate.value || !officeDate.validity.valid) return;
  catalogStatus.textContent = "Загрузка активов…";
  try {
    const params = new URLSearchParams({ office_id: officeSelect.value, as_of: officeDate.value });
    const response = await fetch(`/api/demo/simulation/office/assets?${params}`);
    const data = await response.json();
    if (sequence !== catalogSequence) return;
    if (!response.ok) throw new Error(data.error || "Не удалось загрузить активы.");
    for (const asset of data.assets) {
      assetSelect.append(officeOption(asset.id, `${asset.type} · ${asset.id} · ${asset.quantity} шт.`));
    }
    const lastDay = new Date(`${data.end_exclusive}T00:00:00Z`);
    lastDay.setUTCDate(lastDay.getUTCDate() - 1);
    replacementDate.min = data.as_of;
    replacementDate.max = lastDay.toISOString().slice(0, 10);
    assetSelect.disabled = data.assets.length === 0;
    officeSubmit.disabled = false;
    catalogStatus.textContent = data.assets.length ? `Активных позиций: ${data.assets.length}. Дата замены — до ${replacementDate.max} включительно.` : "На дату среза активных позиций нет; доступен прогноз без замены.";
  } catch (error) {
    if (sequence !== catalogSequence) return;
    catalogStatus.textContent = error.message || "Не удалось загрузить активы.";
  }
}

officeSelect.addEventListener("change", loadOfficeAssets);
officeDate.addEventListener("change", loadOfficeAssets);
assetSelect.addEventListener("change", updateReplacementDate);

async function loadOfficeOptions() {
  try {
    const response = await fetch("/api/demo/simulation/office/options");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Не удалось загрузить отделения.");
    officeSelect.replaceChildren();
    if (!data.offices.length) {
      officeSelect.append(officeOption("", "Нет доступных отделений"));
      catalogStatus.textContent = "Нет доступных отделений для расчёта.";
      return;
    }
    for (const office of data.offices) {
      officeSelect.append(officeOption(office.id, `${office.name} · ${office.region_id} · ${office.timezone}`));
    }
    officeDate.min = data.date_min;
    officeDate.max = data.date_max;
    officeDate.value = data.date_max;
    officeSelect.disabled = false;
    officeDate.disabled = false;
    await loadOfficeAssets();
  } catch (error) {
    catalogStatus.textContent = error.message || "Не удалось загрузить отделения.";
  }
}

function renderOffice(result) {
  const before = new Map(result.baseline.analytical.risks.map((risk) => [risk.id, risk.probability]));
  const after = new Map(result.variant.analytical.risks.map((risk) => [risk.id, risk.probability]));
  const rows = result.asset_catalog.map((asset) => labRow(`${asset.type} · ${asset.id}`, [
    labMetric(asset.quantity, "failures"), labMetric(asset.age_years, "failures"),
    labMetric(before.get(asset.id), "probability"),
    result.forecast_only ? "—" : labMetric(after.get(asset.id), "probability"),
  ]));
  document.querySelector("#office-assets").replaceChildren(...rows);
  const total = result.baseline.analytical.expected_failures;
  document.querySelector("#office-summary").textContent = `Позиций в прогнозе: ${result.asset_catalog.length}. Ожидаемые первые отказы без замены: ${labMetric(total, "failures")}.`;
  document.querySelector("#office-comparison-wrap").hidden = result.forecast_only;
  if (!result.forecast_only) {
    document.querySelector("#office-comparison").replaceChildren(...labComparisonRows([
      ["expected_failures", "Ожидаемые первые отказы"],
      ["capex", "Стоимость замены по архиву, ₽"],
    ], result.comparison));
  }
}

bindLabScenario({
  name: "office",
  endpoint: "/api/demo/simulation/office",
  read: (form) => {
    const input = { office_id: form.elements.office_id.value, as_of: form.elements.as_of.value };
    if (form.elements.asset_id.value) {
      input.asset_id = form.elements.asset_id.value;
      input.replacement_date = form.elements.replacement_date.value;
    }
    return input;
  },
  render: renderOffice,
});

loadOfficeOptions();
