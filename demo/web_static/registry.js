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
  floors: "Этажей", timezone: "Часовой пояс", schedule: "График работы",
  responsible_role: "Роль ответственного", heating_type: "Тип отопления",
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
  const value = field === "type" ? (office.type ?? office.kind) : office[field];
  if (value === undefined || value === "" || value === null) return "—";
  if (field === "region_id") return regions[value] || value;
  if (field === "type") return kinds[value] || value;
  if (field === "status") return statuses[value] || value;
  if (field === "heating_type") return heating[value] || value;
  if (field === "area_m2" || field === "heated_area_m2") return number.format(Number(value)) + " м²";
  return String(value);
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
  const filters = new FormData(el("registry-filters"));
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
  display("edit-office", Boolean(office) && window.peiCan("registry.update"));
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
  text("card-title", office.name);
  text("card-subtitle", office.code + " · версия " + office.version);
  const details = Object.entries(fieldLabels).filter(([key]) => !["name", "code"].includes(key)).map(([key, label]) => {
    const row = item("div", "", ["address_label", "schedule"].includes(key) ? "registry-span" : "");
    const value = key === "status" ? item("dd") : item("dd", valueFor(key, office));
    if (key === "status") value.append(badge(office.status));
    row.append(item("dt", label), value);
    return row;
  });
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
  const defaults = { region_id: "R01", timezone: "Europe/Moscow", status: "active", type: "urban_medium" };
  for (const key of Object.keys(fieldLabels)) {
    const value = office?.[key] ?? (key === "type" ? office?.kind : undefined) ?? (!office ? defaults[key] : "");
    form.elements.namedItem(key).value = value ?? "";
  }
  form.elements.code.disabled = Boolean(office);
  display("office-form", true);
  display("card-detail", false);
  display("edit-office", false);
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
for (const field of el("registry-filters").querySelectorAll("select")) {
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
  if (selected) setEditor(selected.office);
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
  const payload = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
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
for (const zone of ["Europe/Moscow", "Europe/Samara", "Asia/Yekaterinburg", "Asia/Novosibirsk"]) {
  el("known-timezones").append(Object.assign(item("option"), { value: zone }));
}
window.peiSession.then(() => {
  display("new-office", window.peiCan("registry.create"));
  loadList();
  if (initial) openOffice(initial, true);
});
