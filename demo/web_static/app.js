"use strict";

const byId = (id) => document.getElementById(id);
const text = (id, value) => { byId(id).textContent = value; };
const show = (id, visible) => { byId(id).hidden = !visible; };
const quantity = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const money = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1, signDisplay: "exceptZero" });
const shortDate = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", timeZone: "UTC" });
const fullDate = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const defaults = { monthly: ["2026-08-01", "2026-09-01"], hourly: ["2026-07-06", "2026-07-23"] };
let mode = "monthly";
let reportRequest = 0;
let importRequest = 0;
let currentPreview;
let historyRequest = 0;
let offices = [];

const hasValue = (value) => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));
const format = (value, formatter = quantity) => hasValue(value) ? formatter.format(Number(value)) : "—";
const localUnit = (unit) => ({ kWh: "кВт·ч", "kWh/day": "кВт·ч/день" }[unit] || unit || "кВт·ч");
const day = (value) => new Date(value + "T00:00:00Z");
const displayDay = (value, formatter = fullDate) => formatter.format(day(value));
const lastDay = (value) => new Date(day(value).getTime() - 86400000);
const range = (start, end) => fullDate.formatRange(day(start), lastDay(end));

function node(tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value !== undefined) element.textContent = value;
  return element;
}

async function request(path, payload) {
  const response = await fetch(path, payload === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Не удалось выполнить запрос.");
  return data;
}

function selection() {
  return {
    mode, office_id: byId("office").value, start: byId("start").value, end: byId("end").value,
    reference_start: byId("reference-start").value, reference_end: byId("reference-end").value,
    normalize_daily: byId("normalize").checked,
  };
}

function updateOffice() {
  const office = offices.find((row) => row.id === byId("office").value);
  text("top-office", "ОПС " + byId("office").value.split("-").at(-1));
  text("office-timezone", office ? office.timezone : "");
}

function notice(message) {
  text("report-notice", message);
  show("report-notice", Boolean(message));
}

function clearReport(message) {
  for (const id of ["usage-value", "cost-value", "signal-value"]) text(id, "—");
  text("usage-unit", "кВт·ч");
  text("signal-unit", "");
  text("cost-caption", "Переменная часть");
  text("usage-caption", "Расход за выбранный период");
  text("signal-label", mode === "monthly" ? "Изменение расхода" : "Ночное отклонение");
  text("signal-caption", mode === "monthly" ? "Относительно периода сравнения" : "Относительно закрытых часов до периода");
  text("chart-title", mode === "monthly" ? "Сравнение периодов" : "Расход в закрытые часы");
  byId("chart").replaceChildren(node("p", "empty-message", message));
  byId("diagnosis-content").replaceChildren(node("p", "empty-message", message));
  show("chart-legend", false);
  show("to-hourly", false);
  text("report-source", "Ожидается расчёт");
}

function legend(items) {
  const container = byId("chart-legend");
  container.replaceChildren(...items.map(([style, label]) => {
    const entry = node("span");
    entry.append(node("i", style), document.createTextNode(label));
    return entry;
  }));
  show("chart-legend", items.length !== 0);
}

function monthlyChart(report) {
  const rows = [[report.reference, "series-reference", "reference"], [report.current, "series-current", "current"]]
    .map(([row, style, key]) => [row && report.comparison?.daily_normalized
      ? { ...row, quantity: report.comparison.quantity[key] } : row, style]);
  if (rows.every(([row]) => !hasValue(row?.quantity))) {
    byId("chart").replaceChildren(node("p", "empty-message", "Для сравнения нужны точные граничные показания."));
    legend([]);
    return;
  }
  const peak = Math.max(1, ...rows.map(([row]) => hasValue(row?.quantity) ? Number(row.quantity) : 0));
  const plot = node("div", "month-chart");
  for (const [row, style] of rows) {
    if (!row) continue;
    const line = node("div", "month-series");
    const title = node("div", "month-label");
    title.append(node("span", "", range(row.start, row.end_exclusive)), node("b", "", format(row.quantity)));
    const track = node("div", "month-track");
    const bar = node("div", "month-fill " + style);
    bar.style.setProperty("--bar-size", (hasValue(row.quantity) ? Number(row.quantity) / peak * 100 : 0) + "%");
    track.append(bar);
    line.append(title, track);
    plot.append(line);
  }
  byId("chart").replaceChildren(plot);
  legend([["series-current", "Выбранный период"], ["series-reference", "Период сравнения"]]);
}

function hourlyChart(report) {
  const days = report.analytics?.days || [];
  if (!days.some((row) => hasValue(row.quantity))) {
    byId("chart").replaceChildren(node("p", "empty-message", "За этот период нет подходящих почасовых данных."));
    legend([]);
    return;
  }
  const peak = Math.max(1, ...days.flatMap((row) => [Number(row.quantity) || 0, Number(row.expected_quantity) || 0]));
  const plot = node("div", "hour-grid");
  for (const row of days) {
    const title = displayDay(row.day, shortDate);
    const tooltip = [title, "Расход " + format(row.quantity), "База " + format(row.expected_quantity)].join(" · ");
    const line = node("div", "hour-column");
    line.title = tooltip;
    line.setAttribute("aria-label", tooltip);
    const bars = node("div", "hour-plot");
    for (const [value, style] of [[row.expected_quantity, "series-reference"],
      [row.quantity, row.status === "elevated" ? "series-elevated" : "series-current"]]) {
      const bar = node("div", "hour-bar " + style);
      bar.style.setProperty("--bar-size", (hasValue(value) ? Number(value) / peak * 100 : 0) + "%");
      bars.append(bar);
    }
    const label = node("span", "hour-label", title.replace(/\s.*$/, ""));
    line.append(bars, label);
    plot.append(line);
  }
  const scroll = node("div", "hour-scroll");
  scroll.append(plot);
  byId("chart").replaceChildren(scroll);
  legend([["series-current", "Расход"], ["series-reference", "База"], ["series-elevated", "Расход выше базы"]]);
}

function recommendation(card, tariffRows) {
  const potential = card.status === "potential";
  const container = node("article", "diagnosis-note");
  container.dataset.kind = card.status;
  container.append(node("p", "diagnosis-kicker", potential ? "Сигнал к проверке" : "Нужны измерения"));
  const title = potential ? "Ночная нагрузка выше базы" : "Проверьте профиль и график";
  container.append(node("h3", "", title), node("p", "", card.action.summary));
  if (potential) {
    const metric = format(card.observation.excess) + " " + localUnit(card.unit);
    const cost = hasValue(card.observation.residual_cost_rub)
      ? " · " + format(card.observation.residual_cost_rub, money) + " ₽" : " · оценка в рублях недоступна";
    container.append(node("p", "calc-detail", metric + cost));
  }
  const details = node("details");
  details.append(node("summary", "", potential ? "Расчёт и что проверить" : "Какие данные нужны"));
  if (potential) {
    const observation = card.observation;
    details.append(node("p", "calc-detail", range(card.period.start, card.period.end_exclusive)));
    details.append(node("p", "calc-detail", "Расход " + format(observation.quantity)
      + " " + localUnit(card.unit) + " · база " + format(observation.baseline) + " " + localUnit(card.unit)));
    const usedTariffs = new Set((card.evidence || []).flatMap((item) => item.tariff_ids));
    const rates = tariffRows.filter((row) => usedTariffs.has(row.id))
      .map((row) => format(row.unit_rate, money) + " ₽/" + localUnit(row.unit));
    if (rates.length) details.append(node("p", "calc-detail", "Ставка: " + [...new Set(rates)].join(", ")));
    details.append(node("p", "calc-detail", observation.calculation));
    details.append(node("p", "calc-detail", "Оценка модельного остатка. Подтверждённая экономия пока неизвестна."));
  }
  const checks = node("ul");
  for (const item of card.action.checks || []) checks.append(node("li", "", item));
  details.append(checks);
  container.append(details);
  if (potential && window.peiCan("operations.create")) {
    const link = node("a", "button button-subtle recommendation-work", "Создать работу");
    link.href = "/operations?" + new URLSearchParams({ office_id: card.office_id, recommendation: card.id });
    container.append(link);
  }
  return container;
}

function render(report) {
  const monthly = report.mode === "monthly";
  const account = monthly ? report.current : report.accounting;
  const change = monthly ? report.comparison?.quantity?.relative : null;
  const cards = report.recommendations || [];
  const signal = cards.find((card) => card.status === "potential");
  text("report-source", report.source.data_origin === "uploaded_unverified" ? "Показания из файла" : "Синтетические данные");
  text("usage-value", format(account?.quantity));
  text("usage-unit", localUnit(report.unit || account?.unit));
  text("cost-value", format(account?.variable_charge_rub, money));
  const priorCharge = monthly ? report.reference?.variable_charge_rub : null;
  const costCaption = hasValue(account?.variable_charge_rub)
    ? (hasValue(priorCharge) ? "Период сравнения: " + format(priorCharge, money) + " ₽" : "Переменная часть по демо-тарифу")
    : "Переменное начисление неизвестно";
  text("cost-caption", costCaption);
  text("signal-value", monthly ? format(change, percent) : format(signal?.observation.excess));
  text("signal-unit", !monthly && signal ? localUnit(signal.unit) : "");
  text("signal-label", monthly ? "Изменение расхода" : "Ночной перерасход");
  text("signal-caption", monthly ? "Относительно периода сравнения" : "Сумма по выявленному эпизоду");
  text("usage-caption", hasValue(account?.quantity) ? "Расход за выбранный период" : "Расход за весь период неизвестен");
  text("chart-title", monthly ? "Сравнение периодов" : "Расход в закрытые часы");
  text("chart-description", monthly
    ? (report.comparison?.daily_normalized ? "Средний расход за день, кВт·ч/день" : "Потребление за месяц, кВт·ч")
    : "Суточные суммы из почасовых показаний, кВт·ч");
  show("to-hourly", monthly);
  if (monthly) {
    monthlyChart(report);
    byId("diagnosis-content").replaceChildren(node("p", "empty-message",
      "Месячные показания подходят для сравнения расхода. Для проверки ночной нагрузки нужен почасовой профиль."));
  } else {
    hourlyChart(report);
    byId("diagnosis-content").replaceChildren(...(cards.length
      ? cards.map((card) => recommendation(card, account?.tariffs || [])) : [node("p", "empty-message", "Устойчивого ночного перерасхода за период не обнаружено.")]));
  }
  const issues = monthly ? account?.missing_exact_boundaries : account?.issues;
  const message = report.reason === "no_primary_cumulative_meter" ? "Для этого периода нет основного прибора."
    : (issues?.length && !hasValue(account?.quantity)) ? "В показаниях есть пропуски. Итог за весь период неизвестен." : "";
  notice(message);
}

async function calculate() {
  if (!byId("filters").reportValidity()) return;
  const stamp = ++reportRequest;
  byId("calculate").disabled = true;
  clearReport("Выполняется расчёт…");
  notice("");
  try {
    const result = await request("/api/demo", selection());
    if (stamp === reportRequest) render(result);
  } catch (error) {
    if (stamp === reportRequest) {
      clearReport("Расчёт недоступен.");
      notice(error.message);
    }
  } finally {
    if (stamp === reportRequest) byId("calculate").disabled = false;
  }
}

function importStatus(value = "", tone = "") {
  text("import-status", value);
  byId("import-status").dataset.tone = tone;
}

function resetImport() {
  importRequest++;
  currentPreview = undefined;
  show("import-details", false);
  byId("partial").checked = false;
  byId("confirm").disabled = true;
  const canImport = window.peiCan("energy.import");
  byId("preview-sample").disabled = !canImport;
  byId("upload").disabled = !canImport;
  text("meter-identifiers", "");
  importStatus();
}

function errorsPresent(preview) {
  return preview.issues.some((issue) => issue.severity === "error");
}

function updateConfirm() {
  byId("confirm").disabled = !window.peiCan("energy.approve") || !currentPreview?.candidates ||
    (errorsPresent(currentPreview) && !byId("partial").checked);
}

const issueLabels = {
  "unknown meter_id": "Неизвестный код прибора.",
  "duplicate reading": "Повтор показания.",
  "invalid numeric value": "Некорректное числовое значение.",
  "reading meter or unit does not match": "Единица измерения не соответствует прибору.",
  "conflicting readings": "Несколько разных показаний на одну дату.",
  "reading interval overlaps another row in the batch": "Интервал пересекается с другой строкой файла.",
  "invalid numeric value for configured decimal separator": "Укажите число с точкой как десятичным разделителем.",
  "interval meter requires interval_start": "Для интервального прибора укажите начало интервала.",
};

function issueList(issues) {
  const list = node("ul", "issue-list");
  list.dataset.errors = issues.some((issue) => issue.severity === "error");
  for (const issue of issues) list.append(node("li", "", "Строка " + issue.line + " · " + (issueLabels[issue.message] || issue.message)));
  return list;
}

function renderPreview(preview) {
  currentPreview = preview;
  show("import-details", true);
  show("download-preview", preview.source === "archive" && preview.candidates > 0);
  show("preview-issues", Boolean(preview.issues.length));
  show("partial-field", errorsPresent(preview));
  show("preview-table", Boolean(preview.rows.length));
  text("preview-info", "К подтверждению: " + preview.candidates
    + " · показано: " + preview.rows.length + " · замечаний: " + preview.issue_count);
  byId("preview-issues").replaceChildren(issueList(preview.issues));
  text("meter-identifiers", "Приборы для выбранного периода: " + preview.meters.join(", "));
  text("interval-header", mode === "hourly" ? "Интервал (UTC)" : "Момент (UTC)");
  const formatTime = (value) => value.replace("T", " ").slice(0, 16);
  byId("preview-rows").replaceChildren(...preview.rows.map((reading) => {
    const row = node("tr");
    const timing = [reading.interval_start, reading.measured_at].filter(Boolean).map(formatTime).join(" — ");
    for (const value of [reading.meter_id, timing, reading.value, localUnit(reading.unit)]) row.append(node("td", "", value));
    return row;
  }));
  updateConfirm();
}

function encodeFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, content_base64: String(reader.result).split(",", 2)[1] });
    reader.onerror = () => reject(new Error("Файл не удалось прочитать."));
    reader.readAsDataURL(file);
  });
}

