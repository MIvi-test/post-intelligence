"use strict";

const regions = {
  R01: "Московская область", R02: "Ленинградская область", R03: "Ярославская область",
  R04: "Архангельская область", R05: "Свердловская область", R06: "Новосибирская область",
  R07: "Ростовская область", R08: "Республика Татарстан", R09: "Удмуртская Республика",
  R10: "Краснодарский край",
};
const kinds = {
  rural_small: "Малое сельское", settlement: "Поселковое",
  urban_medium: "Среднее городское", urban_large: "Крупное городское",
};
const statuses = { active: "Работает", temporarily_closed: "Временно закрыто", archived: "В архиве" };
const heating = { central: "Центральное", electric: "Электрическое", gas: "Газовое" };
const fieldLabels = {
  code: "Код ОПС", name: "Название", region_id: "Регион", group_id: "Группа", type: "Тип",
  status: "Статус", address_label: "Адрес", area_m2: "Общая площадь", heated_area_m2: "Отапливаемая площадь",
  lat: "Широта", lon: "Долгота", floors: "Этажей", timezone: "Часовой пояс", schedule: "График работы",
  responsible_name: "ФИО ответственного", responsible_role: "Роль ответственного",
  responsible_login: "Учётная запись ответственного", heating_type: "Тип отопления",
};
const pageSize = 20;
const initial = new URLSearchParams(window.location.search).get("id");
let selected;
let editing;
let latestRows = [];
let page = 0;
let total = 0;
let listRequest = 0;
let detailRequest = 0;
let configuration = {fields: [], dictionaries: []};

const el = (id) => document.getElementById(id);
const display = (id, visible) => { el(id).hidden = !visible; };
const text = (id, value) => { el(id).textContent = value; };
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 });
const stamp = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });

function item(tag, content = "", style = "") {
  const node = document.createElement(tag);
  node.textContent = content;
  if (style) node.className = style;
  return node;
}

function addOption(select, value, label = value) {
  select.add(new Option(label, value));
}

function message(id, content = "", tone = "") {
  text(id, content);
  el(id).dataset.tone = tone;
  display(id, Boolean(content));
}

async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || "Не удалось выполнить запрос.");
    error.status = response.status;
    throw error;
  }
  return data;
}

function badge(status) {
  const element = item("span", statuses[status] || status || "Неизвестно", "registry-badge");
  element.dataset.status = status;
  return element;
}

function valueFor(field, office) {
  if (field === "schedule" && office.weekly_schedule == null) return (office.schedule || "Не указан") + " · требует уточнения";
  if (field === "schedule") return office.weekly_schedule.map((day, i) => `${["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][i]}: ${day.length ? day.map((x) => `${x.start}–${x.end}${x.next_day ? " (+1 день)" : ""}`).join(", ") : "закрыто"}`).join("; ") + (office.schedule_exceptions?.length ? `; исключений: ${office.schedule_exceptions.length}` : "");
  if (field === "timezone" && office.timezone) {
    try { return new Intl.DateTimeFormat("ru-RU", {timeZone: office.timezone, timeZoneName: "longOffset"}).formatToParts(new Date()).find((p) => p.type === "timeZoneName").value.replace("GMT", "UTC") + " — " + (cities[office.timezone] || office.timezone) + " (" + office.timezone + ")"; } catch { return office.timezone; }
  }
  const value = field === "type" ? (office.type ?? office.kind) : office[field];
  if (value === undefined || value === "" || value === null) return "—";
  if (field === "region_id") return regions[value] || value;
  if (field === "type") return kinds[value] || value;
  if (field === "status") return statuses[value] || value;
  if (field === "heating_type") return heating[value] || value;
  if (field === "area_m2" || field === "heated_area_m2") return number.format(Number(value)) + " м²";
  return String(value);
}

