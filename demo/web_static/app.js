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
let manualMeters = [];
const maxManualRows = 48;

const resourceNames = { electricity: "Электроэнергия", heat: "Тепло", water: "Вода", gas: "Газ" };
const resourceUnits = { electricity: "kWh", heat: "Gcal", water: "m3", gas: "m3" };
const originLabel = (source) => ({ manual: "Ручной ввод", file: "Показания из файла" }[source] || "Синтетические данные");

const hasValue = (value) => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));
const format = (value, formatter = quantity) => hasValue(value) ? formatter.format(Number(value)) : "—";
const localUnit = (unit) => {
  const [quantityUnit, period] = (unit || "kWh").split("/");
  return ({ kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" }[quantityUnit] || quantityUnit)
    + (period === "day" ? "/день" : period ? "/" + period : "");
};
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
    resource: mode === "monthly" ? byId("resource").value : "electricity",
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
  text("usage-unit", localUnit(resourceUnits[selection().resource]));
  text("signal-unit", "");
  text("cost-caption", "Переменная часть");
  text("usage-caption", "Расход за выбранный период");
  text("signal-label", mode === "monthly" ? "Изменение расхода" : "Ночное отклонение");
  text("signal-caption", mode === "monthly" ? "Относительно периода сравнения" : "Относительно закрытых часов до периода");
  text("chart-title", mode === "monthly" ? "Сравнение периодов" : "Расход в закрытые часы");
  text("chart-description", "");
  byId("chart").replaceChildren(node("p", "empty-message", message));
  byId("diagnosis-content").replaceChildren(node("p", "empty-message", message));
  show("chart-legend", false);
  show("to-hourly", false);
  show("hourly-profile", false);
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
    byId("chart").replaceChildren(node("p", "empty-message", report.hourly_readings?.length
      ? "Для оценки расхода в закрытые часы нужны полные суточные профили."
      : "За этот период нет интервальных показаний."));
    legend([]);
    return;
  }
  const peak = Math.max(1, ...days.flatMap((row) => [Number(row.quantity) || 0, Number(row.expected_quantity) || 0]));
  const plot = node("div", "hour-grid");
  for (const row of days) {
    const title = displayDay(row.day, shortDate);
    const tooltip = [title, "Расход " + format(row.quantity), "База " + format(row.expected_quantity)].join(" · ");
    const line = node("div", "hour-column");
    if (row.status === "elevated") line.dataset.elevated = "true";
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
  const axis = node("div", "hour-axis");
  axis.setAttribute("aria-hidden", "true");
  axis.append(node("span", "", format(peak)), node("span", "", format(peak / 2)), node("span", "", "0"));
  const scroll = node("div", "hour-scroll");
  scroll.append(plot);
  const frame = node("div", "hour-frame");
  frame.append(axis, scroll);
  byId("chart").replaceChildren(frame);
  legend([["series-current", "Расход"], ["series-reference", "База"], ["series-elevated", "Расход выше базы"]]);
}

function hourlyProfile(report) {
  const content = byId("hourly-profile");
  const readings = report.hourly_readings || [];
  show("hourly-profile", readings.length > 0);
  if (!readings.length) return;
  const timeZone = report.period.timezone;
  const clock = new Intl.DateTimeFormat("ru-RU", { timeZone, hour: "2-digit", minute: "2-digit" });
  const unit = localUnit(report.accounting?.unit);
  const days = [...new Set(readings.map((row) => row.day))].sort();
  const select = node("select");
  for (const day of days) {
    const option = node("option", "", displayDay(day));
    option.value = day;
    select.append(option);
  }
  const label = node("label", "field", "День");
  label.append(select);
  const heading = node("div", "section-heading");
  heading.append(node("h2", "", "Потребление по часам"), label);
  const table = node("table");
  const columns = table.createTHead().insertRow();
  for (const title of ["Время · " + timeZone, "Расход, " + unit]) {
    const column = node("th", "", title);
    column.scope = "col";
    columns.append(column);
  }
  const body = table.createTBody();
  const updateDay = () => {
    body.replaceChildren(...readings.filter((row) => row.day === select.value).map((reading) => {
      const row = node("tr");
      row.append(node("td", "", clock.formatRange(new Date(reading.start), new Date(reading.end))),
        node("td", "", format(reading.quantity)));
      return row;
    }));
  };
  select.addEventListener("change", updateDay);
  updateDay();
  const wrap = node("div", "table-wrap");
  wrap.append(table);
  content.replaceChildren(heading, wrap);
}

function recommendation(card, tariffRows, source) {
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
    const button = node("button", "button button-subtle recommendation-work", "Зарегистрировать инцидент");
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const data = await request("/api/incidents/register", {
          ...source, office_id: card.office_id, recommendation_id: card.id,
        });
        window.location.assign("/incidents?" + new URLSearchParams({ id: data.incident.id }));
      } catch (error) {
        notice(error.message);
        button.disabled = false;
      }
    });
    container.append(button);
  }
  return container;
}

