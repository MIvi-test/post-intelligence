"use strict";

const $ = (id) => document.getElementById(id);
const statusNames = {
  planned: "Запланировано", assigned: "Назначено", accepted: "Принято",
  in_progress: "В работе", completed: "Выполнено", verified: "Проверено",
  rejected: "Отклонено", cancelled: "Отменено",
};
const actionNames = {
  assigned: "Назначить", accepted: "Принять", in_progress: "Начать",
  completed: "Отметить выполнение", verified: "Подтвердить выполнение",
  rejected: "Отклонить", cancelled: "Отменить",
};
const transitions = {
  planned: ["assigned", "cancelled"],
  assigned: ["accepted", "rejected", "cancelled"],
  accepted: ["in_progress", "rejected", "cancelled"],
  in_progress: ["completed", "rejected", "cancelled"],
  completed: ["verified", "rejected"],
  rejected: ["assigned", "cancelled"],
};
const types = {
  cleaning: "Уборка", maintenance: "Техническое обслуживание", verification: "Поверка",
  repair: "Ремонт", inspection: "Осмотр", diagnosis: "Диагностика", modernization: "Модернизация",
};
const frequencies = {weekly: "Каждую неделю", monthly: "Каждый месяц"};
const requested = new URLSearchParams(location.search);
const officeSelect = $("operations-office");
const filters = $("work-filters");
const workForm = $("work-form");
const templateForm = $("template-form");
let offices = [];
let nextRefresh = 0;
let notificationRequest = 0;
let notificationKey;
let zone = "Europe/Moscow";

function element(tag, name, text) {
  const result = document.createElement(tag);
  if (name) result.className = name;
  if (text !== undefined) result.textContent = text;
  return result;
}

function options(select, values) {
  select.replaceChildren(...Object.entries(values).map(([value, label]) => new Option(label, value)));
}

function report(text = "", error = false) {
  const message = $("operations-message");
  message.hidden = !text;
  message.dataset.error = String(error);
  message.textContent = text;
}

async function request(path, payload) {
  const response = await fetch(path, payload === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || "Не удалось выполнить запрос.");
    error.status = response.status;
    throw error;
  }
  return data;
}

function selectedOffice() {
  return offices.find((office) => office.id === officeSelect.value);
}

function selectedRange() {
  if (!filters.reportValidity()) return null;
  const start = $("operations-start").value;
  const end = $("operations-end").value;
  if (start >= end) {
    report("Конечная дата должна быть позже начальной.", true);
    return null;
  }
  return {office_id: officeSelect.value, start, end};
}

function currentDay(timezone) {
  const parts = new Intl.DateTimeFormat("en-US", {
    year: "numeric", month: "2-digit", day: "2-digit", timeZone: timezone,
  }).formatToParts();
  const date = Object.fromEntries(parts.map(({type, value}) => [type, value]));
  return [date.year, date.month, date.day].join("-");
}