const dayNames = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
let scheduleDays = [];
let scheduleExceptions = [];
let scheduleUnresolved = false;
function intervalDefault() { return {start: "09:00", end: "18:00", next_day: false}; }
function renderSchedule() {
  const makeDay = (title, intervals, remove) => {
    const box = item("div");
    box.append(item("strong", title));
    const closed = item("label", " Закрыто ");
    const toggle = item("input"); toggle.type = "checkbox"; toggle.checked = !intervals.length;
    toggle.addEventListener("change", () => { intervals.splice(0, intervals.length, ...(toggle.checked ? [] : [intervalDefault()])); scheduleUnresolved = false; renderSchedule(); });
    closed.prepend(toggle); box.append(closed);
    for (const interval of intervals) {
      const row = item("div");
      for (const key of ["start", "end"]) {
        const label = item("label", key === "start" ? "Открытие " : " Закрытие ");
        const input = item("input"); input.type = "time"; input.required = true; input.value = interval[key];
        input.addEventListener("change", () => { interval[key] = input.value; scheduleUnresolved = false; });
        label.append(input); row.append(label);
      }
      const next = item("label", " Следующий день "); const check = item("input"); check.type = "checkbox"; check.checked = interval.next_day;
      check.addEventListener("change", () => { interval.next_day = check.checked; scheduleUnresolved = false; }); next.prepend(check); row.append(next);
      const allDay = item("button", "24 часа"); allDay.type = "button";
      allDay.addEventListener("click", () => { interval.start = "00:00"; interval.end = "00:00"; interval.next_day = true; scheduleUnresolved = false; renderSchedule(); });
      const del = item("button", "Удалить интервал"); del.type = "button";
      del.addEventListener("click", () => { intervals.splice(intervals.indexOf(interval), 1); scheduleUnresolved = false; renderSchedule(); });
      row.append(allDay, del); box.append(row);
    }
    const add = item("button", "Добавить интервал / перерыв"); add.type = "button";
    add.addEventListener("click", () => { intervals.push(intervalDefault()); scheduleUnresolved = false; renderSchedule(); });
    box.append(add);
    if (remove) { const del = item("button", "Удалить исключение"); del.type = "button"; del.addEventListener("click", remove); box.append(del); }
    return box;
  };
  el("schedule-days").replaceChildren(...scheduleDays.map((intervals, i) => makeDay(dayNames[i], intervals)));
  el("schedule-exceptions").replaceChildren(...scheduleExceptions.map((exception, i) => {
    const box = makeDay("Исключение", exception.intervals, () => { scheduleExceptions.splice(i, 1); renderSchedule(); });
    const input = item("input"); input.type = "date"; input.required = true; input.value = exception.date;
    input.addEventListener("change", () => { exception.date = input.value; }); box.prepend(input); return box;
  }));
}
el("schedule-template").addEventListener("change", (event) => {
  if (event.target.value === "custom") return;
  scheduleDays = dayNames.map((_, i) => i < Number(event.target.value) ? [intervalDefault()] : []);
  scheduleUnresolved = false; renderSchedule();
});
for (const [id, count] of [["copy-weekdays", 5], ["copy-all", 7]]) el(id).addEventListener("click", () => {
  for (let i = 1; i < count; i++) scheduleDays[i] = structuredClone(scheduleDays[0]);
  scheduleUnresolved = false; renderSchedule();
});
el("add-exception").addEventListener("click", () => { scheduleExceptions.push({date: "", intervals: []}); renderSchedule(); });

function dictionaryOptions(key) {
  return configuration.dictionaries.find((dictionary) => dictionary.key === key)?.options ?? {};
}

function customValue(field, value) {
  if (value == null) return "—";
  if (field.type === "boolean") return value ? "Да" : "Нет";
  if (field.type === "dictionary") return Object.hasOwn(dictionaryOptions(field.dictionary), value)
    ? dictionaryOptions(field.dictionary)[value] : value;
  return String(value);
}

