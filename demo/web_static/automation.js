"use strict";

const el = (id) => document.getElementById(id);
const office = el("rule-office");
const choice = el("rule-choice");
const editor = el("rule-editor");
const preview = el("rule-preview");
const metrics = { relative_percent: "Превышение, %", excess: "Превышение в единицах", cost_rub: "Сумма, ₽", days: "Дней" };
const statuses = { draft: "Черновик", active: "Активно", disabled: "Отключено" };
const actions = { draft: "Сохранён черновик", active: "Активировано", disabled: "Отключено", executed: "Выполнен запуск" };
const outcomes = { applied: "Обработан", duplicate: "Уже учтён", cooldown: "Пропущен из-за паузы" };
const number = new Intl.NumberFormat("ru", { maximumFractionDigits: 4 });
let current = null;
let plan = null;
let busy = false;
let rulesLoaded = false;

function message(text) { el("rules-message").textContent = text; }

function list(id, rows) {
  el(id).replaceChildren(...rows.map((text) => {
    const node = document.createElement("li");
    node.textContent = text;
    return node;
  }));
}

async function request(url, body) {
  const response = await fetch(url, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : {});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Не удалось выполнить запрос.");
  return data;
}

function updateControls() {
  office.disabled = busy;
  choice.disabled = busy || !rulesLoaded;
  el("rule-fields").disabled = busy || !rulesLoaded || current?.status === "active";
  el("rule-reload").hidden = busy || rulesLoaded;
}

async function perform(callback) {
  if (busy) return;
  busy = true;
  updateControls();
  message("");
  try { await callback(); } catch (error) { message(error.message); }
  finally {
    busy = false;
    updateControls();
  }
}

function invalidate() {
  plan = null;
  el("rule-execute").hidden = true;
  el("rule-preview-status").textContent = "";
  list("rule-episodes", []);
  list("rule-outcomes", []);
}

function version() {
  return { id: current.id, expected_version: current.version, expected_status: current.status };
}

function fillSpec(spec) {
  editor.reset();
  for (const key of ["name", "resource", "logic", "cooldown_days"]) editor.elements[key].value = spec[key];
  for (const condition of spec.conditions) editor.elements[condition.metric].value = condition.minimum;
}

function render(record) {
  invalidate();
  current = record?.rule ?? null;
  editor.reset();
  if (current) fillSpec(current.spec);
  el("rule-info").textContent = current ?
    statuses[current.status] + " · версия " + current.version + " · владелец " + current.owner :
    rulesLoaded ? "Настройте условие и сохраните черновик." : "";
  el("rule-test").hidden = el("rule-history").hidden = !current;
  el("rule-activate").hidden = !current || current.status === "active" || !window.peiCan("operations.create");
  el("rule-disable").hidden = current?.status !== "active";
  list("rule-versions", (record?.revisions || []).map((item) => {
    const checks = item.spec.conditions.map((condition) => metrics[condition.metric] + " ≥ " + condition.minimum);
    return "Версия " + item.version + " · " + item.spec.name + " · " + item.spec.resource + " · " +
      checks.join(item.spec.logic === "all" ? " и " : " или ") + " · " + item.actor;
  }));
  (record?.revisions || []).forEach((item, index) => {
    if (current.status === "active" || item.version === current.version) return;
    const restore = document.createElement("button");
    restore.type = "button";
    restore.className = "button button-subtle";
    restore.textContent = "В редактор";
    restore.addEventListener("click", () => {
      fillSpec(item.spec);
      message("Версия " + item.version + " загружена в редактор. Сохраните её как новый черновик.");
      editor.elements.name.focus();
    });
    el("rule-versions").children[index].append(" ", restore);
  });
  list("rule-journal", (record?.journal || []).map((item) => {
    const result = (item.detail.outcomes || []).map((row) => outcomes[row.status]).join(", ");
    return new Date(item.recorded_at).toLocaleString("ru") + " · " + actions[item.event] + " · v" + item.version +
      " · " + item.actor + (result ? " · " + result : "");
  }));
}

async function loadRules(selected = "") {
  rulesLoaded = false;
  choice.replaceChildren();
  render(null);
  const query = new URLSearchParams({ office_id: office.value });
  const data = await request("/api/automation?" + query);
  const record = selected ? await request("/api/automation/" + encodeURIComponent(selected)) : null;
  choice.replaceChildren(new Option("Новое правило", ""), ...data.rules.map((rule) =>
    new Option(rule.spec.name + " · " + statuses[rule.status], rule.id)));
  choice.value = selected;
  rulesLoaded = true;
  render(record);
}

