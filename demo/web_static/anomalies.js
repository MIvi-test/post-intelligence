"use strict";

const form = document.getElementById("diagnosis-form");
const fields = form.elements;
const status = document.getElementById("diagnosis-status");
const results = document.getElementById("diagnosis-results");
const submit = form.querySelector("button");
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 2, signDisplay: "exceptZero" });
const units = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
let diagnosisRequest = 0;
let hasOffices = false;

function node(tag, text, className = "") {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = className;
  return item;
}

async function request(path, body) {
  const response = await fetch(path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : {});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function render(card, selection) {
  const episode = card.status === "potential";
  const item = node("article", "", "card registry-card");
  item.append(node("h2", episode ? "Суточный расход выше базы" : "Нужны дополнительные данные"));
  item.append(node("p", card.action.summary));
  if (episode) {
    const reading = card.observation;
    const unit = units[card.unit] || card.unit;
    item.append(node("p", displayCalendarDate(card.period.start) + " — " + displayCalendarDate(card.period.end_exclusive) + " (конец не включается)"));
    item.append(node("p", "Расход " + number.format(reading.quantity) + " " + unit + " · база " +
      number.format(reading.baseline) + " " + unit + " · превышение " + number.format(reading.excess) + " " + unit));
    item.append(node("p", reading.residual_cost_rub == null ? "Стоимость отклонения неизвестна." :
      "Стоимость отклонения по переменной ставке " + number.format(reading.residual_cost_rub) + " ₽."));
    item.append(node("p", card.hypothesis));
  }
  const checks = node("ul", "");
  checks.append(...(card.action.checks || []).map((check) => node("li", check)));
  item.append(checks);
  if (episode && window.peiCan("operations.create")) {
    const register = node("button", "Зарегистрировать инцидент", "button button-subtle");
    register.type = "button";
    register.addEventListener("click", async () => {
      register.disabled = true;
      try {
        const data = await request("/api/incidents/register", {
          ...selection, source_mode: "daily", recommendation_id: card.id,
        });
        location.assign("/incidents?" + new URLSearchParams({ id: data.incident.id }));
      } catch (error) {
        if (register.isConnected) status.textContent = error.message;
        register.disabled = false;
      }
    });
    item.append(register);
  }
  return item;
}

function renderWarmDiagnostic(diagnostic) {
  const card = node("section", "", "card registry-card");
  card.append(
    node("h2", "Электричество в тёплые рабочие дни"),
    node("p", "Сопоставимых дней · " + diagnostic.count + ". Общий расход " + number.format(diagnostic.observed)
      + " кВт·ч, база " + number.format(diagnostic.expected) + " кВт·ч."
      + (diagnostic.relative_residual == null ? "" : " Отклонение " + percent.format(diagnostic.relative_residual) + ".")),
    node("p", "Это справочный показатель по общему вводу. Чтобы проверить работу кондиционера, нужны замеры на его линии и данные о режиме работы."),
  );
  return card;
}

form.addEventListener("input", () => {
  diagnosisRequest += 1;
  results.replaceChildren();
  status.textContent = "";
  submit.disabled = !hasOffices;
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const version = ++diagnosisRequest;
  submit.disabled = true;
  results.replaceChildren();
  status.textContent = "Ищем отклонения…";
  const selection = Object.fromEntries(new FormData(form));
  try {
    const data = await request("/api/demo/anomalies", selection);
    if (version !== diagnosisRequest) return;
    const analysis = data.analysis;
    status.textContent = {
      not_applicable: "В архиве для отделения нет этого ресурса.",
      unavailable: "Данных для сопоставления нет.",
      low_confidence: "Истории для надёжной оценки недостаточно.",
      available: analysis.episodes?.length ? "Обнаружено эпизодов " + analysis.episodes.length : "Эпизоды не обнаружены.",
    }[analysis.status];
    const cards = data.recommendations.map((card) => render(card, selection));
    if (analysis.warm_open_day_diagnostic?.count > 0)
      cards.unshift(renderWarmDiagnostic(analysis.warm_open_day_diagnostic));
    results.replaceChildren(...cards);
  } catch (error) {
    if (version === diagnosisRequest) status.textContent = error.message;
  } finally {
    if (version === diagnosisRequest) submit.disabled = false;
  }
});

submit.disabled = true;
window.peiSession.then(async () => {
  document.getElementById("automation-link").hidden = !window.peiCan("automation.manage");
  try {
    const data = await request("/api/demo/simulation/office/options");
    fields.office_id.replaceChildren(...data.offices.map((office) => new Option(office.name, office.id)));
    const last = new Date(data.date_max + "T00:00:00Z");
    const quarter = new Date(Date.UTC(last.getUTCFullYear(), Math.floor(last.getUTCMonth() / 3) * 3, 1));
    last.setUTCDate(last.getUTCDate() + 1);
    fields.start.value = quarter.toISOString().slice(0, 10);
    fields.end.value = last.toISOString().slice(0, 10);
    hasOffices = data.offices.length > 0;
    submit.disabled = !hasOffices;
    const params = new URLSearchParams(location.search);
    const office = params.get("office_id");
    const resource = params.get("resource");
    const dates = [params.get("start"), params.get("end")];
    if (data.offices.some((item) => item.id === office) &&
        [...fields.resource.options].some((option) => option.value === resource) &&
        dates.every((value) => /^\d{4}-\d{2}-\d{2}$/.test(value ?? ""))) {
      fields.office_id.value = office;
      fields.resource.value = resource;
      [fields.start.value, fields.end.value] = dates;
      form.requestSubmit();
    }
  } catch (error) {
    status.textContent = error.message;
  }
});