function fieldInput(field, value, name, required = false) {
  const label = item("label", field.label, "field");
  let input;
  if (field.type === "boolean" || field.type === "dictionary") {
    input = item("select");
    addOption(input, "", "—");
    const options = field.type === "boolean" ? {true: "Да", false: "Нет"} : dictionaryOptions(field.dictionary);
    for (const [key, text] of Object.entries(options)) addOption(input, key, text);
  } else {
    input = item("input");
    input.type = field.type;
    if (field.type === "number") input.step = "any";
    if (field.type === "text") input.maxLength = 500;
  }
  input.name = name;
  input.required = required;
  input.value = value ?? "";
  label.append(input);
  return label;
}

function readField(input, type) {
  if (!input || input.value === "") return null;
  return type === "boolean" ? input.value === "true" : input.value;
}

function renderCustomInputs(office) {
  const fields = configuration.fields.filter((field) => !field.archived);
  display("office-custom-fields", fields.length > 0);
  el("office-custom-inputs").replaceChildren(...fields.map((field) => fieldInput(
    field, office ? office.custom_fields?.[field.key] : field.default, "custom:" + field.key, field.required
  )));
}

function renderCustomFilter() {
  const select = el("custom-filter-key");
  const previous = select.value;
  const value = el("custom-filter-value").querySelector("input, select")?.value;
  const fields = configuration.fields.filter((field) => !field.archived);
  select.replaceChildren(new Option("Все значения", ""));
  for (const field of fields) addOption(select, field.key, field.label);
  select.value = fields.some((field) => field.key === previous) ? previous : "";
  display("filter-custom-field", fields.length > 0);
  setCustomFilterValue(select.value === previous ? value : null);
}

function setCustomFilterValue(value = null) {
  const field = configuration.fields.find((definition) => definition.key === el("custom-filter-key").value);
  const container = el("custom-filter-value");
  container.replaceChildren();
  display("custom-filter-value", Boolean(field));
  if (field) container.append(fieldInput({...field, label: "Точное значение"}, value, "value", true));
}

el("custom-filter-key").addEventListener("change", (event) => {
  setCustomFilterValue();
  if (!event.target.value) {
    page = 0;
    loadList();
  }
});

const dictionaryForm = el("dictionary-form");
const fieldForm = el("field-form");

function resetConfigurationForm(form, definitions, key = "") {
  form.reset();
  const select = form.elements.existing;
  select.replaceChildren(new Option(form === fieldForm ? "Новое поле" : "Новый справочник", ""));
  for (const row of definitions) addOption(select, row.key, row.label + " · " + row.key);
  select.value = key;
  const row = definitions.find((definition) => definition.key === key);
  form.elements.key.value = row?.key ?? "";
  form.elements.key.readOnly = Boolean(row);
  form.elements.label.value = row?.label ?? "";
  form.dataset.version = row?.version ?? 0;
  if (form === dictionaryForm) {
    form.elements.options.value = Object.entries(row?.options ?? {}).map(([key, label]) => key + " = " + label).join("\n");
    return;
  }
  form.elements.type.value = row?.type ?? "text";
  form.elements.type.disabled = Boolean(row);
  const dictionary = form.elements.dictionary;
  dictionary.replaceChildren(new Option("Выберите справочник", ""));
  for (const source of configuration.dictionaries) addOption(dictionary, source.key, source.label);
  dictionary.value = row?.dictionary ?? "";
  dictionary.disabled = Boolean(row);
  form.elements.required.checked = Boolean(row?.required);
  form.elements.archived.checked = Boolean(row?.archived);
  renderFieldDefault(row?.default);
}

function renderFieldDefault(value = null) {
  const type = fieldForm.elements.type.value;
  const dictionary = fieldForm.elements.dictionary;
  display("field-dictionary", type === "dictionary");
  dictionary.required = type === "dictionary";
  el("field-default").replaceChildren(fieldInput({label: "По умолчанию", type, dictionary: dictionary.value},
    value, "default"));
}

