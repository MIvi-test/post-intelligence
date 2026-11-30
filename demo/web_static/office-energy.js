"use strict";

const byId = (id) => document.getElementById(id);
const officeId = new URLSearchParams(location.search).get("office_id");
const api = "/api/office-energy";
const formatter = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 });
const resources = { electricity: "Электричество", heat: "Тепло", water: "Вода", gas: "Газ" };
const units = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
let ledger;
let batchId;

async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, office_id: officeId }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Не удалось выполнить запрос.");
  return data;
}

function message(text = "") {
  byId("ledger-message").textContent = text;
}

function items(id, lines) {
  byId(id).replaceChildren(...lines.map((line) => {
    const item = document.createElement("li");
    item.textContent = line;
    return item;
  }));
}

function meterName(meter) {
  return resources[meter.resource] + " · " + meter.serial + " · " + units[meter.unit] +
    (meter.removed_at ? " · снят" : "");
}

function localDate(value, timezone) {
  return new Intl.DateTimeFormat("ru-RU", { timeZone: timezone }).format(new Date(value));
}

function render(data) {
  ledger = data;
  byId("office-name").textContent = data.name + " · " + data.timezone;
  const configured = new Set(data.meters.map((meter) => meter.resource));
  const available = Object.keys(resources).filter((resource) => !configured.has(resource));
  byId("configure").elements.resource.replaceChildren(...available.map((id) => new Option(resources[id], id)));
  byId("replace-meter").elements.meter_id.replaceChildren(...data.meters.filter((meter) => !meter.removed_at)
    .map((meter) => new Option(meterName(meter), meter.id)));
  byId("change-tariff").elements.resource.replaceChildren(...Array.from(configured, (id) => new Option(resources[id], id)));
  byId("manual").elements.meter_id.replaceChildren(...data.meters.map((meter) => new Option(meterName(meter), meter.id)));
  byId("ledger-setup").hidden = !available.length || !data.can_configure;
  byId("ledger-changes").hidden = !configured.size || !data.can_configure;
  byId("ledger-readings").hidden = !configured.size;
  byId("ledger-calculation").hidden = !configured.size;
  byId("import-forms").hidden = !data.can_import;
  items("meter-list", data.meters.map((meter) => meterName(meter) + " · " + meter.id));
  items("tariff-list", data.tariffs.map((tariff) => resources[tariff.resource] + " · " +
    localDate(tariff.start, data.timezone) + " — " + localDate(tariff.end, data.timezone) + " · " +
    formatter.format(Number(tariff.rate)) + " ₽/" + units[tariff.unit] + " · версия " + tariff.version));
  if (!configured.size && !data.can_configure) message("Для отделения ещё требуется настроить счётчик и тариф.");
}

function showBatch(result) {
  byId("batch").hidden = false;
  byId("confirm").hidden = !result.can_confirm || !ledger.can_approve;
  batchId = result.batch_id;
  const lines = result.status === "preview"
    ? ["Новых показаний " + result.candidates]
    : [result.status === "blocked" ? "Партия не принята. Исправьте ошибки." : "Партия уже обработана."];
  if (result.status === "preview" && result.candidates && !ledger.can_approve) {
    lines.push("Подтверждение доступно пользователю с правом подтверждения, загрузившему партию.");
  }
  for (const row of result.rows) lines.push(row.measured_at + " · " + row.value + " " + (units[row.unit] || row.unit));
  for (const issue of result.issues) {
    const reason = issue.message === "duplicate reading" ? "Показание уже учтено" : issue.message;
    lines.push("Строка " + issue.line + " · " + reason);
  }
  items("batch-items", lines);
}

function onSubmit(id, handler) {
  byId(id).addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter;
    if (button) button.disabled = true;
    message();
    try {
      await handler(Object.fromEntries(new FormData(event.currentTarget)));
    } catch (error) {
      message(error.message);
    } finally {
      if (button) button.disabled = false;
    }
  });
}

function readUpload(file, maxMb = 6) {
  if (file.size > maxMb * 1024 * 1024) throw new Error("Файл должен быть не больше " + maxMb + " МБ.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Не удалось прочитать файл."));
    reader.readAsDataURL(file);
  });
}

const photo = byId("meter-photo");
const preview = byId("meter-photo-preview");
const recognize = byId("recognize");
const candidates = byId("ocr-candidates");
const ocrMessage = byId("ocr-message");
const meterSelect = byId("manual").elements.meter_id;
let photoUrl;
let recognitionRequest = 0;