async function previewImport(file) {
  if (!byId("filters").reportValidity()) return;
  resetImport();
  if (file && (!file.size || file.size > 6 * 1024 * 1024)) {
    importStatus("Выберите непустой файл размером до 6 МБ.", "error");
    return;
  }
  const stamp = importRequest;
  byId("preview-sample").disabled = true;
  byId("upload").disabled = true;
  importStatus("Проверяем строки…");
  try {
    const payload = selection();
    if (file) payload.file = await encodeFile(file);
    const result = await request("/api/preview", payload);
    if (stamp !== importRequest) return;
    renderPreview(result);
    importStatus(!result.candidates ? "Строк для подтверждения нет."
      : window.peiCan("energy.approve") ? "Проверьте строки перед подтверждением."
      : "Подтверждение доступно руководителю отделения.");
  } catch (error) {
    if (stamp === importRequest) importStatus(error.message, "error");
  } finally {
    if (stamp === importRequest) {
      byId("preview-sample").disabled = false;
      byId("upload").disabled = false;
    }
  }
}

async function confirmImport() {
  if (!currentPreview) return;
  const stamp = importRequest;
  byId("confirm").disabled = true;
  importStatus("Подтверждаем импорт…");
  try {
    const result = await request("/api/confirm", { token: currentPreview.token, partial: byId("partial").checked });
    if (stamp !== importRequest) return;
    if (result.report) {
      ++reportRequest;
      byId("calculate").disabled = false;
      render(result.report);
      importStatus("Импорт подтверждён. Сохранено строк: " + result.receipt.applied + ".", "success");
      loadHistory();
    } else {
      importStatus("Импорт не подтверждён. Проверьте ошибки или выберите частичную загрузку.", "error");
      updateConfirm();
    }
  } catch (error) {
    if (stamp === importRequest) {
      importStatus(error.message, "error");
      updateConfirm();
    }
  }
}

