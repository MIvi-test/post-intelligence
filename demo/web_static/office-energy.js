"use strict";

const byId = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const officeId = params.get("office_id");
const receiptUnits = {electricity: "kWh", heat: "Gcal", water: "m3", gas: "m3"};
const api = "/api/office-energy";
const formatter = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 });
const resources = { electricity: "Электричество", heat: "Тепло", water: "Вода", gas: "Газ" };
const units = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
let ledger;
let batchId;
const receiptForm = byId("receipt-form");
const receiptPhoto = byId("receipt-photo");
const receiptRecognize = byId("receipt-recognize");
let receiptSource = "manual";
let receiptRequestId;
let receiptInputVersion = 0;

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
  const receiptResource = receiptForm.elements.resource;
  const previousResource = receiptResource.value || params.get("resource");
  const receiptResources = data.receipt_resources ?? [...configured];
  receiptResource.replaceChildren(...receiptResources.map((id) => new Option(resources[id], id)));
  if (receiptResources.includes(previousResource)) receiptResource.value = previousResource;
  updateReceiptUnit();
  const receiptSection = byId("receipt-comparison");
  receiptSection.hidden = !receiptResources.length;
  byId("receipt-archive-source").hidden = !data.archive_receipt;
  const receiptTool = byId("receipt-tool");
  receiptTool.hidden = !data.can_import && !data.can_approve;
  if (location.hash === "#receipt-comparison" && !receiptSection.hidden && !receiptTool.hidden) {
    receiptTool.open = true;
    receiptSection.scrollIntoView();
  }
  byId("receipt-approval-note").hidden = data.can_approve;
  byId("receipt-confirmation").hidden = !data.can_approve;
  receiptForm.elements.confirmed.disabled = !data.can_approve;
  byId("receipt-save").hidden = !data.can_approve;
  if (receiptResources.length) loadReceiptHistory();
  if (!receiptResources.length && !data.can_configure) message("Для отделения ещё требуется настроить счётчик и тариф.");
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
  for (const row of result.rows) lines.push(displayCalendarDate(row.measured_at) + " · " + row.value + " " + (units[row.unit] || row.unit));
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

function updateReceiptUnit() {
  const resource = receiptForm.elements.resource.value;
  const meter = ledger?.meters.find((entry) => entry.resource === resource);
  byId("receipt-unit").textContent = units[meter?.unit ?? receiptUnits[resource]] || "";
}

function resetReceiptConfirmation() {
  receiptForm.elements.confirmed.checked = false;
  receiptRequestId = undefined;
  receiptInputVersion++;
  byId("receipt-status").textContent = "";
}

function receiptNumber(value, unit) {
  return value == null ? "нет данных" : formatter.format(Number(value)) + " " + unit;
}

function renderReceipts(receipts) {
  const list = byId("receipt-history");
  list.replaceChildren(...receipts.map(({inputs, comparison}) => {
    const item = document.createElement("li");
    const title = document.createElement("strong");
    title.textContent = resources[inputs.resource] + " · " + displayCalendarDate(inputs.start) + " — " + displayCalendarDate(inputs.end);
    const unit = units[comparison.unit] || comparison.unit;
    const volume = document.createElement("p");
    volume.textContent = "Объём по квитанции " + receiptNumber(inputs.quantity, unit) +
      " · расчёт " + receiptNumber(comparison.quantity, unit) +
      " · разница " + receiptNumber(comparison.quantity_delta, unit);
    const amount = document.createElement("p");
    amount.textContent = "Сумма по квитанции " + receiptNumber(inputs.amount_rub, "₽") +
      " · переменное начисление " + receiptNumber(comparison.variable_charge_rub, "₽") +
      (comparison.estimated ? " (оценка)" : "") + (inputs.amount_basis === "total"
        ? " · общая сумма сохранена справочно"
        : " · разница " + receiptNumber(comparison.amount_delta_rub, "₽"));
    item.append(title, volume, amount);
    return item;
  }));
  byId("receipt-history-status").textContent = receipts.length ? "" : "Сверок ещё нет.";
}

async function loadReceiptHistory() {
  try {
    const result = await request(api + "/receipts?" + new URLSearchParams({office_id: officeId}));
    renderReceipts(result.receipts);
  } catch (error) {
    byId("receipt-history-status").textContent = error.message;
  }
}