function addDays(day, offset) {
  const date = new Date(day + "T12:00:00Z");
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

function periods(period) {
  const today = currentDay(selectedOffice()?.timezone || zone);
  if (period === "month") {
    const start = today.slice(0, 7) + "-01";
    const nextMonth = new Date(start + "T12:00:00Z");
    nextMonth.setUTCMonth(nextMonth.getUTCMonth() + 1);
    $("operations-start").value = start;
    $("operations-end").value = nextMonth.toISOString().slice(0, 10);
  } else {
    $("operations-start").value = today;
    $("operations-end").value = addDays(today, Number(period));
  }
}

function dateHeading(day) {
  return new Intl.DateTimeFormat("ru-RU", {
    weekday: "long", day: "numeric", month: "long", timeZone: "UTC",
  }).format(new Date(day + "T12:00:00Z"));
}

function localTime(iso, {date = false} = {}) {
  if (!iso) return "";
  return new Intl.DateTimeFormat("ru-RU", {
    ...(date ? {day: "numeric", month: "short"} : {}),
    hour: "2-digit", minute: "2-digit", timeZone: zone,
  }).format(new Date(iso));
}

function badge(label, tone) {
  const result = element("span", "operations-state", label);
  if (tone) result.dataset.tone = tone;
  return result;
}

function buildTransition(work) {
  const allowed = work.allowed_transitions || transitions[work.status] || [];
  if (!allowed.length) return null;
  const panel = element("details", "operations-transition");
  const toggle = element("summary", "", "Изменить статус");
  const form = element("form");
  const fields = element("div", "operations-form-grid");
  const status = element("select");
  status.name = "status";
  options(status, Object.fromEntries(allowed.map((key) => [key, actionNames[key] || statusNames[key] || key])));
  const selectLabel = element("label", "field", "Действие");
  selectLabel.append(status);
  const assignee = element("input");
  assignee.name = "assignee";
  assignee.maxLength = 120;
  assignee.value = work.assignee || "";
  const assigneeLabel = element("label", "field", "Исполнитель");
  assigneeLabel.append(assignee);
  const updateAssignee = () => {
    const assigning = status.value === "assigned";
    assigneeLabel.hidden = !assigning;
    assignee.required = assigning;
  };
  status.addEventListener("change", updateAssignee);
  updateAssignee();
  fields.append(selectLabel, assigneeLabel);
  const note = element("input");
  note.name = "note";
  note.maxLength = 400;
  const noteLabel = element("label", "field", "Комментарий");
  noteLabel.append(note);
  const actions = element("div", "operations-actions");
  const save = element("button", "button button-primary", "Сохранить статус");
  save.type = "submit";
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = {id: work.id, status: status.value, expected_version: work.version};
    if (status.value === "assigned") payload.assignee = assignee.value.trim();
    if (note.value.trim()) payload.note = note.value.trim();
    await mutate(save, "/api/operations/transition", payload, () => "Статус работы обновлён.");
  });
  actions.append(save);
  form.append(fields, noteLabel, actions);
  panel.append(toggle, form);
  return panel;
}

function readCompletionPhoto(file) {
  if (file.size > 4 * 1024 * 1024) throw new Error("Выберите фото размером до 4 МБ.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Не удалось прочитать фото."));
    reader.readAsDataURL(file);
  });
}

