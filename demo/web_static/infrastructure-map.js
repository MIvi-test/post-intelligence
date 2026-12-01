"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const selectedRun = new URLSearchParams(location.search).get("run_id");
  const state = { data: null, region: null, office: null, layer: "novelty", overviewRequest: 0, officeRequest: 0 };
  const units = {kWh: "кВт·ч", Gcal: "Гкал", m3: "м³"};
  let overuseRequest = 0;
  const colors = ["var(--map-good)", "var(--map-warn)", "var(--map-bad)", "var(--map-empty)"];
  const symbols = ["●", "▲", "!", "?"];
  const assetTypes = {
    lighting: "Освещение", pc: "Компьютер", pos: "Касса", scanner: "Сканер",
    convector: "Конвектор", hvac: "Кондиционер", printer: "Принтер", scales: "Весы",
    network: "Сетевое оборудование", ups: "ИБП", security: "Охранное оборудование",
    kettle: "Чайник", gas_boiler: "Газовый котёл", heat_exchanger: "Теплообменник",
    fan: "Вентилятор", water_heater: "Водонагреватель", pump: "Насос",
  };
  const criticalityLabels = { high: "Высокая", medium: "Средняя", low: "Низкая" };

  function number(value, digits = 1) {
    return value == null ? "Нет данных" : value.toLocaleString("ru-RU", { maximumFractionDigits: digits });
  }

  function percentage(value, scale = 1) {
    return value == null ? "Нет данных" : `${number(value * scale)}%`;
  }

  function element(tag, value, className) {
    const node = document.createElement(tag);
    node.textContent = value;
    if (className) node.className = className;
    return node;
  }

  function summarize(item) {
    return [
      `Позиций ${number(item.asset_count, 0)}`,
      `С оценкой ${number(item.modeled_count, 0)}`,
      `Покрытие веса ${percentage(item.coverage, 100)}`,
      `Ожидаемые отказы ${number(item.expected_failures, 2)}`,
      `Средневзвешенный риск ${percentage(item.weighted_risk, 100)} · Максимум критичных ${percentage(item.critical_max_probability, 100)}`,
      `Критичных с новизной ниже 35 ${number(item.critical_under_35, 0)}`,
      `Открытых инцидентов ${number(item.open_incidents, 0)}`,
    ].join(" · ");
  }

  function scenarioMetric(item) {
    const scenario = state.data.scenario;
    if (!scenario) return null;
    const office = state.data.offices.find((entry) => entry.id === scenario.office_id);
    return item.id === office?.id || item.id === office?.region_id ? scenario.expected_failures : null;
  }

  function overuseMetric(item) {
    return state.overuse?.offices[item.id] ?? state.overuse?.regions[item.id];
  }

  function overuseNumber(value, unit) {
    return value == null ? "Нет данных" : `${number(Number(value), 2)} ${unit}`;
  }

  function overuseValues(metric) {
    const layer = state.overuse;
    if (!metric) return ["Нет данных", "Нет данных", "Нет данных", "Нет данных"];
    return [
      overuseNumber(metric.excess, units[layer.unit] ?? layer.unit),
      metric.comparable_days ? number(metric.episode_count, 0) : "—",
      metric.eligible_days ? `${metric.comparable_days} / ${metric.eligible_days}` : "Ресурс неприменим",
      overuseNumber(metric.estimated_cost_rub, "₽"),
    ];
  }

  function updateOfficeOveruse() {
    const link = byId("office-overuse");
    const summary = byId("office-overuse-summary");
    const metric = state.office && overuseMetric(state.office);
    const visible = state.layer === "overuse" && Boolean(state.overuse && metric);
    link.hidden = !visible || !metric.applicable;
    summary.hidden = !visible;
    if (!visible) return;
    if (metric.applicable) {
      const {resource, start, end_exclusive} = state.overuse;
      link.href = "/anomalies?" + new URLSearchParams({office_id: state.office.id, resource, start, end: end_exclusive});
    }
    summary.textContent = metric.applicable
      ? overuseValues(metric).join(" · ") + " · превышение, эпизоды, сопоставимые дни, оценка стоимости"
      : "Для этого ОПС выбранный ресурс отсутствует в архиве.";
  }

  function heatField(points, project) {
    const width = 144;
    const height = 88;
    const radius = 0.17;
    const field = new Float32Array(width * height);
    for (const point of points) {
      const weight = Number(overuseMetric(point)?.excess);
      if (!Number.isFinite(weight) || weight <= 0) continue;
      const [originX, originY] = project(point);
      const minX = Math.max(0, Math.floor((originX - radius) * width));
      const maxX = Math.min(width - 1, Math.ceil((originX + radius) * width));
      const minY = Math.max(0, Math.floor((originY - radius) * height));
      const maxY = Math.min(height - 1, Math.ceil((originY + radius) * height));
      for (let y = minY; y <= maxY; y++) {
        for (let x = minX; x <= maxX; x++) {
          const distance = ((x / width - originX) ** 2 + (y / height - originY) ** 2) / radius ** 2;
          if (distance < 1) field[y * width + x] += weight * (1 - distance) ** 2;
        }
      }
    }
    const peak = field.reduce((current, next) => Math.max(current, next), 0);
    if (!peak) return null;
    const raster = document.createElement("canvas");
    raster.className = "map-heat-field";
    raster.width = width;
    raster.height = height;
    raster.setAttribute("aria-hidden", "true");
    const context = raster.getContext("2d");
    if (!context) return null;
    const image = context.createImageData(width, height);
    field.forEach((value, index) => {
      const intensity = value / peak;
      const pixel = index * 4;
      image.data[pixel] = 245;
      image.data[pixel + 1] = 180 * (1 - intensity);
      image.data[pixel + 2] = 32;
      image.data[pixel + 3] = 190 * Math.sqrt(intensity);
    });
    context.putImageData(image, 0, 0);
    return raster;
  }

  function category(item) {
    if (state.layer === "overuse") {
      const metric = overuseMetric(item);
      return !metric?.comparable_days ? 3 : metric.episode_count ? 2 : 0;
    }
    if (state.layer === "incidents") return item.open_incidents === 0 ? 0 : item.open_incidents < 3 ? 1 : 2;
    if (state.layer === "scenario") {
      const delta = scenarioMetric(item)?.delta;
      return delta == null ? 3 : delta < 0 ? 0 : delta === 0 ? 1 : 2;
    }
    if (state.layer === "novelty") {
      const value = item.novelty_pct;
      return value == null ? 3 : value >= 65 ? 0 : value >= 35 ? 1 : 2;
    }
    const value = item.weighted_risk;
    return value == null ? 3 : value < 0.10 ? 0 : value < 0.25 ? 1 : 2;
  }

  function legend() {
    const labels = {
      overuse: ["Эпизоды не обнаружены", "", "Есть эпизоды", "Нет оценки"],
      novelty: ["65–100", "35–<65", "<35", "Нет данных"],
      risk: ["<10%", "10–<25%", "≥25%", "Нет данных"],
      incidents: ["Нет открытых", "1–2", "3 и более", "Нет данных"],
      scenario: ["Меньше ожидаемых отказов", "Без изменения", "Больше ожидаемых отказов", "Вне сценария"],
    }[state.layer];
    byId("map-legend").replaceChildren(...labels.flatMap((label, index) => {
      if (!label) return [];
      const key = element("span", label, "map-key");
      const symbol = element("span", symbols[index], "map-swatch");
      symbol.setAttribute("aria-hidden", "true");
      symbol.style.setProperty("--marker", colors[index]);
      key.prepend(symbol);
      return key;
    }));
  }

  function row(label, values, actionName, choose) {
    const tableRow = document.createElement("tr");
    const heading = element("th", label);
    heading.scope = "row";
    tableRow.append(heading, ...values.map((value) => element("td", value)));
    const action = document.createElement("td");
    const button = element("button", actionName);
    button.type = "button";
    button.setAttribute("aria-label", `${actionName}: ${label}`);
    button.addEventListener("click", choose);
    action.append(button);
    tableRow.append(action);
    return tableRow;
  }

  function render() {
    if (!state.data) return;
    const withinRegion = state.region !== null;
    const items = withinRegion
      ? state.data.offices.filter((item) => item.region_id === state.region.id)
      : state.data.regions;
    const choose = withinRegion ? selectOffice : selectRegion;
    const officeCount = withinRegion ? items.length : state.data.offices.length;
    byId("map-title").textContent = withinRegion ? state.region.name : "Регионы";
    byId("map-back").hidden = !withinRegion;
    const heat = state.layer === "overuse";
    const totals = withinRegion ? state.overuse?.regions[state.region.id] : state.overuse?.summary;
    byId("map-summary").textContent = heat
      ? state.overuse
        ? `${displayCalendarDate(state.overuse.start)} — ${displayCalendarDate(state.overuse.end_exclusive)} (конец не включается) · Оценено ОПС ${totals.assessed_offices} из ${totals.applicable_offices} · ${overuseValues(totals).join(" · ")}`
        : "Данные о перерасходе ещё не загружены."
      : `ОПС ${officeCount} · ${summarize(state.region ?? state.data.summary)}`;
    byId("map-heat-note").hidden = !heat;
    byId("map-resource-field").hidden = !heat;
    updateOfficeOveruse();
    const headings = heat
      ? ["Название", "Перерасход", "Эпизоды", "Сопоставимые дни", "Оценка стоимости", "Переход"]
      : ["Название", "Новизна", "Макс. риск", "Покрытие", "Критичных с новизной <35", "Инциденты", "Переход"];
    byId("map-columns").replaceChildren(...headings.map((title) => {
      const cell = element("th", title);
      cell.scope = "col";
      return cell;
    }));
    legend();
    byId("map-rows").replaceChildren(...items.map((item) => {
      const tableRow = row(item.name, heat ? overuseValues(overuseMetric(item)) : [
        percentage(item.novelty_pct), percentage(item.max_asset_probability, 100),
        percentage(item.coverage, 100), number(item.critical_under_35, 0), number(item.open_incidents, 0),
      ], "Открыть", () => choose(item));
      if (state.office?.id === item.id) tableRow.classList.add("is-selected");
      return tableRow;
    }));

    const canvas = byId("map-canvas");
    const valid = items.filter((item) => Number.isFinite(item.lat) && Number.isFinite(item.lon));
    if (!valid.length) {
      const message = items.length ? "Координаты отсутствуют. Объекты доступны в таблице." : "Нет доступных объектов.";
      canvas.replaceChildren(element("p", message, "map-note"));
      return;
    }
    const points = heat
      ? state.data.offices.filter((item) => (!withinRegion || item.region_id === state.region.id) &&
        Number.isFinite(item.lat) && Number.isFinite(item.lon))
      : [];
    const extent = [...valid, ...points];
    const lats = extent.map((item) => item.lat);
    const lons = extent.map((item) => item.lon);
    const minLat = Math.min(...lats);
    const maxLat = Math.max(...lats);
    const minLon = Math.min(...lons);
    const maxLon = Math.max(...lons);
    const project = (item) => [
      0.1 + (maxLon === minLon ? 0.5 : (item.lon - minLon) / (maxLon - minLon)) * 0.8,
      0.1 + (maxLat === minLat ? 0.5 : (maxLat - item.lat) / (maxLat - minLat)) * 0.8,
    ];
    const raster = heat && state.overuse ? heatField(points, project) : null;
    const markers = valid.map((item) => {
      const tone = category(item);
      const marker = document.createElement("button");
      marker.className = "map-marker";
      marker.type = "button";
      marker.style.setProperty("--marker", colors[tone]);
      const [x, y] = project(item);
      marker.style.left = `${100 * x}%`;
      marker.style.top = `${100 * y}%`;
      const symbolNode = element("span", symbols[tone]);
      symbolNode.setAttribute("aria-hidden", "true");
      marker.append(symbolNode);
      if (!withinRegion) {
        const shortTag = element("span", item.id || item.name, "map-marker-tag");
        marker.append(shortTag);
      } else if (valid.length <= 20) {
        const shortTag = element("span", String(item.id || "").split("-").at(-1) || item.name, "map-marker-tag");
        marker.append(shortTag);
      }
      const indicator = {
        overuse: `перерасход ${overuseValues(overuseMetric(item))[0]}`,
        novelty: `новизна ${percentage(item.novelty_pct)}`,
        risk: `средневзвешенный риск ${percentage(item.weighted_risk, 100)}`,
        incidents: `открытых инцидентов ${number(item.open_incidents, 0)}`,
        scenario: `изменение ожидаемых отказов ${number(scenarioMetric(item)?.delta, 3)}`,
      }[state.layer];
      marker.title = `${item.name} · ${indicator}`;
      marker.setAttribute("aria-label", marker.title);
      marker.classList.toggle("is-selected", state.office?.id === item.id);
      marker.addEventListener("click", () => choose(item));
      return marker;
    });
    canvas.replaceChildren(...(raster ? [raster] : []), ...markers);
  }

  function selectRegion(region) {
    state.region = region;
    state.office = null;
    state.officeRequest += 1;
    byId("office-panel").hidden = true;
    byId("map-status").textContent = region ? "Выберите отделение." : "Выберите регион.";
    render();
    byId("map-title").focus();
  }

  async function requestJson(url) {
    const response = await fetch(url);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  function showAsset(asset) {
    const detail = byId("asset-detail");
    const criticality = criticalityLabels[asset.criticality] ?? "Нет данных";
    detail.replaceChildren(
      element("h3", `${assetTypes[asset.type] ?? asset.type} · ${asset.id}`),
      element("p", `Ввод ${asset.installed_at ? displayCalendarDate(asset.installed_at) : "нет данных"} · Возраст ${number(asset.age_years)} лет · Срок службы ${number(asset.life_years)} лет`),
      element("p", `Новизна ${percentage(asset.novelty_pct)} · Риск за ${state.data.horizon_days} дней ${percentage(asset.failure_probability, 100)} · Критичность ${criticality.toLowerCase()}`),
    );
    detail.hidden = false;
    detail.focus();
  }

  async function selectOffice(item) {
    state.office = item;
    const request = ++state.officeRequest;
    byId("office-panel").hidden = true;
    render();
    byId("map-status").textContent = "Загрузка оборудования…";
    try {
      const params = new URLSearchParams({ office_id: item.id, as_of: state.data.as_of });
      const data = await requestJson(`/api/demo/infrastructure-map/office?${params}`);
      if (request !== state.officeRequest) return;
      byId("office-title").textContent = data.office.name;
      byId("office-summary").textContent = summarize({...data.office, open_incidents: item.open_incidents});
      byId("office-incidents").href = `/incidents?${new URLSearchParams({ office_id: data.office.id })}`;
      byId("office-registry").href = `/registry?${new URLSearchParams({ id: data.office.id })}`;
      byId("office-simulation").href = `/simulation/office?${params}`;
      byId("asset-detail").hidden = true;
      byId("asset-empty").hidden = data.assets.length > 0;
      byId("asset-rows").replaceChildren(...data.assets.map((asset) => row(
        assetTypes[asset.type] ?? asset.type, [
          number(asset.quantity, 0), criticalityLabels[asset.criticality] ?? "Нет данных",
          percentage(asset.novelty_pct), percentage(asset.failure_probability, 100),
        ], "Подробнее", () => showAsset(asset),
      )));
      byId("office-panel").hidden = false;
      byId("map-status").textContent = "";
      byId("office-title").focus();
    } catch (error) {
      if (request === state.officeRequest) byId("map-status").textContent = error.message;
    }
  }

  async function loadOveruse() {
    if (!state.data) return;
    const request = ++overuseRequest;
    const map = state.data;
    state.overuse = null;
    render();
    byId("map-heat-status").textContent = "Загрузка перерасхода…";
    const params = new URLSearchParams({as_of: map.as_of, resource: byId("map-resource").value});
    try {
      const data = await requestJson(`/api/demo/infrastructure-map/overuse?${params}`);
      if (request !== overuseRequest || state.data !== map || state.layer !== "overuse") return;
      state.overuse = data;
      byId("map-heat-status").textContent = data.summary.assessed_offices ? "" : "На этот период сопоставимых данных нет.";
      render();
    } catch (error) {
      if (request === overuseRequest && state.data === map && state.layer === "overuse") {
        byId("map-heat-status").textContent = error.message;
      }
    }
  }

  async function load() {
    const request = ++state.overviewRequest;
    state.officeRequest += 1;
    state.region = state.office = state.data = state.overuse = null;
    overuseRequest += 1;
    byId("map-heat-status").textContent = "";
    byId("office-panel").hidden = true;
    byId("map-card").hidden = true;
    byId("map-status").textContent = "Загрузка карты…";
    const date = byId("map-date");
    const params = new URLSearchParams();
    if (date.value) params.set("as_of", date.value);
    if (selectedRun) params.set("run_id", selectedRun);
    try {
      const data = await requestJson(`/api/demo/infrastructure-map?${params}`);
      if (request !== state.overviewRequest) return;
      state.data = data;
      date.min = data.date_min;
      date.max = data.date_max;
      date.value = data.as_of;
      byId("map-snapshot").textContent = `${data.dataset_id} · горизонт риска ${data.horizon_days} дней`;
      if (data.scenario) {
        date.disabled = true;
        byId("map-scenario-option").hidden = false;
        byId("map-layer").value = state.layer = "scenario";
        const metric = data.scenario.expected_failures;
        byId("map-scenario-summary").textContent = data.scenario.office_id + " · ожидаемые первые отказы: база " +
          number(metric?.baseline?.value, 3) + " · вариант " + number(metric?.variant?.value, 3) +
          " · изменение " + number(metric?.delta, 3);
        byId("map-scenario-back").hidden = false;
      }
      byId("map-status").textContent = data.regions.length ? "Выберите регион." : "Нет доступных регионов.";
      byId("map-card").hidden = false;
      if (state.layer === "overuse") loadOveruse();
      else render();
    } catch (error) {
      if (request === state.overviewRequest) byId("map-status").textContent = error.message;
    }
  }

  byId("map-date").addEventListener("change", load);
  byId("map-layer").addEventListener("change", (event) => {
    state.layer = event.target.value;
    if (state.layer === "overuse") {
      loadOveruse();
    } else {
      overuseRequest += 1;
      byId("map-heat-status").textContent = "";
      render();
    }
  });
  byId("map-resource").addEventListener("change", loadOveruse);
  byId("map-back").addEventListener("click", () => selectRegion(null));
  load();
})();