dictionaryForm.elements.existing.addEventListener("change", (event) => {
  resetConfigurationForm(dictionaryForm, configuration.dictionaries, event.target.value);
});
fieldForm.elements.existing.addEventListener("change", (event) => {
  resetConfigurationForm(fieldForm, configuration.fields, event.target.value);
});
fieldForm.elements.type.addEventListener("change", () => renderFieldDefault());
fieldForm.elements.dictionary.addEventListener("change", () => renderFieldDefault());

for (const [form, path] of [[fieldForm, "field"], [dictionaryForm, "dictionary"]]) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const fields = form.elements;
    const payload = {key: fields.key.value, label: fields.label.value, expected_version: Number(form.dataset.version)};
    const submit = event.submitter;
    submit.disabled = true;
    message("configuration-message");
    try {
      if (form === fieldForm) {
        payload.type = fields.type.value;
        payload.dictionary = fields.dictionary.value;
        payload.required = fields.required.checked;
        payload.archived = fields.archived.checked;
        payload.default = readField(fields.default, payload.type);
      } else {
        const pairs = fields.options.value.split("\n").filter((line) => line.trim()).map((line) => {
          const separator = line.indexOf("=");
          if (separator < 1) throw new Error("Укажите каждое значение в формате ключ = название.");
          return [line.slice(0, separator).trim(), line.slice(separator + 1).trim()];
        });
        if (new Set(pairs.map(([key]) => key)).size !== pairs.length) throw new Error("Ключи значений должны быть уникальны.");
        payload.options = Object.fromEntries(pairs);
      }
      configuration = await request("/api/registry-configuration/" + path, payload);
      renderCustomFilter();
      page = 0;
      loadList();
      resetConfigurationForm(dictionaryForm, configuration.dictionaries, path === "dictionary" ? payload.key : "");
      resetConfigurationForm(fieldForm, configuration.fields, path === "field" ? payload.key : "");
      if (!editing) renderDetail();
      message("configuration-message", "Настройка сохранена.", "success");
    } catch (error) {
      message("configuration-message", error.message, "error");
    } finally {
      submit.disabled = false;
    }
  });
}

function renderList() {
  for (const office of latestRows) {
    const type = office.type ?? office.kind;
    const select = el("kind-filter");
    if (type && !Array.from(select.options).some((option) => option.value === type)) {
      addOption(select, type, kinds[type] || type);
    }
  }
  const rows = latestRows.map((office) => {
    const row = item("tr");
    row.dataset.active = String(selected?.office?.id === office.id);
    const nameCell = item("td");
    const choose = item("button", office.name, "registry-office-link");
    choose.type = "button";
    choose.setAttribute("aria-controls", "office-card");
    choose.setAttribute("aria-pressed", row.dataset.active);
    choose.addEventListener("click", () => openOffice(office.id, true));
    nameCell.append(choose, item("div", office.code, "registry-office-code"), item("small", office.address_label, "registry-office-address"));
    const statusCell = item("td");
    statusCell.append(badge(office.status));
    row.append(nameCell, item("td", office.region_id), statusCell);
    return row;
  });
  el("office-list").replaceChildren(...rows);
  display("office-empty", latestRows.length === 0);
  text("office-empty", "Подходящих отделений нет.");
  text("office-count", total ? number.format(total) : "");
  display("registry-pagination", total > pageSize);
  text("current-page", number.format(page + 1) + " из " + number.format(Math.max(1, Math.ceil(total / pageSize))));
  el("previous-page").disabled = page === 0;
  el("next-page").disabled = (page + 1) * pageSize >= total;
}

