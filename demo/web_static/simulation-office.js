"use strict";

const officeForm = document.querySelector("#office-form");
const officeSelect = officeForm.elements.office_id;
const officeDate = officeForm.elements.as_of;
const assetSelect = officeForm.elements.asset_id;
const replacementDate = officeForm.elements.replacement_date;
const catalogStatus = document.querySelector("#office-catalog-status");
const officeSubmit = officeForm.querySelector("button[type=submit]");
const officeResults = document.querySelector("#office-results");
const officeStatus = document.querySelector("#office-status");
const ageFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const assetTypes = {
  lighting: "Освещение", pc: "Компьютер", pos: "Касса", scanner: "Сканер",
  convector: "Конвектор", hvac: "Кондиционер", printer: "Принтер", scales: "Весы",
  network: "Сетевое оборудование", ups: "ИБП", security: "Охранное оборудование",
  kettle: "Чайник", gas_boiler: "Газовый котёл", heat_exchanger: "Теплообменник",
  fan: "Вентилятор", water_heater: "Водонагреватель", pump: "Насос",
};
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

function clearOfficeResult() {
  if (officeResults.hidden) return;
  officeResults.hidden = true;
  officeStatus.textContent = "Параметры изменились. Запустите новый расчёт.";
}

async function loadOfficeAssets() {
  const sequence = ++catalogSequence;
  clearOfficeResult();
  assetSelect.replaceChildren(officeOption("", "Без замены — только прогноз"));
  assetSelect.disabled = true;
  officeSubmit.disabled = true;
  updateReplacementDate();
  if (!officeDate.value || !officeDate.validity.valid) {
    catalogStatus.textContent = "Выберите дату среза в пределах архива.";
    return;
  }
  catalogStatus.textContent = "Загрузка активов…";
  try {
    const params = new URLSearchParams({ office_id: officeSelect.value, as_of: officeDate.value });
    const response = await fetch(`/api/demo/simulation/office/assets?${params}`);
    const data = await response.json();
    if (sequence !== catalogSequence) return;
    if (!response.ok) throw new Error(data.error || "Не удалось загрузить активы.");
    for (const asset of data.assets) {
      assetSelect.append(officeOption(asset.id, `${assetTypes[asset.type] ?? asset.type} · ${asset.id}`));
    }
    const lastDay = new Date(`${data.end_exclusive}T00:00:00Z`);
    lastDay.setUTCDate(lastDay.getUTCDate() - 1);
    replacementDate.min = data.as_of;
    replacementDate.max = lastDay.toISOString().slice(0, 10);
    const hasAssets = data.assets.length > 0;
    assetSelect.disabled = !hasAssets;
    officeSubmit.disabled = !hasAssets;
    catalogStatus.textContent = hasAssets
      ? `Активных позиций: ${data.assets.length}. Дата замены — до ${displayCalendarDate(replacementDate.max)} включительно.`
      : "На дату среза в архиве нет активных позиций для этого ОПС.";
  } catch (error) {
    if (sequence !== catalogSequence) return;
    catalogStatus.textContent = error.message || "Не удалось загрузить активы.";
  }
}

officeSelect.addEventListener("change", loadOfficeAssets);
officeDate.addEventListener("change", loadOfficeAssets);
assetSelect.addEventListener("change", () => {
  clearOfficeResult();
  updateReplacementDate();
});
replacementDate.addEventListener("change", clearOfficeResult);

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
    const initial = new URLSearchParams(location.search);
    const officeId = initial.get("office_id");
    if (data.offices.some((office) => office.id === officeId)) officeSelect.value = officeId;
    officeDate.value = initial.get("as_of") ?? data.date_max;
    if (!officeDate.value || !officeDate.validity.valid) officeDate.value = data.date_max;
    officeSelect.disabled = false;
    officeDate.disabled = false;
    await loadOfficeAssets();
  } catch (error) {
    catalogStatus.textContent = error.message || "Не удалось загрузить отделения.";
  }
}

function renderOffice(result) {
  const savedRun = document.querySelector("#office-saved-run");
  savedRun.hidden = !result.history_run;
  if (result.history_run) savedRun.href = `/simulation/history?id=${encodeURIComponent(result.history_run.id)}`;
  const before = new Map(result.baseline.analytical.risks.map((risk) => [risk.id, risk.probability]));
  const after = new Map(result.variant.analytical.risks.map((risk) => [risk.id, risk.probability]));
  const replacement = result.overrides.data?.replacements[0];
  const rows = result.asset_catalog.map((asset) => {
    const type = assetTypes[asset.type] ?? asset.type;
    const values = [asset.quantity, ageFormat.format(asset.age_years), labMetric(before.get(asset.id), "probability")];
    if (!result.forecast_only) values.push(labMetric(after.get(asset.id), "probability"));
    return labRow(`${type} · ${asset.id}`, values);
  });
  document.querySelector("#office-variant-heading").hidden = result.forecast_only;
  document.querySelector("#office-assets").replaceChildren(...rows);
  const total = result.baseline.analytical.expected_failures;
  document.querySelector("#office-summary").textContent = `Позиций в прогнозе: ${result.asset_catalog.length}. Ожидаемые первые отказы без замены: ${labMetric(total, "failures")}.`;
  document.querySelector("#office-comparison-wrap").hidden = result.forecast_only;
  if (!result.forecast_only) {
    document.querySelector("#office-replacement-summary").textContent = `Замена ${replacement.id} с ${displayCalendarDate(replacement.date)}.`;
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
    if (form.elements.save.checked) input.save = true;
    if (form.elements.asset_id.value) {
      input.asset_id = form.elements.asset_id.value;
      input.replacement_date = form.elements.replacement_date.value;
    }
    return input;
  },
  render: renderOffice,
  describe: (result) => `${result.office_id} · Срез ${displayCalendarDate(result.period.start)} · Прогноз на 365 дней · Модели ${Object.values(result.versions).join(", ")}`,
  freezeForm: true,
});

loadOfficeOptions();