function render(report, source) {
  const monthly = report.mode === "monthly";
  const account = monthly ? report.current : report.accounting;
  const change = monthly ? report.comparison?.quantity?.relative : null;
  const cards = report.recommendations || [];
  const signal = cards.find((card) => card.status === "potential");
  const origin = report.source.readings === "manual_cumulative_registers" ? "manual"
    : report.source.data_origin === "uploaded_unverified" ? "file" : "archive";
  text("report-source", originLabel(origin));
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
  const signalCard = byId("signal-card");
  if (signalCard) {
    signalCard.dataset.tone = monthly
      ? (!hasValue(change) ? "" : Number(change) > 0.005 ? "warn" : Number(change) < -0.005 ? "good" : "")
      : (signal ? "warn" : "good");
  }
  text("signal-label", monthly ? "Изменение расхода" : "Ночной перерасход");
  text("signal-caption", monthly ? "Относительно периода сравнения" : "Сумма по выявленному эпизоду");
  text("usage-caption", hasValue(account?.quantity)
    ? (account?.estimated ? "Расход за период · пропорциональная оценка" : "Расход за выбранный период")
    : "Расход за весь период неизвестен");
  text("chart-title", monthly ? "Сравнение периодов" : "Расход в закрытые часы");
  const monthlyUnit = localUnit(report.comparison?.quantity_unit || report.unit);
  text("chart-description", monthly
    ? (report.comparison?.daily_normalized ? "Средний расход за день, " : "Потребление за месяц, ") + monthlyUnit
    : "Суточные суммы из почасовых показаний, кВт·ч");
  const electricity = report.resource === "electricity";
  show("to-hourly", monthly && electricity);
  if (monthly) {
    show("hourly-profile", false);
    monthlyChart(report);
    byId("diagnosis-content").replaceChildren(node("p", "empty-message", electricity
      ? "Для проверки ночной нагрузки нужен почасовой профиль."
      : "Месячные показания позволяют сравнить расход. Почасовая диагностика доступна для электроэнергии."));
  } else {
    hourlyProfile(report);
    hourlyChart(report);
    byId("diagnosis-content").replaceChildren(...(cards.length
      ? cards.map((card) => recommendation(card, account?.tariffs || [], source)) : [node("p", "empty-message", "Устойчивого ночного перерасхода за период не обнаружено.")]));
  }
  const issues = monthly ? account?.missing_exact_boundaries : account?.issues;
  const message = report.reason === "resource_not_applicable" ? "Выбранный ресурс не учитывается для этого отделения."
    : report.reason === "no_primary_cumulative_meter" ? "Для этого периода нет основного прибора."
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
    const source = selection();
    const result = await request("/api/demo", source);
    if (stamp === reportRequest) render(result, source);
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

function resetImport(keepManual = false) {
  importRequest++;
  currentPreview = undefined;
  if (!keepManual) closeManualForm();
  show("import-details", false);
  byId("partial").checked = false;
  byId("confirm").disabled = true;
  const canImport = window.peiCan("energy.import");
  byId("preview-sample").disabled = !canImport;
  byId("upload").disabled = !canImport;
  byId("manual-entry").disabled = !canImport || mode !== "monthly";
  byId("manual-preview").disabled = !canImport;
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
  const formatTime = (value) => displayCalendarDate(value.slice(0, 16));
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

async function previewImport(file, readings) {
  if (!byId("filters").reportValidity()) return;
  resetImport(Boolean(readings));
  if (file && (!file.size || file.size > 6 * 1024 * 1024)) {
    importStatus("Выберите непустой файл размером до 6 МБ.", "error");
    return;
  }
  const stamp = importRequest;
  byId("preview-sample").disabled = true;
  byId("upload").disabled = true;
  byId("manual-entry").disabled = true;
  byId("manual-preview").disabled = true;
  importStatus("Проверяем строки…");
  try {
    const payload = selection();
    if (file) payload.file = await encodeFile(file);
    if (readings) payload.readings = readings;
    const result = await request("/api/preview", payload);
    if (stamp !== importRequest) return;
    renderPreview(result);
    if (readings && !errorsPresent(result)) closeManualForm();
    importStatus(!result.candidates ? "Строк для подтверждения нет."
      : window.peiCan("energy.approve") ? "Проверьте строки перед подтверждением."
      : "Подтверждение доступно руководителю отделения.");
  } catch (error) {
    if (stamp === importRequest) importStatus(error.message, "error");
  } finally {
    if (stamp === importRequest) {
      const canImport = window.peiCan("energy.import");
      byId("preview-sample").disabled = !canImport;
      byId("upload").disabled = !canImport;
      byId("manual-entry").disabled = !canImport || mode !== "monthly";
      byId("manual-preview").disabled = !canImport;
    }
  }
}

function closeManualForm() {
  show("manual-form", false);
  byId("manual-entry").setAttribute("aria-expanded", "false");
  byId("manual-rows").replaceChildren();
  manualMeters = [];
}

function manualField(label, control) {
  const field = node("label", "field", label);
  field.append(control);
  return field;
}

function addManualRow() {
  const container = byId("manual-rows");
  const row = node("fieldset", "manual-row");
  const existing = container.children.length;
  const meter = node("select");
  meter.name = "meter_id";
  meter.required = true;
  if (manualMeters.length > 1) meter.append(new Option("Выберите прибор", ""));
  for (const option of manualMeters) {
    meter.append(new Option(option.id + " · " + localUnit(option.unit), option.id));
  }
  const time = node("input");
  time.type = "datetime-local";
  time.name = "measured_at";
  time.required = true;
  const dates = [byId("start").value, byId("end").value, byId("reference-start").value, byId("reference-end").value];
  if (dates[existing]) time.value = dates[existing] + "T00:00";
  const amount = node("input");
  amount.name = "value";
  amount.inputMode = "decimal";
  amount.pattern = "[0-9]+([.,][0-9]+)?";
  amount.required = true;

  const remove = node("button", "button button-subtle", "Убрать");
  remove.type = "button";
  remove.setAttribute("aria-label", "Убрать это показание");
  remove.addEventListener("click", () => {
    row.remove();
    updateManualRows();
  });
  const legend = node("legend", "visually-hidden", "Показание");
  row.append(legend, manualField("Прибор", meter), manualField("Местное время", time),
    manualField("Значение", amount), remove);
  container.append(row);
  updateManualRows();
}

function updateManualRows() {
  const rows = byId("manual-rows").children;
  for (let i = 0; i < rows.length; i++) {
    rows[i].querySelector("legend").textContent = "Показание " + (i + 1);
    rows[i].querySelector("button").disabled = rows.length <= 1;
  }
  byId("manual-add").disabled = rows.length >= maxManualRows;
}

async function openManualForm() {
  if (!window.peiCan("energy.import") || mode !== "monthly") return;
  const wasOpen = !byId("manual-form").hidden;
  if (!wasOpen && !byId("filters").reportValidity()) return;
  resetImport();
  if (wasOpen) return;
  const stamp = importRequest;
  const current = selection();
  byId("manual-entry").disabled = true;
  importStatus("Загружаем приборы…");
  try {
    const data = await request("/api/reading-options?" + new URLSearchParams(current));
    if (stamp !== importRequest) return;
    manualMeters = data.meters;
    if (!manualMeters.length) {
      importStatus("Для выбранного ресурса и периода нет накопительных приборов.", "error");
      return;
    }
    importStatus();
    const timezone = offices.find((office) => office.id === current.office_id)?.timezone;
    text("manual-context", "Время отделения" + (timezone ? " · " + timezone : "")
      + ". Для сравнения добавьте показания на границах обоих периодов.");
    addManualRow();
    show("manual-form", true);
    byId("manual-entry").setAttribute("aria-expanded", "true");
    byId("manual-rows").querySelector("select").focus();
  } catch (error) {
    if (stamp === importRequest) importStatus(error.message, "error");
  } finally {
    if (stamp === importRequest) byId("manual-entry").disabled = !window.peiCan("energy.import");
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
      render(result.report, { import_token: currentPreview.token });
      closeManualForm();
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
  show("resource-field", monthly);
  show("manual-entry", monthly);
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
byId("manual-entry").addEventListener("click", openManualForm);
byId("manual-add").addEventListener("click", () => {
  if (byId("manual-rows").children.length < maxManualRows) {
    addManualRow();
    byId("manual-rows").lastElementChild.querySelector("select").focus();
  }
});
byId("manual-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const readings = Array.from(byId("manual-rows").children, (row) => {
    const meter = manualMeters.find((entry) => entry.id === row.querySelector('[name="meter_id"]').value);
    return {
      meter_id: meter.id, unit: meter.unit,
      measured_at: row.querySelector('[name="measured_at"]').value,
      value: row.querySelector('[name="value"]').value.replace(",", "."),
    };
  });
  previewImport(undefined, readings);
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
    if (report.mode === "monthly" && report.resource in resourceNames) byId("resource").value = report.resource;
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
    render(report, { import_token: token });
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
      const resource = resourceNames[entry.resource];
      description.append(node("strong", "", resource ? label + " · " + resource : label),
        node("p", "", date + " · строк: " + quantity.format(entry.applied)
          + " · " + originLabel(entry.source).toLocaleLowerCase("ru-RU")));
      const open = node("button", "button button-subtle", "Открыть расчёт");
      open.type = "button";
      open.addEventListener("click", () => openSavedImport(entry.token, open));
      const actions = node("div", "history-actions");
      actions.append(open);
      for (const extension of ["csv", "xlsx"]) {
        const link = node("a", "button button-subtle", extension.toUpperCase());
        link.href = "/api/imports/" + encodeURIComponent(entry.token) + "/export." + extension;
        link.download = "energy-report." + extension;
        link.setAttribute("aria-label", "Скачать расчёт в " + extension.toUpperCase());
        actions.append(link);
      }
      row.append(description, actions);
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
