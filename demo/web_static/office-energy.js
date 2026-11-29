"use strict";

const byId = (id) => document.getElementById(id);
const officeId = new URLSearchParams(location.search).get("office_id");
const api = "/api/office-energy";
const formatter = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 });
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

function render(data) {
  ledger = data;
  byId("office-name").textContent = data.name + " · " + data.timezone;
  const meter = data.meters[0];
  byId("ledger-setup").hidden = Boolean(meter) || !data.can_configure;
  byId("ledger-readings").hidden = !meter;
  byId("ledger-calculation").hidden = !meter;
  byId("import-forms").hidden = !data.can_import;
  if (meter) byId("meter-id").textContent = meter.id;
  else if (!data.can_configure) message("Для отделения ещё требуется настроить счётчик и тариф.");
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
  for (const row of result.rows) lines.push(row.measured_at + " · " + row.value + " кВт·ч");
  for (const issue of result.issues) {
    const reason = issue.message === "duplicate reading" ? "Показание уже учтено" : issue.message;
    lines.push("Строка " + issue.line + " · " + reason);
  }
  byId("batch-items").replaceChildren(...lines.map((line) => {
    const item = document.createElement("li");
    item.textContent = line;
    return item;
  }));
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

function readUpload(file) {
  if (file.size > 6 * 1024 * 1024) throw new Error("Файл должен быть не больше 6 МБ.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Не удалось прочитать файл."));
    reader.readAsDataURL(file);
  });
}

onSubmit("configure", async (data) => {
  data.vat_included = data.vat_included === "" ? null : data.vat_included === "true";
  render(await request(api + "/configure", data));
  message("Счётчик и тариф сохранены.");
});
onSubmit("manual", async (data) => {
  byId("batch").hidden = true;
  showBatch(await request(api + "/preview", {
    readings: [{ ...data, meter_id: ledger.meters[0].id, unit: "kWh" }],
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
  const row = result.resources[0];
  const usage = row.quantity === null ? "Недостаточно показаний за выбранный период" :
    formatter.format(Number(row.quantity)) + " кВт·ч";
  const charge = row.variable_charge_rub === null ? "начисление недоступно" :
    formatter.format(Number(row.variable_charge_rub)) + " ₽";
  byId("calculation-result").textContent = usage + " · " + charge + (row.estimated ? " · оценка" : "");
});

if (officeId) {
  byId("registry-link").href = "/registry?" + new URLSearchParams({ id: officeId });
  request(api + "?" + new URLSearchParams({ office_id: officeId })).then(render).catch((error) => message(error.message));
} else {
  message("Выберите отделение в реестре.");
}
