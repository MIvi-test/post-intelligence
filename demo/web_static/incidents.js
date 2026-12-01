"use strict";

const dispatchForm = document.querySelector("#dispatch");
const incidentList = document.querySelector("#incidents-list");
const statusLine = document.querySelector("#incidents-status");
const incidentTemplate = document.querySelector("#incident-template");
const focusedIncident = new URLSearchParams(location.search).get("id");
const focusedOffice = new URLSearchParams(location.search).get("office_id");
const selectedIncidents = new Set();
const workStates = {
  planned: "Запланирована", assigned: "Назначена", accepted: "Принята",
  in_progress: "В работе", completed: "Выполнена", verified: "Проверена",
  rejected: "Отклонена", cancelled: "Отменена",
};

async function incidentRequest(path, body) {
  const response = await fetch(path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : {});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Не удалось выполнить запрос.");
  return data;
}

function updateDispatch() {
  dispatchForm.querySelector("button").disabled = !selectedIncidents.size;
}

function localTimestamp(date, timezone) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(date);
  const fields = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return fields.year + "-" + fields.month + "-" + fields.day + "T" + fields.hour + ":" + fields.minute;
}

function renderIncident(incident, office) {
  const item = incidentTemplate.content.firstElementChild.cloneNode(true);
  item.id = "incident-" + incident.id;
  item.querySelector("h2").textContent = (office?.name || incident.office_id) + " · " + incident.title;
  item.querySelector(".incident-details").textContent = displayCalendarDate(incident.period_start) + " — " + displayCalendarDate(incident.period_end)
    + " (конец не включён) · " + (workStates[incident.work_status] || "Выезд ещё не создан");
  const list = document.createElement("ul");
  const evidence = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "Наблюдения и гипотезы (" + incident.observations.length + ")";
  evidence.append(summary, list);
  const format = value => new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 2}).format(Number(value));
  for (const {data} of incident.observations) {
    const row = document.createElement("li");
    const assessment = data.residual_cost_rub == null ? "" : " · " + format(data.residual_cost_rub) + " ₽ по тарифу";
    const detail = "Факт " + format(data.quantity) + ", база " + format(data.baseline)
      + ", отклонение " + format(data.excess) + " " + data.unit + assessment;
    row.textContent = displayCalendarDate(data.start) + " — " + displayCalendarDate(data.end) + " · " + detail + " · " + data.hypothesis
      + " · " + data.checks.join(". ") + " · " + (data.dataset || "источник не указан") + " · " + data.model;
    list.append(row);
  }
  item.querySelector(".incident-observations").append(evidence);
  if (incident.work_id) {
    const linked = item.querySelector(".incident-linked");
    linked.hidden = false;
    linked.firstElementChild.href = "/operations?" + new URLSearchParams({
      office_id: incident.office_id, work_id: incident.work_id, planned_day: incident.planned_day,
    });
  } else if (window.peiCan("operations.create") && office) {
    const form = item.querySelector(".incident-work");
    form.hidden = false;
    const now = Date.now();
    form.elements.planned_at.value = localTimestamp(new Date(now), office.timezone);
    form.elements.due_at.value = localTimestamp(new Date(now + 4 * 3600000), office.timezone);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const fields = form.elements;
      fields[fields.length - 1].disabled = true;
      try {
        const data = await incidentRequest("/api/incidents/work", {
          id: incident.id, planned_at: fields.planned_at.value, due_at: fields.due_at.value,
          repair_hours: fields.repair_hours.valueAsNumber, loss_per_hour: fields.loss_per_hour.valueAsNumber,
          safety_priority: fields.safety_priority.checked,
        });
        item.replaceWith(renderIncident(data.incident, office));
        statusLine.textContent = "Работа создана. Её можно включить в маршрут.";
      } catch (error) {
        statusLine.textContent = error.message;
      } finally {
        form.querySelector("button").disabled = false;
      }
    });
  }
  if (incident.dispatchable) {
    const option = item.querySelector(".incident-select");
    option.hidden = false;
    const input = option.firstElementChild;
    input.addEventListener("change", () => {
      if (input.checked && selectedIncidents.size >= 8) {
        input.checked = false;
        statusLine.textContent = "Выберите не более восьми выездов.";
        return;
      }
      if (input.checked) selectedIncidents.add(incident.id);
      else selectedIncidents.delete(incident.id);
      updateDispatch();
    });
  }
  return item;
}

dispatchForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const params = new URLSearchParams({ start_office_id: dispatchForm.elements.start_office_id.value });
  for (const id of selectedIncidents) params.append("incident_id", id);
  if (selectedIncidents.size) location.assign("/navigation?" + params);
});

window.peiSession.then(async () => {
  try {
    const scope = focusedOffice ? "?" + new URLSearchParams({ office_id: focusedOffice }) : "";
    const data = await incidentRequest("/api/incidents" + scope);
    const offices = new Map(data.offices.map(office => [office.id, office]));
    const start = dispatchForm.elements.start_office_id;
    for (const office of data.offices) start.add(new Option(office.name, office.id));
    if (focusedOffice) start.value = focusedOffice;
    incidentList.replaceChildren(...data.incidents.map(item => renderIncident(item, offices.get(item.office_id))));
    const focus = data.incidents.find(item => item.id === focusedIncident);
    if (focus) {
      start.value = focus.office_id;
      document.getElementById("incident-" + focusedIncident).scrollIntoView();
    }
    statusLine.textContent = data.incidents.length ? "" : "Зарегистрируйте сигнал в карточке ночной диагностики.";
  } catch (error) {
    statusLine.textContent = error.message;
  }
});
