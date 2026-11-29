"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const state = { data: null, region: null, office: null, layer: "novelty", request: 0, officeRequest: 0 };
  const colors = ["#25835a", "#bd7a0b", "#b43d48", "#85818b"];
  const fmt = (v, digits = 1) => v == null || !Number.isFinite(Number(v)) ? "Нет данных" : Number(v).toLocaleString("ru-RU", { maximumFractionDigits: digits });
  const pct = (v, scale = 1) => v == null ? "Нет данных" : `${fmt(v * scale)}%`;
  const text = (tag, value, cls) => { const el = document.createElement(tag); el.textContent = value; if (cls) el.className = cls; return el; };
  const metricText = (item) => `Оборудование: ${fmt(item.asset_count, 0)} · Модельных оценок: ${fmt(item.modeled_count, 0)} · Покрытие: ${pct(item.coverage, 100)} · Ожидаемые отказы: ${fmt(item.expected_failures, 2)} · Критичных с новизной ниже 35: ${fmt(item.critical_under_35, 0)}`;
  function category(item) {
    const value = state.layer === "novelty" ? item.novelty_pct : item.max_asset_probability;
    if (value == null || !Number.isFinite(Number(value))) return 3;
    return state.layer === "novelty" ? (value >= 65 ? 0 : value >= 35 ? 1 : 2) : (value < .10 ? 0 : value < .25 ? 1 : 2);
  }
  function legend() {
    const labels = state.layer === "novelty" ? ["65–100: благоприятно", "35–<65: внимание", "<35: критично", "Нет данных"] : ["<10%: ниже порога", "10–<25%: внимание", "≥25%: высокий риск", "Нет данных"];
    $("map-legend").replaceChildren(...labels.map((label, i) => { const span = text("span", label, "map-key"); const dot = document.createElement("span"); dot.className = "map-swatch"; dot.style.setProperty("--marker", colors[i]); span.prepend(dot); return span; }));
  }
  function render() {
    if (!state.data) return;
    const items = state.region ? state.data.offices.filter((o) => String(o.region_id) === String(state.region.id)) : state.data.regions;
    $("map-title").textContent = state.region ? `Отделения: ${state.region.name}` : "Регионы";
    $("map-back").hidden = !state.region;
    $("map-summary").textContent = metricText(state.region || state.data.summary || {});
    legend();
    const rows = $("map-rows"); rows.replaceChildren();
    const canvas = $("map-canvas"); canvas.replaceChildren();
    const valid = items.filter((item) => item.lat != null && item.lon != null && Number.isFinite(Number(item.lat)) && Number.isFinite(Number(item.lon)));
    const lats = valid.map((item) => Number(item.lat)), lons = valid.map((item) => Number(item.lon));
    const minLat = Math.min(...lats), maxLat = Math.max(...lats), minLon = Math.min(...lons), maxLon = Math.max(...lons);
    for (const item of items) {
      const choose = () => state.region ? selectOffice(item) : selectRegion(item);
      const tr = document.createElement("tr");
      [item.name, pct(item.novelty_pct), pct(item.max_asset_probability, 100), pct(item.coverage, 100), fmt(item.critical_under_35, 0)].forEach((v) => tr.append(text("td", v)));
      const action = document.createElement("td"), button = text("button", "Выбрать"); button.type = "button"; button.setAttribute("aria-label", `Выбрать: ${item.name}`); button.addEventListener("click", choose); action.append(button); tr.append(action); rows.append(tr);
      if (!valid.includes(item)) continue;
      const marker = text("button", ["●", "▲", "!", "?"][category(item)], "map-marker"); marker.type = "button"; marker.style.setProperty("--marker", colors[category(item)]);
      marker.style.left = `${10 + (maxLon === minLon ? .5 : (Number(item.lon) - minLon) / (maxLon - minLon)) * 80}%`;
      marker.style.top = `${10 + (maxLat === minLat ? .5 : (maxLat - Number(item.lat)) / (maxLat - minLat)) * 80}%`;
      marker.setAttribute("aria-label", `${item.name}: ${state.layer === "novelty" ? "новизна " + pct(item.novelty_pct) : "максимальный риск " + pct(item.max_asset_probability, 100)}`); marker.title = marker.getAttribute("aria-label");
      if (state.office && String(state.office.id) === String(item.id)) marker.classList.add("is-selected");
      marker.addEventListener("click", choose); canvas.append(marker);
    }
    if (!valid.length) canvas.append(text("p", "Нет объектов с координатами. Используйте таблицу ниже.", "map-note"));
  }
  function selectRegion(region) { state.region = region; state.office = null; state.officeRequest++; $("office-panel").hidden = true; render(); }
  async function selectOffice(item) {
    state.office = item; const request = ++state.officeRequest; $("office-panel").hidden = true; render(); $("map-status").textContent = "Загрузка оборудования…";
    try {
      const q = new URLSearchParams({ office_id: item.id, as_of: state.data.as_of });
      const response = await fetch(`/api/demo/infrastructure-map/office?${q}`); if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json(); if (request !== state.officeRequest) return;
      state.office = data.office; $("office-title").textContent = data.office.name; $("office-summary").textContent = metricText(data.office);
      $("office-registry").href = `/registry?${new URLSearchParams({ id: data.office.id })}`;
      $("office-simulation").href = `/simulation/office?${new URLSearchParams({ office_id: data.office.id, as_of: state.data.as_of })}`;
      $("asset-detail").hidden = true; const rows = $("asset-rows"); rows.replaceChildren();
      for (const asset of data.assets) {
        const tr = document.createElement("tr"); [asset.type || asset.id, fmt(asset.quantity, 0), asset.criticality ?? "Нет данных", pct(asset.novelty_pct), pct(asset.failure_probability, 100)].forEach((v) => tr.append(text("td", v)));
        const td = document.createElement("td"), button = text("button", "Подробнее"); button.type = "button"; button.setAttribute("aria-label", `Подробнее: ${asset.type || asset.id}, ${asset.id}`); button.addEventListener("click", () => {
          const detail = $("asset-detail"); detail.replaceChildren(text("h3", `${asset.type || "Оборудование"} · ${asset.id}`), text("p", `Дата ввода: ${asset.installed_at || "Нет данных"} · Возраст: ${fmt(asset.age_years)} лет · Срок службы: ${fmt(asset.life_years)} лет`), text("p", `Новизна: ${pct(asset.novelty_pct)} · Вероятность отказа за ${state.data.horizon_days} дней: ${pct(asset.failure_probability, 100)} · Критичность: ${asset.criticality ?? "Нет данных"}`)); detail.hidden = false;
        }); td.append(button); tr.append(td); rows.append(tr);
      }
      $("office-panel").hidden = false; $("map-status").textContent = `Выбрано отделение: ${data.office.name}`;
    } catch (error) { if (request === state.officeRequest) $("map-status").textContent = `Не удалось загрузить оборудование: ${error.message}`; }
  }
  async function load() {
    const request = ++state.request; state.officeRequest++; state.region = null; state.office = null; state.data = null; $("office-panel").hidden = true; $("map-status").textContent = "Загрузка карты…";
    try {
      const q = new URLSearchParams(); if ($("map-date").value) q.set("as_of", $("map-date").value);
      const response = await fetch(`/api/demo/infrastructure-map${q.size ? `?${q}` : ""}`); if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json(); if (request !== state.request) return;
      state.data = data; $("map-date").value = data.as_of; $("map-date").min = data.date_min; $("map-date").max = data.date_max;
      $("map-snapshot").textContent = `Набор: ${data.dataset_id} · снимок: ${data.as_of} · горизонт риска: ${data.horizon_days} дней`;
      $("map-status").textContent = "Выберите регион на схеме или в таблице."; render();
    } catch (error) { if (request === state.request) { $("map-status").textContent = `Не удалось загрузить карту: ${error.message}`; $("map-canvas").replaceChildren(); $("map-rows").replaceChildren(); } }
  }
  $("map-date").addEventListener("change", load); $("map-layer").addEventListener("change", (event) => { state.layer = event.target.value; render(); });
  $("map-back").addEventListener("click", () => { state.region = null; state.office = null; state.officeRequest++; $("office-panel").hidden = true; $("map-status").textContent = "Выберите регион на схеме или в таблице."; render(); });
  load();
})();