function buildCompletion(work) {
  if (!work.completion_checklist?.length) return null;
  const panel = element("details", "operations-transition operations-completion");
  const form = element("form");
  const checklist = element("fieldset", "operations-checklist");
  checklist.append(element("legend", "", "Чек-лист выполнения"));
  for (const entry of work.completion_checklist) {
    const label = element("label");
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.name = "checked";
    checkbox.value = entry.id;
    checkbox.required = true;
    label.append(checkbox, " ", entry.label);
    checklist.append(label);
  }
  const photoLabel = element("label", "field", "Фото результата (JPEG или PNG, до 4 МБ)");
  const photo = element("input");
  photo.type = "file";
  photo.accept = "image/jpeg,image/png";
  photo.setAttribute("capture", "environment");
  photo.required = true;
  photoLabel.append(photo);
  const noteLabel = element("label", "field", "Комментарий");
  const note = element("textarea");
  note.required = true;
  note.maxLength = 400;
  note.rows = 3;
  noteLabel.append(note);
  const status = element("p", "operations-hint");
  status.setAttribute("role", "status");
  const submit = element("button", "button button-primary", "Отправить на проверку");
  submit.type = "submit";
  form.append(checklist, photoLabel, noteLabel, submit, status);
  panel.append(element("summary", "", "Отчёт о выполнении"), form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = "Отправляем отчёт…";
    try {
      const image = await readCompletionPhoto(photo.files[0]);
      try {
        await request("/api/operations/complete", {
          id: work.id, expected_version: work.version, checked: new FormData(form).getAll("checked"),
          note: note.value.trim(), photo_base64: image,
        });
      } catch (error) {
        if (error instanceof TypeError) {
          throw new Error("Не удалось подтвердить отправку. Проверьте связь и повторите запрос.");
        }
        throw error;
      }
      report("Отчёт сохранён. Работа передана на проверку.");
      try {
        await refresh();
        $("work-" + work.id)?.focus();
      } catch {
        status.textContent = "Отчёт сохранён. Обновите страницу, чтобы увидеть статус.";
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  return panel;
}

function renderCompletionEvidence(completion) {
  const section = element("div", "operations-completion-evidence");
  const checklist = element("ul", "operations-events");
  checklist.append(...completion.checklist.map(({label}) => element("li", "", label)));
  const link = element("a", "button button-subtle", "Открыть фото результата");
  link.href = completion.photo_url;
  link.target = "_blank";
  link.rel = "noopener";
  section.append(checklist, link);
  return section;
}

function buildHistory(work) {
  const panel = element("details", "operations-transition");
  const content = element("div", "operations-history");
  let loaded = false;
  panel.append(element("summary", "", "История работы"), content);
  panel.addEventListener("toggle", async () => {
    if (!panel.open || loaded) return;
    loaded = true;
    content.replaceChildren(element("p", "operations-hint", "Загружаем историю…"));
    try {
      const result = await request("/api/operations/" + encodeURIComponent(work.id));
      const list = element("ol", "operations-events");
      for (const event of result.history) {
        const item = element("li", "", (statusNames[event.status] || event.status) + " · "
          + localTime(event.recorded_at, {date: true}) + " · " + event.actor);
        if (event.note) item.append(element("p", "operations-hint", event.note));
        if (event.completion) item.append(renderCompletionEvidence(event.completion));
        list.append(item);
      }
      content.replaceChildren(list);
    } catch (error) {
      content.textContent = error.message;
      loaded = false;
    }
  });
  return panel;
}

const savingsResources = {electricity: "Электричество", heat: "Тепло", water: "Вода", gas: "Газ"};

function savingsNumber(number) {
  return number === null || number === undefined
    ? "нет данных"
    : new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 6}).format(number);
}

function savingsPeriod(start, end) {
  return start && end ? displayCalendarDate(start) + " — " + displayCalendarDate(end) + " (конец не включён)" : "нет данных";
}

function renderSavingsResult(node, result) {
  const model = result.baseline;
  const synthetic = result.source === "synthetic";
  const rows = [
    ["Постпериод", savingsPeriod(result.start, result.end)],
    ["Период базовой линии", synthetic
      ? savingsPeriod(model.training.start, model.training.end)
      : savingsPeriod(model.start, model.end)],
    ["База / факт", savingsNumber(result.baseline_quantity) + " / " + savingsNumber(result.actual_quantity) + " " + result.unit],
    ["Изменение расхода относительно базы", savingsNumber(result.quantity_savings) + " " + result.unit + " (база − факт)"],
    ["Эффект объёма по тарифу постпериода", savingsNumber(result.variable_savings_rub) + " ₽"],
    ["Эффект изменения ставки", savingsNumber(result.tariff_effect_rub) + " ₽"],
    ["Изменение переменной части счёта", savingsNumber(result.bill_change_rub) + " ₽ (факт − база)"],
  ];
  if (synthetic) {
    rows.push(["История модели", model.model_version + " · " + model.training.count + " дней"]);
    rows.push(["Средняя ошибка на исторической проверке", savingsNumber(model.validation.mae) + " " + result.unit + "/сутки"]);
    rows.push(["Покрытие постпериода", result.coverage.paired_days + " из " + result.coverage.expected_days + " дней"]);
    rows.push(["Источник", result.source_detail.dataset_id]);
  } else {
    rows.push(["Описание сопоставимости", model.comparability_note]);
    rows.push(["Подтверждённая партия импорта", result.source_detail.import_token]);
    rows.push(["Расчёты учёта", model.calculation_id + " / " + result.actual_calculation_id]);
  }
  rows.push(["Дата вмешательства", result.intervention_date]);
  const status = result.status === "insufficient_data" ? "Недостаточно данных, оценка не сохранена."
    : synthetic ? "Демонстрация по синтетическим данным"
      : "Оценка по подтверждённому импорту показаний";
  const data = element("dl", "operations-history");
  for (const [key, value] of rows) data.append(element("dt", "", key), element("dd", "", value));
  node.replaceChildren(element("strong", "", status), data, element(
    "p", "operations-hint", "Оценка в рублях использует модельные переменные ставки. Сравнение не устанавливает причинность.",
  ));
}

function savingsField(tag, name, title, setup) {
  const label = element("label", "field", title);
  const input = element(tag);
  input.name = name;
  input.required = true;
  setup(input);
  label.append(input);
  return {label, input};
}

function savingsForm(work, history, container) {
  const form = element("form");
  const grid = element("div", "operations-form-grid");
  const source = savingsField("select", "source", "Источник", (input) => options(input, {
    approved_import: "Подтверждённый импорт показаний", synthetic: "Синтетический архив",
  }));
  const resource = savingsField("select", "resource", "Ресурс", (input) => options(input, savingsResources));
  const completion = history.filter((event) => event.status === "completed").at(-1);
  const intervention = savingsField("input", "intervention_date", "Дата вмешательства", (input) => {
    input.type = "date";
    if (completion) {
      const parts = new Intl.DateTimeFormat("sv-SE", {timeZone: zone, dateStyle: "short"});
      input.max = parts.format(new Date(completion.recorded_at));
      input.value = input.max;
    }
  });
  const importToken = savingsField("select", "import_token", "Партия импорта", (input) => options(input, {"": "Выберите партию"}));
  const context = savingsField("textarea", "comparability_note", "Погода, режим, посещаемость и другие изменения", (input) => {
    input.maxLength = 600;
    input.rows = 3;
  });
  const start = savingsField("input", "start", "Начало постпериода", (input) => {input.type = "date";});
  const end = savingsField("input", "end", "Конец постпериода без этого дня", (input) => {input.type = "date";});
  const submit = element("button", "button button-primary", "Рассчитать и сохранить");
  submit.type = "submit";
  const message = element("p", "operations-hint");
  message.setAttribute("aria-live", "polite");
  const evidence = element("div", "operations-history");
  const available = [];
  function updateFields() {
    const synthetic = source.input.value === "synthetic";
    for (const field of [importToken, context]) field.label.hidden = field.input.disabled = synthetic;
    for (const field of [start, end]) field.label.hidden = field.input.disabled = !synthetic;
    options(importToken.input, {
      "": "Выберите партию",
      ...Object.fromEntries(available.filter((item) => item.resource === resource.input.value)
        .map((item) => [item.token, localTime(item.saved_at, {date: true}) + " · " + item.token.slice(0, 8)])),
    });
    submit.textContent = synthetic ? "Рассчитать демонстрацию" : "Рассчитать и сохранить";
    message.textContent = synthetic
      ? "Суточная база обучается на истории до вмешательства с учётом режима и доступных погодных факторов."
      : "Выберите загруженную вручную или из файла партию с полным сравнением одного календарного месяца в обоих годах.";
  }
  source.input.addEventListener("change", updateFields);
  resource.input.addEventListener("change", updateFields);
  importToken.input.addEventListener("change", async () => {
    const token = importToken.input.value;
    if (!token) return;
    try {
      const {report} = await request("/api/imports/" + encodeURIComponent(token));
      if (importToken.input.value !== token || source.input.value === "synthetic") return;
      message.textContent = "База " + savingsPeriod(report.reference?.start, report.reference?.end_exclusive)
        + ". Постпериод " + savingsPeriod(report.current?.start, report.current?.end_exclusive) + ".";
    } catch (error) {
      message.textContent = error.message;
    }
  });
  request("/api/imports?office_id=" + encodeURIComponent(work.office_id)).then(({imports}) => {
    available.push(...imports.filter((item) => item.mode === "monthly" && item.source !== "archive" && item.applied > 0));
    updateFields();
  }).catch((error) => {
    message.textContent = error.message;
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const {savings} = await request("/api/operations/savings", {
        id: work.id, ...Object.fromEntries(new FormData(form)),
      });
      renderSavingsResult(evidence, savings);
      if (savings.status === "assessed") form.remove();
    } catch (error) {
      message.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  grid.append(...[source, resource, intervention, importToken, context, start, end].map((field) => field.label));
  form.append(grid, message, submit);
  container.append(form, evidence);
  updateFields();
}

function buildSavings(work) {
  const panel = element("details", "operations-transition");
  const content = element("div", "operations-history");
  let loaded = false;
  panel.append(element("summary", "", "Подтверждение экономии"), content);
  panel.addEventListener("toggle", async () => {
    if (!panel.open || loaded) return;
    loaded = true;
    content.textContent = "Загружаем оценку…";
    try {
      const {savings, history} = await request("/api/operations/" + encodeURIComponent(work.id));
      content.replaceChildren();
      if (savings) renderSavingsResult(content, savings);
      else if (window.peiCan("operations.verify")) savingsForm(work, history, content);
      else content.textContent = "Оценка пока не сохранена.";
    } catch (error) {
      content.textContent = error.message;
      loaded = false;
    }
  });
  return panel;
}

function renderWork(work) {
  const row = element("article", "operations-work");
  row.id = "work-" + work.id;
  row.tabIndex = -1;
  const content = element("div", "operations-work-content");
  const assignee = work.assignee ? " · " + work.assignee : "";
  const start = localTime(work.planned_at);
  const due = localTime(work.due_at, {date: true});
  content.append(element("h4", "operations-summary", work.title),
    element("p", "operations-hint", (types[work.work_type] || work.work_type)
      + (start ? " · " + start : "") + (due ? " · Срок: " + due : "") + assignee));
  if (work.description) content.append(element("p", "operations-work-description", work.description));
  const states = element("div", "operations-work-states");
  states.append(badge(statusNames[work.status] || work.status, work.status === "verified" ? "done" : ""));
  if (work.overdue) states.append(badge("Просрочено", "late"));
  else if (work.due_soon) states.append(badge("Срок в течение суток", "soon"));
  row.append(content, states);
  const transition = buildTransition(work);
  const lower = element("div", "operations-work-actions");
  const completion = buildCompletion(work);
  if (completion) lower.append(completion);
  if (transition) lower.append(transition);
  lower.append(buildHistory(work));
  if (work.status === "verified") lower.append(buildSavings(work));
  row.append(lower);
  return row;
}

function renderList(works, status) {
  const overdue = works.filter((work) => work.overdue).length;
  const soon = works.filter((work) => work.due_soon).length;
  const deadlines = $("work-deadlines");
  deadlines.replaceChildren();
  if (overdue) deadlines.append(badge("Просрочено: " + overdue, "late"));
  if (soon) deadlines.append(badge("Срок в течение суток: " + soon, "soon"));
  deadlines.hidden = !(overdue || soon);
  const displayed = (status === "overdue" || status === "due_soon") ? works.filter((work) => work[status]) : works;
  $("work-count").textContent = "Всего: " + displayed.length;
  $("work-empty").hidden = displayed.length > 0;
  $("work-empty").textContent = status ? "Нет работ, соответствующих фильтру." : "Нет запланированных работ за этот период.";
  const byDay = new Map();
  for (const work of displayed) {
    const day = work.planned_day || work.planned_at.slice(0, 10);
    if (!byDay.has(day)) byDay.set(day, []);
    byDay.get(day).push(work);
  }
  $("work-days").replaceChildren(...Array.from(byDay.entries()).map(([day, items]) => {
    const section = element("section", "operations-day");
    section.append(element("h3", "", dateHeading(day)), ...items.map(renderWork));
    return section;
  }));
}

function renderTemplates(templates) {
  $("templates-empty").textContent = "Нет шаблонов для этого отделения.";
  $("templates-empty").hidden = templates.length > 0;
  $("generate-works").disabled = !window.peiCan("operations.template") || !templates.some((template) => template.active !== false);
  $("templates-list").replaceChildren(...templates.map((template) => {
    const entry = element("li");
    entry.append(element("strong", "", template.title));
    const kind = types[template.work_type] || template.work_type;
    const spec = frequencies[template.frequency] || template.frequency;
    const time = template.time_of_day.slice(0, 5);
    entry.append(element("p", "operations-hint", [kind, spec, time, template.duration_minutes + " мин"].join(" · ")));
    return entry;
  }));
}

function renderNotifications(notifications) {
  $("work-inbox").hidden = false;
  $("work-inbox-message").textContent = notifications.length ? "" : "Нет непрочитанных уведомлений.";
  const key = JSON.stringify([officeSelect.value, notifications.map((notice) => notice.id)]);
  if (key === notificationKey) return;
  notificationKey = key;
  $("work-inbox-count").textContent = notifications.length === 50
    ? "Первые 50 непрочитанных"
    : (notifications.length ? "Непрочитанных: " + notifications.length : "");
  $("work-inbox-list").replaceChildren(...notifications.map((notice) => {
    const item = element("li");
    const overdue = notice.kind === "escalation";
    item.append(badge(overdue ? "Эскалация просрочки" : "Срок в течение суток", overdue ? "late" : "soon"));
    item.append(element("p", "", notice.title));
    item.append(element("p", "operations-hint", "Срок " + localTime(notice.due_at, {date: true})
      + " · " + (notice.assignee || "Исполнитель не назначен")));
    const actions = element("div", "operations-actions");
    const open = element("button", "button button-subtle", "К работе");
    open.type = "button";
    open.addEventListener("click", async () => {
      $("operations-start").value = notice.planned_day;
      $("operations-end").value = addDays(notice.planned_day, 1);
      $("operations-status").value = "";
      try {
        await refresh();
        $("work-" + notice.work_id)?.focus();
      } catch (error) {
        report(error.message, true);
      }
    });
    const read = element("button", "button button-subtle", "Отметить прочитанным");
    read.type = "button";
    read.addEventListener("click", async () => {
      const office = officeSelect.value;
      read.disabled = true;
      try {
        await request("/api/operations/notifications/read", {office_id: office, id: notice.id});
        if (office === officeSelect.value) await refreshNotifications();
      } catch (error) {
        if (office === officeSelect.value) $("work-inbox-message").textContent = error.message;
      } finally {
        read.disabled = false;
      }
    });
    actions.append(open, read);
    item.append(actions);
    return item;
  }));
}

async function refreshNotifications() {
  const office = selectedOffice();
  if (!office) return;
  const version = ++notificationRequest;
  try {
    const query = new URLSearchParams({office_id: office.id});
    const data = await request("/api/operations/notifications?" + query);
    if (version === notificationRequest && office.id === officeSelect.value) {
      renderNotifications(data.notifications);
    }
  } catch (error) {
    if (version === notificationRequest && office.id === officeSelect.value) {
      $("work-inbox").hidden = false;
      $("work-inbox-message").textContent = error.message;
    }
  }
}

async function refresh() {
  const range = selectedRange();
  if (!range) return;
  const version = ++nextRefresh;
  const status = $("operations-status").value;
  const query = new URLSearchParams(range);
  const templateQuery = new URLSearchParams({office_id: range.office_id});
  if (status in statusNames) query.set("status", status);
  $("work-days").setAttribute("aria-busy", "true");
  try {
    const [work, templates] = await Promise.all([
      request("/api/operations?" + query),
      request("/api/operations/templates?" + templateQuery),
    ]);
    if (version !== nextRefresh) return;
    zone = work.timezone || selectedOffice()?.timezone || zone;
    $("operations-zone").textContent = "Часовой пояс: " + zone + ".";
    renderList(work.works, status);
    renderTemplates(templates.templates);
    await refreshNotifications();
  } finally {
    if (version === nextRefresh) $("work-days").removeAttribute("aria-busy");
  }
}

async function mutate(button, url, payload, message, after) {
  const office = selectedOffice()?.id;
  button.disabled = true;
  try {
    const data = await request(url, payload);
    if (office !== selectedOffice()?.id) return;
    after?.();
    report(message(data));
    await refresh().catch(() => report("Изменение сохранено. Обновите календарь, чтобы увидеть результат.", true));
  } catch (error) {
    if (office === selectedOffice()?.id) {
      report(error.status === 409 ? "Данные изменились. Календарь обновлён." : error.message, true);
      if (error.status === 409) await refresh().catch((failure) => report(failure.message, true));
    }
  } finally {
    button.disabled = false;
  }
}

function openEditor(recommendation) {
  const start = $("operations-start").value;
  workForm.reset();
  workForm.elements.planned_at.value = start + "T09:00";
  workForm.elements.due_at.value = start + "T10:00";
  if (recommendation) {
    workForm.elements.work_type.value = "diagnosis";
    workForm.elements.title.value = "Проверить ночную нагрузку";
    workForm.elements.description.value = "Рекомендация: " + recommendation;
  }
  $("work-editor").hidden = false;
  $("editor-title").focus();
}

for (const form of [workForm, templateForm]) options(form.elements.work_type, types);

filters.addEventListener("submit", (event) => {
  event.preventDefault();
  report();
  refresh().catch((error) => report(error.message, true));
});

$("operations-status").addEventListener("change", () => {
  report();
  refresh().catch((error) => report(error.message, true));
});

officeSelect.addEventListener("change", () => {
  notificationRequest++;
  notificationKey = undefined;
  $("work-inbox").hidden = true;
  $("work-inbox-list").replaceChildren();
  $("work-inbox-count").textContent = "";
  $("work-editor").hidden = true;
  $("work-days").replaceChildren();
  $("work-count").textContent = "";
  $("work-deadlines").hidden = true;
  $("work-empty").hidden = false;
  $("work-empty").textContent = "Загружаем работы…";
  $("templates-list").replaceChildren();
  $("templates-empty").hidden = false;
  $("templates-empty").textContent = "Загружаем шаблоны…";
  $("generate-works").disabled = true;
  report();
  refresh().catch((error) => report(error.message, true));
});

for (const button of document.querySelectorAll("[data-period]")) {
  button.addEventListener("click", () => {
    periods(button.dataset.period);
    report();
    refresh().catch((error) => report(error.message, true));
  });
}

$("new-work").addEventListener("click", () => openEditor());
$("cancel-work").addEventListener("click", () => {
  $("work-editor").hidden = true;
  $("new-work").focus();
});

workForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const payload = { ...Object.fromEntries(new FormData(workForm)), office_id: officeSelect.value };
  mutate(event.submitter, "/api/operations/create", payload, () => "Работа создана.", () => {
    $("work-editor").hidden = true;
    $("new-work").focus();
  });
});

templateForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const payload = { ...Object.fromEntries(new FormData(templateForm)), office_id: officeSelect.value };
  payload.duration_minutes = Number(payload.duration_minutes);
  mutate(event.submitter, "/api/operations/template", payload, () => "Шаблон сохранён.", () => {
    templateForm.reset();
    templateForm.closest("details").open = false;
  });
});