office.addEventListener("change", () => perform(() => loadRules()));
el("rule-reload").addEventListener("click", () => perform(() => loadRules()));
choice.addEventListener("change", () => perform(async () => {
  const selected = choice.value;
  render(null);
  if (selected) {
    try {
      render(await request("/api/automation/" + encodeURIComponent(selected)));
    } catch (error) {
      choice.value = "";
      throw error;
    }
  }
}));
editor.addEventListener("submit", (event) => {
  event.preventDefault();
  const fields = Object.fromEntries(new FormData(editor));
  perform(async () => {
    const conditions = Object.keys(metrics).filter((key) => fields[key].trim()).map((key) =>
      ({ metric: key, minimum: fields[key].trim() }));
    const record = await request("/api/automation/save", {
      ...(current ? version() : {}), office_id: office.value, name: fields.name, resource: fields.resource,
      logic: fields.logic, cooldown_days: Number(fields.cooldown_days), conditions,
    });
    await loadRules(record.rule.id);
    message("Черновик сохранён.");
  });
});

for (const [button, status] of [["rule-activate", "active"], ["rule-disable", "disabled"]]) {
  el(button).addEventListener("click", () => perform(async () => {
    const record = await request("/api/automation/status", { ...version(), status });
    await loadRules(record.rule.id);
    message(status === "active" ? "Правило активно." : "Правило отключено.");
  }));
}

preview.addEventListener("input", invalidate);
preview.addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    invalidate();
    message("Считаем суточные отклонения…");
    const selection = Object.fromEntries(new FormData(preview));
    const response = await request("/api/automation/preview", { ...version(), ...selection });
    if (preview.elements.start.value !== selection.start || preview.elements.end.value !== selection.end) {
      message("Период изменился. Повторите пробный запуск.");
      return;
    }
    plan = response;
    message("Пробный запуск завершён.");
    el("rule-preview-status").textContent = response.data_status === "available" ?
      "Совпало эпизодов " + response.match_count + ". Инциденты при проверке не создаются." :
      "Для расчёта недостаточно сопоставимых суточных данных или ресурс отсутствует.";
    list("rule-episodes", response.episodes.map((row) => displayCalendarDate(row.start) + " — " + displayCalendarDate(row.end_exclusive) + " · " +
      (row.matched ? "Подходит" : "Пропущен") + " · " + row.checks.map((check) =>
        metrics[check.metric] + " " + (check.value == null ? "нет данных" : number.format(check.value)) +
        " / порог " + check.minimum + (check.passed ? " ✓" : "")).join(", ")));
    const button = el("rule-execute");
    button.textContent = "Применить к эпизодам (" + response.match_count + ")";
    button.hidden = current.status !== "active" || !window.peiCan("operations.create") ||
      !response.match_count || response.match_count > 10;
  });
});
el("rule-execute").addEventListener("click", () => perform(async () => {
  if (!plan) return;
  message("Применяем правило…");
  const result = await request("/api/automation/execute", {
    ...version(), start: plan.start, end: plan.end, token: plan.token,
  });
  render(await request("/api/automation/" + encodeURIComponent(current.id)));
  const container = el("rule-outcomes");
  container.replaceChildren(...result.outcomes.map((row) => {
    const item = document.createElement("li");
    const link = document.createElement("a");
    link.textContent = outcomes[row.status] + " · инцидент";
    link.href = "/incidents?" + new URLSearchParams({ id: row.incident_id });
    item.append(link);
    return item;
  }));
  message("Правило выполнено. Итог записан в журнал.");
}));

window.peiSession.then(() => perform(async () => {
  if (!window.peiCan("automation.manage")) {
    message("У вашей роли нет доступа к конструктору правил.");
    return;
  }
  const data = await request("/api/demo/simulation/office/options");
  office.replaceChildren(...data.offices.map((row) => new Option(row.name, row.id)));
  if (!data.offices.length) { message("В вашей области нет доступных отделений."); return; }
  const end = new Date(data.date_max + "T00:00:00Z");
  const quarter = new Date(Date.UTC(end.getUTCFullYear(), Math.floor(end.getUTCMonth() / 3) * 3, 1));
  end.setUTCDate(end.getUTCDate() + 1);
  preview.elements.start.value = quarter.toISOString().slice(0, 10);
  preview.elements.end.value = end.toISOString().slice(0, 10);
  el("rules-workspace").hidden = false;
  await loadRules();
}));
