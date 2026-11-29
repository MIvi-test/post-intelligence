"use strict";

const historyList = document.querySelector("#history-list");
const historyListStatus = document.querySelector("#history-list-status");
const historyStatus = document.querySelector("#history-status");
const historyDetail = document.querySelector("#history-detail");
const historyMore = document.querySelector("#history-more");
const historyRepeat = document.querySelector("#history-repeat");
let historyOffset = 0;
let historyRequest = 0;
let detailRequest = 0;
let selectedRun = null;

function historyMessage(message, error = false) {
  historyStatus.textContent = message;
  historyStatus.dataset.tone = error ? "error" : "";
}

async function historyFetch(url, options) {
  const response = await fetch(url, options);
  let payload;
  try { payload = await response.json(); } catch { throw new Error("Сервер вернул некорректный ответ."); }
  if (!response.ok) throw new Error(typeof payload.error === "string" ? payload.error : "Не удалось выполнить запрос.");
  return payload;
}

function historyDate(value) {
  if (!value) return "н/д";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("ru-RU");
}

function historyLink(id, label) {
  const link = document.createElement("a");
  link.href = `/simulation/history?id=${encodeURIComponent(id)}`;
  link.textContent = label;
  link.addEventListener("click", (event) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    openHistoryRun(id, true);
  });
  return link;
}

function appendHistoryRun(run) {
  const row = document.createElement("tr");
  const first = document.createElement("td");
  first.append(historyLink(run.id, String(run.id)));
  if (run.rerun_of != null) first.append(document.createTextNode(` (повтор ${run.rerun_of})`));
  row.append(first);
  for (const value of [run.office_id, run.as_of, run.forecast_only ? "Прогноз" : "Замена", historyDate(run.created_at)]) {
    const cell = document.createElement("td");
    cell.textContent = value == null ? "н/д" : String(value);
    row.append(cell);
  }
  historyList.append(row);
}

async function loadHistory(reset = false) {
  const request = ++historyRequest;
  if (reset) { historyOffset = 0; historyList.replaceChildren(); }
  historyMore.disabled = true;
  historyListStatus.textContent = "Загрузка истории…";
  try {
    const payload = await historyFetch(`/api/demo/simulation/history?offset=${encodeURIComponent(historyOffset)}`);
    if (request !== historyRequest) return;
    payload.runs.forEach(appendHistoryRun);
    historyOffset = payload.next_offset;
    historyMore.hidden = historyOffset == null;
    historyListStatus.textContent = historyList.children.length ? "Выберите запуск, чтобы открыть результат." : "Сохранённых запусков пока нет.";
  } catch (error) {
    if (request !== historyRequest) return;
    historyListStatus.textContent = `Не удалось загрузить историю: ${error.message}`;
    historyMore.hidden = false;
    historyMore.textContent = "Повторить загрузку";
  } finally {
    if (request === historyRequest) historyMore.disabled = false;
  }
}

function renderHistoryRun(payload) {
  const { run, result } = payload;
  selectedRun = payload;
  document.querySelector("#history-meta").textContent = `Запуск ${run.id} · ОПС ${run.office_id} · Срез ${run.as_of} · ${run.forecast_only ? "Прогноз" : "Замена"} · Создан ${historyDate(run.created_at)}`;
  const versions = Object.entries(result.versions || {}).map(([name, value]) => `${name}: ${value}`).join(", ") || "н/д";
  document.querySelector("#history-versions").textContent = `Снимок ${result.snapshot_id ?? "н/д"} / ${result.snapshot_version ?? "н/д"} · Версии моделей: ${versions}`;
  const origin = document.querySelector("#history-origin");
  origin.replaceChildren();
  if (run.rerun_of != null) origin.append("Повтор запуска ", historyLink(run.rerun_of, String(run.rerun_of)));
  const comparison = document.querySelector("#history-comparison");
  comparison.replaceChildren();
  for (const [key, label] of [["expected_failures", "Ожидаемые первые отказы"], ["capex", "Капитальные затраты, ₽"]]) {
    const metric = result.comparison?.[key];
    if (metric) comparison.append(labRow(label, [labMetric(metric.baseline?.value, metric.unit), labMetric(metric.variant?.value, metric.unit), labMetric(metric.delta, metric.unit, true)]));
  }
  if (!comparison.children.length) comparison.append(labRow("Показатели сравнения недоступны", ["н/д", "н/д", "н/д"]));
  historyDetail.hidden = false;
}

async function openHistoryRun(id, updateUrl = false) {
  const request = ++detailRequest;
  selectedRun = null;
  historyDetail.hidden = true;
  historyRepeat.disabled = false;
  historyMessage("Загрузка результата…");
  if (updateUrl) history.pushState(null, "", `/simulation/history?id=${encodeURIComponent(id)}`);
  try {
    const payload = await historyFetch(`/api/demo/simulation/history/${encodeURIComponent(id)}`);
    if (request !== detailRequest) return;
    renderHistoryRun(payload);
    historyMessage("Результат загружен.");
  } catch (error) {
    if (request === detailRequest) historyMessage(`Не удалось открыть запуск: ${error.message}`, true);
  }
}

historyMore.addEventListener("click", () => { historyMore.textContent = "Показать ещё"; loadHistory(); });
historyRepeat.addEventListener("click", async () => {
  if (!selectedRun || historyRepeat.disabled) return;
  const id = selectedRun.run.id;
  const request = ++detailRequest;
  historyRepeat.disabled = true;
  historyMessage("Повторный расчёт…");
  try {
    const payload = await historyFetch("/api/demo/simulation/history/repeat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }),
    });
    if (request !== detailRequest) return;
    renderHistoryRun(payload);
    history.replaceState(null, "", `/simulation/history?id=${encodeURIComponent(payload.run.id)}`);
    historyMessage(`Повтор создан: ${payload.run.id}.`);
    loadHistory(true);
  } catch (error) {
    if (request === detailRequest) historyMessage(`Не удалось повторить расчёт: ${error.message}`, true);
  } finally {
    if (request === detailRequest) historyRepeat.disabled = false;
  }
});
document.querySelector("#history-export").addEventListener("click", () => {
  if (!selectedRun) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(selectedRun, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `pei-simulation-${selectedRun.run.id}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
window.addEventListener("popstate", () => {
  const id = new URLSearchParams(location.search).get("id");
  if (id) openHistoryRun(id);
  else { ++detailRequest; selectedRun = null; historyDetail.hidden = true; historyMessage(""); }
});
loadHistory();
const initialHistoryId = new URLSearchParams(location.search).get("id");
if (initialHistoryId) openHistoryRun(initialHistoryId);