function setMode(next) {
  mode = next;
  for (const button of document.querySelectorAll("[data-mode]")) {
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
  }
  const monthly = mode === "monthly";
  show("reference-fields", monthly);
  show("normalize-field", monthly);
  byId("reference-start").required = monthly;
  byId("reference-end").required = monthly;
  [byId("start").value, byId("end").value] = defaults[mode];
  byId("reference-start").value = "2025-08-01";
  byId("reference-end").value = "2025-09-01";
  resetImport();
}

for (const button of document.querySelectorAll("[data-mode]")) {
  button.addEventListener("click", () => {
    if (mode === button.dataset.mode) return;
    setMode(button.dataset.mode);
    calculate();
  });
}
byId("to-hourly").addEventListener("click", () => {
  setMode("hourly");
  calculate();
});
byId("filters").addEventListener("submit", (event) => {
  event.preventDefault();
  calculate();
});
byId("filters").addEventListener("change", () => {
  ++reportRequest;
  byId("calculate").disabled = false;
  resetImport();
  updateOffice();
  loadHistory();
  clearReport("Нажмите «Рассчитать», чтобы обновить отчёт.");
});
byId("preview-sample").addEventListener("click", () => previewImport());
byId("upload").addEventListener("change", (event) => {
  const file = event.target.files[0];
  if (file) previewImport(file);
  event.target.value = "";
});
byId("partial").addEventListener("change", updateConfirm);
byId("confirm").addEventListener("click", confirmImport);
byId("download-preview").addEventListener("click", () => {
  if (!currentPreview) return;
  const link = node("a");
  link.href = "/api/sample/" + encodeURIComponent(currentPreview.token);
  link.download = "example-readings.csv";
  link.click();
});
for (const item of document.querySelectorAll(".rail-nav a")) {
  item.addEventListener("click", () => {
    for (const link of document.querySelectorAll(".rail-nav a")) link.classList.toggle("rail-current", link === item);
  });
}