function resetRecognition() {
  ++recognitionRequest;
  recognize.disabled = !photo.files.length;
  candidates.replaceChildren();
  ocrMessage.textContent = "";
}

meterSelect.addEventListener("change", resetRecognition);
photo.addEventListener("change", () => {
  if (photoUrl) URL.revokeObjectURL(photoUrl);
  preview.removeAttribute("src");
  const file = photo.files[0];
  preview.hidden = !file;
  resetRecognition();
  photoUrl = file ? URL.createObjectURL(file) : null;
  if (photoUrl) preview.src = photoUrl;
});
recognize.addEventListener("click", async () => {
  const file = photo.files[0];
  const manual = byId("manual");
  const meterId = meterSelect.value;
  if (!file || !meterId) return;
  const version = ++recognitionRequest;
  recognize.disabled = true;
  candidates.replaceChildren();
  ocrMessage.textContent = "Распознаём показание…";
  try {
    const data = await request(api + "/ocr", { meter_id: meterId, content_base64: await readUpload(file, 4) });
    if (version !== recognitionRequest || meterSelect.value !== meterId) return;
    ocrMessage.textContent = data.candidates.length ? "Сверьте число с фото и выберите подходящее." :
      "Число не распознано. Обрежьте фото до строки показания или введите число вручную.";
    candidates.replaceChildren(...data.candidates.map((candidate) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button button-subtle";
      button.textContent = "Использовать " + candidate.value + " · OCR " + candidate.confidence + "%";
      button.addEventListener("click", () => {
        if (manual.elements.meter_id.value !== meterId) {
          ocrMessage.textContent = "Счётчик изменился. Сверьте выбранный прибор и повторите распознавание.";
          return;
        }
        manual.elements.value.value = candidate.value;
        manual.elements.value.focus();
        ocrMessage.textContent = "Проверьте число и дату, затем отправьте показание на проверку партии.";
      });
      item.append(button);
      return item;
    }));
  } catch (error) {
    if (version === recognitionRequest && meterSelect.value === meterId) ocrMessage.textContent = error.message;
  } finally {
    if (version === recognitionRequest) recognize.disabled = !photo.files.length;
  }
});

onSubmit("configure", async (data) => {
  data.vat_included = data.vat_included === "" ? null : data.vat_included === "true";
  render(await request(api + "/configure", data));
  message("Счётчик и тариф сохранены.");
});
onSubmit("replace-meter", async (data) => {
  render(await request(api + "/replace", data));
  message("Новый счётчик сохранён. Внесите граничные показания обоих приборов.");
});
onSubmit("change-tariff", async (data) => {
  data.vat_included = data.vat_included === "" ? null : data.vat_included === "true";
  render(await request(api + "/tariff", data));
  message("Новый тариф сохранён.");
});
onSubmit("manual", async (data) => {
  byId("batch").hidden = true;
  const meter = ledger.meters.find((entry) => entry.id === data.meter_id);
  showBatch(await request(api + "/preview", {
    readings: [{ ...data, unit: meter.unit }],
  }));
});
onSubmit("upload", async ({ file }) => {
  byId("batch").hidden = true;
  showBatch(await request(api + "/preview", {
    file: { name: file.name, content_base64: await readUpload(file) },
  }));
});
byId("confirm").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const receipt = await request(api + "/confirm", { batch_id: batchId });
    showBatch(receipt);
    if (receipt.status !== "blocked") message("Подтверждено показаний: " + receipt.applied);
  } catch (error) {
    message(error.message);
  } finally {
    button.disabled = false;
  }
});
onSubmit("calculate", async (data) => {
  byId("calculation-result").textContent = "";
  const result = await request(api + "/calculate", data);
  items("calculation-result", result.resources.map((row) => {
    const usage = row.quantity === null ? "недостаточно показаний" :
      formatter.format(Number(row.quantity)) + " " + units[row.unit];
    const charge = row.variable_charge_rub === null ? "начисление недоступно" :
      formatter.format(Number(row.variable_charge_rub)) + " ₽";
    return resources[row.resource] + " · " + usage + " · " + charge + (row.estimated ? " · оценка" : "");
  }));
});

if (officeId) {
  byId("registry-link").href = "/registry?" + new URLSearchParams({ id: officeId });
  request(api + "?" + new URLSearchParams({ office_id: officeId })).then(render).catch((error) => message(error.message));
} else {
  message("Выберите отделение в реестре.");
}