async function loadList() {
  const version = ++listRequest;
  display("registry-export", false);
  const form = el("registry-filters");
  if (!form.checkValidity()) return;
  const filters = new FormData(form);
  const params = new URLSearchParams({ offset: String(page * pageSize), limit: String(pageSize) });
  for (const [key, value] of filters.entries()) {
    if (value.trim()) params.set(key, value.trim());
  }
  if (!filters.get("status") || filters.get("status") === "archived") params.set("include_archived", "1");
  message("registry-message");
  try {
    const data = await request("/api/registry?" + params.toString());
    if (version !== listRequest) return;
    latestRows = data.offices;
    total = data.total;
    if (page > 0 && page * pageSize >= total) {
      page = Math.max(0, Math.ceil(total / pageSize) - 1);
      await loadList();
      return;
    }
    renderList();
    params.delete("limit");
    params.delete("offset");
    el("registry-export").href = "/api/registry-export?" + params.toString();
    display("registry-export", true);
  } catch (error) {
    if (version === listRequest) message("registry-message", error.message, "error");
  }
}

function showHistory(entries) {
  const revisions = [...entries].sort((left, right) => right.version - left.version);
  const rows = revisions.map((revision, index) => {
    const row = item("li");
    const when = revision.valid_from || revision.created_at || revision.updated_at;
    const time = when ? item("time", stamp.format(new Date(when))) : null;
    if (time) time.dateTime = when;
    row.append(item("strong", "Версия " + revision.version));
    if (time) row.append(time);
    const older = revisions[index + 1];
    if (older) {
      const changed = Object.entries(fieldLabels).filter(([key]) => valueFor(key, revision) !== valueFor(key, older));
      for (const field of configuration.fields) {
        const earlier = customValue(field, older.custom_fields?.[field.key]);
        const later = customValue(field, revision.custom_fields?.[field.key]);
        if (earlier !== later) row.append(item("p", field.label + " · " + earlier + " → " + later));
      }
      if (changed.length) {
        const changes = changed.map(([key, label]) => label + " · " + valueFor(key, older) + " → " + valueFor(key, revision));
        for (const line of changes) row.append(item("p", line));
      }
    } else {
      row.append(item("p", revision.dataset_id ? "Исходная карточка из демо-архива." : "Создана карточка."));
    }
    return row;
  });
  el("office-history").replaceChildren(...(rows.length ? rows : [item("li", "Истории пока нет.")]));
}

function renderDetail(focus = false) {
  const office = selected?.office;
  editing = undefined;
  display("office-form", false);
  display("card-detail", Boolean(office));
  display("edit-office", Boolean(office) && office.status !== "archived" && window.peiCan("registry.update"));
  display("restore-office", Boolean(office) && office.status === "archived" && window.peiCan("registry.update") && window.peiCan("registry.archive"));
  display("card-placeholder", !office);
  if (!office) {
    text("card-title", "Карточка отделения");
    text("card-subtitle", "");
    text("card-placeholder", "Выберите отделение из списка.");
    return;
  }
  const ledger = !office.dataset_id && office.status !== "archived";
  display("office-energy-link", ledger);
  if (ledger) el("office-energy-link").href = "/office-energy?" + new URLSearchParams({ office_id: office.id });
  el("office-passport-link").href = "/passport?" + new URLSearchParams({ office_id: office.id });
  display("office-passport-link", true);
  text("card-title", office.name);
  text("card-subtitle", office.code + " · версия " + office.version);
  const details = Object.entries(fieldLabels).filter(([key]) => !["name", "code"].includes(key)).map(([key, label]) => {
    const row = item("div", "", ["address_label", "schedule"].includes(key) ? "registry-span" : "");
    const value = key === "status" ? item("dd") : item("dd", valueFor(key, office));
    if (key === "status") value.append(badge(office.status));
    row.append(item("dt", label), value);
    return row;
  });
  for (const field of configuration.fields) {
    const value = office.custom_fields?.[field.key];
    if (value == null && field.archived) continue;
    const row = item("div");
    row.append(item("dt", field.label + (field.archived ? " (в архиве)" : "")),
      item("dd", customValue(field, value)));
    details.push(row);
  }
  el("office-fields").replaceChildren(...details);
  showHistory(selected.history);
  if (focus) el("card-title").focus();
}