async function openSavedImport(token, trigger) {
  trigger.disabled = true;
  try {
    const saved = await request("/api/imports/" + encodeURIComponent(token));
    const report = saved.report;
    if (saved.office_id !== byId("office").value) return;
    setMode(report.mode);
    const period = report.mode === "monthly" ? report.current : report.period;
    if (period) {
      byId("start").value = period.start;
      byId("end").value = period.end_exclusive;
    }
    if (report.mode === "monthly" && report.reference) {
      byId("reference-start").value = report.reference.start;
      byId("reference-end").value = report.reference.end_exclusive;
      byId("normalize").checked = report.comparison?.daily_normalized === true;
    }
    ++reportRequest;
    byId("calculate").disabled = false;
    render(report);
    notice("Открыт сохранённый расчёт из журнала импорта.");
    byId("overview").scrollIntoView();
  } catch (error) {
    notice(error.message);
  } finally {
    trigger.disabled = false;
  }
}

async function loadHistory() {
  const stamp = ++historyRequest;
  const container = byId("history-results");
  container.replaceChildren(node("p", "empty-message", "Загружаем журнал…"));
  try {
    const data = await request("/api/imports?office_id=" + encodeURIComponent(byId("office").value));
    if (stamp !== historyRequest) return;
    if (!data.imports.length) {
      container.replaceChildren(node("p", "empty-message", "Подтверждённых партий пока нет."));
      return;
    }
    container.replaceChildren(...data.imports.map((entry) => {
      const row = node("article", "history-item");
      const description = node("div");
      const label = entry.mode === "hourly" ? "Почасовые показания" : "Месячные показания";
      const date = new Date(entry.saved_at).toLocaleString("ru-RU");
      description.append(node("strong", "", label),
        node("p", "", date + " · строк: " + quantity.format(entry.applied)
          + (entry.source === "file" ? " · из файла" : " · из демо-архива")));
      const open = node("button", "button button-subtle", "Открыть расчёт");
      open.type = "button";
      open.addEventListener("click", () => openSavedImport(entry.token, open));
      row.append(description, open);
      return row;
    }));
  } catch (error) {
    if (stamp === historyRequest) container.replaceChildren(node("p", "empty-message", error.message));
  }
}

async function initialize() {
  setMode("monthly");
  try {
    const catalogue = await request("/api/offices");
    offices = catalogue.offices;
    byId("office").replaceChildren(...offices.map((office) => {
      const option = node("option", "", office.name + " · " + office.region_id);
      option.value = office.id;
      return option;
    }));
    byId("office").value = offices.find((office) => office.id === "DEMO-OPS-0012")?.id || offices[0]?.id || "";
    byId("office").disabled = false;
    text("dataset-id", catalogue.dataset_id);
    updateOffice();
    loadHistory();
    await calculate();
  } catch (error) {
    clearReport("Не удалось загрузить отделения.");
    notice(error.message);
  }
}
window.peiSession.then(initialize);
