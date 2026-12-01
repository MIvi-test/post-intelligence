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
  link.title = id;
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
  const link = historyLink(run.id, run.rerun_of === null ? "Открыть" : "Открыть повтор");
  link.setAttribute("aria-label", `${link.textContent} · ${run.office_id} · ${historyDate(run.created_at)}`);
  first.append(link);
  row.append(first);
  for (const value of [run.office_id, displayCalendarDate(run.as_of), run.forecast_only ? "Прогноз" : "Замена", historyDate(run.created_at)]) {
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
  historyMore.textContent = "Показать ещё";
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
  document.querySelector("#history-map").href = "/infrastructure-map?" + new URLSearchParams({ run_id: run.id });
  selectedRun = payload;
  document.querySelector("#history-meta").textContent = `Запуск ${run.id} · ОПС ${run.office_id} · Срез ${displayCalendarDate(run.as_of)} · ${run.forecast_only ? "Прогноз" : "Замена"} · Создан ${historyDate(run.created_at)}`;
  const versions = Object.entries(result.versions || {}).map(([name, value]) => `${name}: ${value}`).join(", ") || "н/д";
  document.querySelector("#history-versions").textContent = `Снимок ${result.snapshot_id ?? "н/д"} / ${result.snapshot_version ?? "н/д"} · Версии моделей: ${versions}`;
  const origin = document.querySelector("#history-origin");
  origin.replaceChildren();
  if (run.rerun_of != null) origin.append("Повтор запуска ", historyLink(run.rerun_of, String(run.rerun_of)));
  document.querySelector("#history-comparison").replaceChildren(...labComparisonRows([
    ["expected_failures", "Ожидаемые первые отказы"], ["capex", "Капитальные затраты, ₽"],
  ], result.comparison));
  const replacement = result.overrides.data?.replacements[0];
  const positions = document.querySelector("#history-replacement");
  positions.hidden = !replacement;
  if (replacement) positions.textContent = `Замена ${replacement.id} с ${displayCalendarDate(replacement.date)}.`;
  const before = new Map(result.baseline.analytical.risks.map((risk) => [risk.id, risk.probability]));
  const after = new Map(result.variant.analytical.risks.map((risk) => [risk.id, risk.probability]));
  document.querySelector("#history-assets").replaceChildren(...result.asset_catalog.map((asset) => labRow(asset.id, [
    labMetric(asset.age_years), labMetric(before.get(asset.id), "probability"),
    run.forecast_only ? "—" : labMetric(after.get(asset.id), "probability"),
  ])));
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

historyMore.addEventListener("click", () => loadHistory());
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