async function openOffice(id, focus = false) {
  const version = ++detailRequest;
  message("card-message");
  try {
    const data = await request("/api/registry/" + encodeURIComponent(id));
    if (version !== detailRequest) return;
    selected = data;
    renderDetail(focus);
    renderList();
  } catch (error) {
    if (version === detailRequest) message("card-message", error.message, "error");
  }
}

function setEditor(office) {
  ++detailRequest;
  editing = office ? "update" : "create";
  const form = el("office-form");
  form.reset();
  const responsible = form.elements.namedItem("responsible_login");
  responsible.disabled = !office;
  responsible.replaceChildren(new Option("Без учётной записи", ""));
  if (office) {
    const candidates = new Set(selected?.responsible_candidates ?? []);
    if (office.responsible_login) candidates.add(office.responsible_login);
    for (const login of candidates) addOption(responsible, login, login);
  }
  const defaults = { region_id: "R01", timezone: "Europe/Moscow", status: "active", type: "urban_medium" };
  for (const key of Object.keys(fieldLabels)) {
    const value = office?.[key] ?? (key === "type" ? office?.kind : undefined) ?? (!office ? defaults[key] : "");
    form.elements.namedItem(key).value = value ?? "";
  }
  form.elements.code.disabled = Boolean(office);
  scheduleUnresolved = Boolean(office && office.weekly_schedule == null);
  scheduleDays = structuredClone(office?.weekly_schedule ?? dayNames.map(() => []));
  scheduleExceptions = structuredClone(office?.schedule_exceptions ?? []);
  el("schedule-template").value = "custom";
  text("schedule-legacy", scheduleUnresolved ? "Исходный график: «" + (office.schedule || "не указан") + "». Требует уточнения; задайте дни и интервалы." : "Перерыв задаётся раздельными интервалами. Для ночной смены отметьте следующий день.");
  renderSchedule();
  renderCustomInputs(office);
  display("office-form", true);
  display("card-detail", false);
  display("edit-office", false);
  display("restore-office", false);
  display("card-placeholder", false);
  message("card-message");
  text("card-title", office ? "Редактирование карточки" : "Новое отделение");
  text("card-subtitle", office ? office.code + " · версия " + office.version : "");
  (office ? form.elements.name : form.elements.code).focus();
}