receiptForm.addEventListener("input", (event) => {
  if (event.target === receiptForm.elements.confirmed) return;
  resetReceiptConfirmation();
  updateReceiptUnit();
});

receiptPhoto.addEventListener("change", async () => {
  const file = receiptPhoto.files[0];
  const canvas = byId("receipt-preview");
  resetReceiptConfirmation();
  for (const name of ["start", "end"]) receiptForm.elements[name].value = params.get(name) || "";
  for (const name of ["quantity", "amount_rub", "amount_basis"]) receiptForm.elements[name].value = "";
  receiptSource = "manual";
  canvas.hidden = true;
  receiptRecognize.disabled = !file;
  byId("receipt-ocr-status").textContent = "";
  if (!file || file.size > 4 * 1024 * 1024) return;
  try {
    const image = await createImageBitmap(file);
    try {
      if (receiptPhoto.files[0] !== file) return;
      const factor = Math.min(1, 420 / Math.max(image.width, image.height));
      canvas.width = Math.max(1, Math.floor(image.width * factor));
      canvas.height = Math.max(1, Math.floor(image.height * factor));
      canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
      canvas.hidden = false;
    } finally {
      image.close();
    }
  } catch {
    canvas.hidden = true;
  }
});

receiptRecognize.addEventListener("click", async () => {
  const file = receiptPhoto.files[0];
  if (!file) return;
  const version = receiptInputVersion;
  const status = byId("receipt-ocr-status");
  receiptRecognize.disabled = true;
  status.textContent = "Распознаём квитанцию…";
  try {
    const {candidates, missing} = await request(api + "/receipt-ocr", {content_base64: await readUpload(file, 4)});
    if (receiptPhoto.files[0] !== file) return;
    if (version !== receiptInputVersion) {
      status.textContent = "Форма изменилась во время распознавания. Повторите распознавание или продолжите вручную.";
      return;
    }
    resetReceiptConfirmation();
    for (const name of ["start", "end", "quantity", "amount_rub", "amount_basis"]) {
      if (candidates[name] != null || (name !== "start" && name !== "end")) {
        receiptForm.elements[name].value = candidates[name] ?? "";
      }
    }
    receiptSource = Object.values(candidates).some((value) => value !== null) ? "ocr" : "manual";
    const warnings = [];
    if (missing.length) warnings.push("Введите вручную " + missing.join(", ") + ".");
    if (candidates.unit) {
      const availableReceiptResources = ledger.receipt_resources ?? [...new Set(ledger.meters.map((meter) => meter.resource))];
      const resourcesForUnit = availableReceiptResources.filter((resource) => receiptUnits[resource] === candidates.unit);
      if (resourcesForUnit.length === 1) receiptForm.elements.resource.value = resourcesForUnit[0];
      else warnings.push("Проверьте ресурс. В квитанции распознана единица " + (units[candidates.unit] || candidates.unit) + ".");
      updateReceiptUnit();
    }
    status.textContent = ["Сверьте предложенные значения с квитанцией.", ...warnings].join(" ");
  } catch (error) {
    if (receiptPhoto.files[0] === file) status.textContent = error.message;
  } finally {
    receiptRecognize.disabled = !receiptPhoto.files.length;
  }
});

receiptForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  const status = byId("receipt-status");
  if (button) button.disabled = true;
  try {
    const data = Object.fromEntries(new FormData(receiptForm));
    receiptRequestId ??= Array.from(crypto.getRandomValues(new Uint8Array(16)),
      (value) => value.toString(16).padStart(2, "0")).join("");
    status.textContent = "Сравниваем с начислением…";
    await request(api + "/receipt-compare", {
      ...data, confirmed: receiptForm.elements.confirmed.checked, source: receiptSource, request_id: receiptRequestId,
    });
    receiptForm.elements.confirmed.checked = false;
    status.textContent = "Сверка сохранена.";
    await loadReceiptHistory();
  } catch (error) {
    status.textContent = error.message;
  } finally {
    if (button) button.disabled = false;
  }
});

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
  receiptForm.elements.start.value = params.get("start") || "";
  receiptForm.elements.end.value = params.get("end") || "";
  byId("registry-link").href = "/registry?" + new URLSearchParams({ id: officeId });
  request(api + "?" + new URLSearchParams({ office_id: officeId })).then(render).catch((error) => message(error.message));
} else {
  message("Выберите отделение в реестре.");
}