$("generate-works").addEventListener("click", (event) => {
  const range = selectedRange();
  if (!range) return;
  mutate(event.currentTarget, "/api/operations/generate", range, (data) => {
    const count = data.count ?? data.created_count ?? data.created?.length ?? data.works?.length ?? 0;
    return count ? "Создано работ: " + count + "." : "Новых работ за выбранный период нет.";
  });
});

async function initialize() {
  const result = await request("/api/operations/offices");
  offices = result.offices;
  options(officeSelect, Object.fromEntries(offices.map((office) => [office.id, office.name || office.id])));
  if (!offices.length) {
    $("work-empty").textContent = "Добавьте отделение в реестр, чтобы планировать работы.";
    $("templates-empty").textContent = "Нет отделений.";
    return;
  }
  const selectedId = requested.get("office_id");
  if (offices.some((office) => office.id === selectedId)) officeSelect.value = selectedId;
  else if (offices.some((office) => office.id === "DEMO-OPS-0012")) officeSelect.value = "DEMO-OPS-0012";
  officeSelect.disabled = false;
  $("new-work").disabled = !window.peiCan("operations.create");
  $("work-create-permission").hidden = window.peiCan("operations.create");
  templateForm.closest("details").hidden = !window.peiCan("operations.template");
  periods("7");
  const workId = requested.get("work_id");
  const plannedDay = requested.get("planned_day");
  const linkedWork = selectedId === officeSelect.value && workId && /^\d{4}-\d{2}-\d{2}$/.test(plannedDay || "");
  if (linkedWork && Number.isFinite(new Date(plannedDay + "T12:00:00Z").getTime())) {
    $("operations-start").value = plannedDay;
    $("operations-end").value = addDays(plannedDay, 1);
  }
  templateForm.elements.starts_on.value = $("operations-start").value;
  await refresh();
  if (linkedWork) {
    const card = $("work-" + workId);
    if (card) {
      card.focus({preventScroll: true});
      card.scrollIntoView({block: "center"});
      const details = card.querySelector(".operations-completion") || card.querySelector("details");
      if (details) details.open = true;
    } else report("Работа отсутствует в календаре выбранного отделения.", true);
  }
  const recommendation = requested.get("recommendation");
  if (selectedId === officeSelect.value && recommendation && window.peiCan("operations.create")) openEditor(recommendation.slice(0, 350));
}

window.setInterval(() => {
  if (!document.hidden) refreshNotifications();
}, 30000);

window.peiSession.then(initialize).catch((error) => {
  $("work-empty").textContent = "Не удалось загрузить календарь.";
  $("templates-empty").textContent = "Шаблоны недоступны.";
  report(error.message, true);
});