el("registry-filters").addEventListener("submit", (event) => {
  event.preventDefault();
  page = 0;
  loadList();
});
for (const field of el("registry-filters").querySelectorAll("select[name=region_id], select[name=kind], select[name=status]")) {
  field.addEventListener("change", () => {
    page = 0;
    loadList();
  });
}
el("previous-page").addEventListener("click", () => {
  if (page > 0) {
    page--;
    loadList();
  }
});
el("next-page").addEventListener("click", () => {
  if ((page + 1) * pageSize < total) {
    page++;
    loadList();
  }
});
el("new-office").addEventListener("click", () => setEditor());
el("edit-office").addEventListener("click", () => {
  if (selected && selected.office.status !== "archived") setEditor(selected.office);
});
el("restore-office").addEventListener("click", async () => {
  if (!selected || selected.office.status !== "archived" || !window.confirm("Восстановить отделение со статусом «Работает»?")) return;
  const version = ++detailRequest;
  const button = el("restore-office");
  button.disabled = true;
  try {
    const data = await request("/api/registry/update", {id: selected.office.id, expected_version: selected.office.version, changes: {status: "active"}});
    if (version !== detailRequest) return;
    selected = data;
    renderDetail(true);
    await loadList();
    message("card-message", "Отделение восстановлено. История сохранена.", "success");
  } catch (error) {
    if (version === detailRequest) message("card-message", error.message + " Обновите карточку и повторите действие.", "error");
  } finally { button.disabled = false; }
});
el("cancel-edit").addEventListener("click", () => {
  message("card-message");
  renderDetail(true);
});
el("office-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!editing) return;
  const form = event.currentTarget;
  const action = editing;
  const version = ++detailRequest;
  const submit = el("save-office");
  const payload = Object.fromEntries([...new FormData(form)].filter(([key]) => !key.startsWith("custom:"))
    .map(([key, value]) => [key, value.trim()]));
  payload.weekly_schedule = scheduleUnresolved ? null : scheduleDays;
  payload.schedule_exceptions = scheduleExceptions;
  const activeFields = configuration.fields.filter((field) => form.elements.namedItem("custom:" + field.key));
  if (activeFields.length) payload.custom_fields = Object.fromEntries(activeFields.map((field) => [
    field.key, readField(form.elements.namedItem("custom:" + field.key), field.type),
  ]));
  for (const field of ["area_m2", "heated_area_m2", "floors"]) if (payload[field] === "") payload[field] = null;
  const params = action === "create" ? payload : {
    id: selected.office.id, expected_version: selected.office.version, changes: payload,
  };
  submit.disabled = true;
  message("card-message");
  try {
    const data = await request("/api/registry/" + action, params);
    if (version !== detailRequest) return;
    selected = data;
    renderDetail(true);
    const archived = data.office.status === "archived";
    const currentFilter = el("registry-filters").elements.status;
    if (archived && currentFilter.value !== "archived") currentFilter.value = "archived";
    if (!archived && currentFilter.value === "archived") currentFilter.value = data.office.status;
    page = 0;
    await loadList();
    message("card-message", "Карточка сохранена.", "success");
  } catch (error) {
    if (version !== detailRequest) return;
    message("card-message", error.status === 409
      ? error.message + " Заново выберите ОПС в реестре перед редактированием."
      : error.message, "error");
  } finally {
    submit.disabled = false;
  }
});

for (const [id, name] of Object.entries(regions)) {
  addOption(el("region-filter"), id, name);
  addOption(el("region-editor"), id, name);
}
for (const [id, label] of Object.entries(kinds)) {
  addOption(el("kind-filter"), id, label);
  el("known-kinds").append(Object.assign(item("option"), { value: id, label }));
}
for (const [id, label] of Object.entries(heating)) {
  el("known-heating").append(Object.assign(item("option"), { value: id, label }));
}
const cities = {"Europe/Moscow": "Москва", "Europe/Samara": "Самара", "Asia/Yekaterinburg": "Екатеринбург", "Asia/Novosibirsk": "Новосибирск", "Asia/Krasnoyarsk": "Красноярск"};
for (const zone of (Intl.supportedValuesOf?.("timeZone") ?? Object.keys(cities))) {
  const offset = new Intl.DateTimeFormat("ru-RU", {timeZone: zone, timeZoneName: "longOffset"}).formatToParts(new Date()).find((p) => p.type === "timeZoneName")?.value.replace("GMT", "UTC");
  el("known-timezones").append(Object.assign(item("option"), { value: zone, label: `${offset} — ${cities[zone] || zone}` }));
}
el("region-editor").addEventListener("change", (event) => {
  if (editing === "create") el("office-form").elements.timezone.value = ({R05: "Asia/Yekaterinburg", R06: "Asia/Novosibirsk", R09: "Europe/Samara"})[event.target.value] || "Europe/Moscow";
});
window.peiSession.then(async () => {
  try {
    configuration = await request("/api/registry-configuration");
    renderCustomFilter();
    if (window.peiCan("registry.configure")) {
      resetConfigurationForm(dictionaryForm, configuration.dictionaries);
      resetConfigurationForm(fieldForm, configuration.fields);
      display("registry-configuration", true);
    }
  } catch (error) {
    message("registry-message", error.message, "error");
  }
  display("new-office", window.peiCan("registry.create"));
  loadList();
  if (initial) openOffice(initial, true);
});
