import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import * as echarts from "./charts";
import { AnalyticMap, MapLegend } from "./analytic-map";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "./style.css";

type Item = {
  id: string;
  name: string;
  region_id?: string;
  lat: number | null;
  lon: number | null;
  novelty_pct: number | null;
  max_asset_probability: number | null;
  coverage: number | null;
  critical_under_35: number;
  open_incidents: number;
  asset_count: number;
  modeled_count: number;
  expected_failures: number;
};
type Metric = {
  excess: string | number | null;
  episode_count: number;
  comparable_days: number;
  eligible_days: number;
  estimated_cost_rub: string | number | null;
  applicable: boolean;
  assessed_offices: number;
  applicable_offices: number;
};
type Overuse = {
  offices: Record<string, Metric>;
  regions: Record<string, Metric>;
  summary: Metric;
  unit: string;
  resource: string;
  start: string;
  end_exclusive: string;
};
type Scenario = {
  office_id: string;
  expected_failures: {
    baseline: { value: number };
    variant: { value: number };
    delta: number;
  };
};
type Overview = {
  regions: Item[];
  offices: Item[];
  summary: Item;
  as_of: string;
  date_min: string;
  date_max: string;
  dataset_id: string;
  horizon_days: number;
  scenario?: Scenario;
};
type Asset = {
  id: string;
  type: string;
  quantity: number;
  criticality: string;
  novelty_pct: number | null;
  failure_probability: number | null;
  installed_at: string | null;
  age_years: number | null;
  life_years: number | null;
};
type RoadOffice = {
  id: string;
  code: string;
  name: string;
  region_id: string;
  address_label: string;
  lat: number;
  lon: number;
  geography_source: { label: string; url: string; as_of: string } | null;
};
type Roads = {
  offices: RoadOffice[];
  routing_enabled: boolean;
  can_import: boolean;
  tile_url: string | null;
  dataset: string | null;
};
type Route = {
  office_ids: string[];
  minutes: number;
  distance_km: number;
  geometry: { type: "LineString"; coordinates: [number, number][] };
  source: { id: string; label: string };
};
const labels: Record<string, string> = {
  lighting: "Освещение",
  pc: "Компьютер",
  pos: "Касса",
  scanner: "Сканер",
  convector: "Конвектор",
  hvac: "Кондиционер",
  printer: "Принтер",
  scales: "Весы",
  network: "Сетевое оборудование",
  ups: "ИБП",
  security: "Охранное оборудование",
  kettle: "Чайник",
  gas_boiler: "Газовый котёл",
  heat_exchanger: "Теплообменник",
  fan: "Вентилятор",
  water_heater: "Водонагреватель",
  pump: "Насос",
};
const critical: Record<string, string> = {
  high: "Высокая",
  medium: "Средняя",
  low: "Низкая",
};
const markerLabels: Record<string, [string, string | null, string, string]> = {
  novelty: ["Новизна от 65", "От 35 до 65", "Ниже 35", "Нет оценки"],
  risk: ["Риск ниже 10%", "От 10% до 25%", "От 25%", "Нет оценки"],
  incidents: ["Нет инцидентов", "1–2", "3 или более", "Нет оценки"],
  scenario: ["Риск снизился", "Без изменения", "Риск вырос", "Вне сценария"],
  overuse: ["Эпизоды не обнаружены", null, "Есть эпизоды", "Нет оценки"],
};
const units: Record<string, string> = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
const n = (v: number | string | null | undefined, d = 1) =>
  v == null
    ? "Нет данных"
    : Number(v).toLocaleString("ru-RU", { maximumFractionDigits: d });
const pct = (v: number | null | undefined, scale = 1) =>
  v == null ? "Нет данных" : `${n(v * scale)}%`;
const summarize = (i: Item) =>
  `Позиций ${n(i.asset_count, 0)} · С оценкой ${n(i.modeled_count, 0)} · Покрытие веса ${pct(i.coverage, 100)} · Ожидаемые отказы ${n(i.expected_failures, 2)} · Критичных с новизной ниже 35 ${n(i.critical_under_35, 0)} · Открытых инцидентов ${n(i.open_incidents, 0)}`;
async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const body = await response.json();
  if (!response.ok)
    throw new Error(body.error || body.detail || `HTTP ${response.status}`);
  return body as T;
}
function Chart({
  items,
  layer,
  overuse,
  scenario,
  scenarioRegion,
  onChoose,
}: {
  items: Item[];
  layer: string;
  overuse: Overuse | null;
  scenario?: Scenario;
  scenarioRegion?: string;
  onChoose: (i: Item) => void;
}) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!el.current) return;
    const chart = echarts.init(el.current);
    const metric = (i: Item) =>
      overuse?.offices[i.id] ?? overuse?.regions[i.id];
    const value = (i: Item) =>
      layer === "overuse"
        ? metric(i)?.excess == null
          ? null
          : Number(metric(i)?.excess)
        : layer === "risk"
          ? i.max_asset_probability == null
            ? null
            : i.max_asset_probability * 100
          : layer === "incidents"
            ? i.open_incidents
            : layer === "scenario"
              ? i.id === scenario?.office_id || i.id === scenarioRegion
                ? scenario?.expected_failures?.delta
                : null
              : i.novelty_pct;
    const rows = items
      .map((i) => ({ name: i.name, value: value(i) ?? null, id: i.id }))
      .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity));
    chart.setOption({
      tooltip: { trigger: "axis", renderMode: "richText" },
      grid: { left: 160, right: 35, top: 20, bottom: 35, containLabel: false },
      xAxis: {
        type: "value",
        name:
          layer === "risk" || layer === "novelty"
            ? "%"
            : layer === "overuse"
              ? units[overuse?.unit || ""] || overuse?.unit || ""
              : "",
      },
      yAxis: {
        type: "category",
        inverse: true,
        data: rows.map((x) => x.name),
        axisLabel: { width: 145, overflow: "truncate" },
      },
      series: [
        {
          type: "bar",
          data: rows.map((x) => x.value),
          itemStyle: { color: "#8060bc" },
          label: { show: true, position: "right" },
          barMaxWidth: 24,
        },
      ],
    });
    chart.on("click", (p) => {
      const item = items.find((i) => i.id === rows[p.dataIndex]?.id);
      if (item) onChoose(item);
    });
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [items, layer, overuse, scenario, scenarioRegion, onChoose]);
  return (
    <div
      ref={el}
      role="img"
      aria-label="Сравнение показателя по объектам; те же значения доступны в таблице"
      style={{ height: Math.max(240, items.length * 35 + 55) }}
    />
  );
}
function RoadMap({ roads, route }: { roads: Roads; route: Route | null }) {
  const el = useRef<HTMLDivElement>(null);
  const [tileFailed, setTileFailed] = useState(false);
  useEffect(() => {
    if (!el.current || !roads.offices.length) return;
    setTileFailed(false);
    const map = L.map(el.current);
    if (roads.tile_url)
      L.tileLayer(roads.tile_url, {
        attribution:
          '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        maxZoom: 19,
      }).on("tileerror", () => setTileFailed(true)).addTo(map);
    else
      map.attributionControl.addAttribution(
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      );
    const bounds: L.LatLngExpression[] = [];
    roads.offices.forEach((o) => {
      const point: L.LatLngExpression = [o.lat, o.lon];
      bounds.push(point);
      const label = document.createElement("span");
      label.textContent = [o.name, o.address_label].filter(Boolean).join(" · ");
      L.circleMarker(point, { radius: 7, color: "#68429a" })
        .addTo(map)
        .bindTooltip(label);
    });
    if (route) {
      const points = route.geometry.coordinates.map(
        ([lon, lat]) => [lat, lon] as L.LatLngExpression,
      );
      L.polyline(points, { color: "#e6613b", weight: 5 }).addTo(map);
      bounds.push(...points);
    }
    map.fitBounds(L.latLngBounds(bounds), { padding: [25, 25], maxZoom: 13 });
    return () => {
      map.remove();
    };
  }, [roads, route]);
  return (
    <>
      <div ref={el} className="road-map" aria-label="Дорожная карта отделений" />
      {tileFailed && (
        <p className="map-note" role="status">Часть подложки недоступна. Точки ОПС и рассчитанная линия остаются на карте.</p>
      )}
    </>
  );
}
function App() {
  const [data, setData] = useState<Overview | null>(null),
    [date, setDate] = useState(
      () => new URLSearchParams(location.search).get("as_of") || "",
    ),
    [layer, setLayer] = useState("novelty"),
    [resource, setResource] = useState("electricity"),
    [region, setRegion] = useState<Item | null>(null),
    [office, setOffice] = useState<Item | null>(null),
    [assets, setAssets] = useState<Asset[]>([]),
    [asset, setAsset] = useState<Asset | null>(null),
    [overuse, setOveruse] = useState<Overuse | null>(null),
    [status, setStatus] = useState("Загрузка карты…"),
    [roads, setRoads] = useState<Roads | null>(null),
    [roadRegion, setRoadRegion] = useState(""),
    [roadStatus, setRoadStatus] = useState("Загрузка дорожных данных…"),
    [selected, setSelected] = useState<string[]>([]),
    [route, setRoute] = useState<Route | null>(null),
    [routing, setRouting] = useState(false);
  const officeRequest = useRef(0);
  const runId = new URLSearchParams(location.search).get("run_id");
  useEffect(() => {
    let active = true;
    officeRequest.current++;
    setStatus("Загрузка карты…");
    setData(null);
    setRegion(null);
    setOffice(null);
    const p = new URLSearchParams();
    if (date) p.set("as_of", date);
    if (runId) p.set("run_id", runId);
    json<Overview>(`/api/demo/infrastructure-map?${p}`)
      .then((d) => {
        if (!active) return;
        setData(d);
        if (d.scenario) setLayer("scenario");
        setStatus(
          d.regions.length ? "Выберите регион." : "Нет доступных регионов.",
        );
      })
      .catch((e) => active && setStatus(String(e.message)));
    return () => {
      active = false;
    };
  }, [date, runId]);
  useEffect(() => {
    if (!data || layer !== "overuse") {
      setOveruse(null);
      return;
    }
    let active = true;
    setOveruse(null);
    setStatus("Загрузка перерасхода…");
    const p = new URLSearchParams({ as_of: data.as_of, resource });
    json<Overuse>(`/api/demo/infrastructure-map/overuse?${p}`)
      .then((d) => {
        if (active) {
          setOveruse(d);
          setStatus(
            d.summary.assessed_offices
              ? "Выберите объект."
              : "На этот период сопоставимых данных нет.",
          );
        }
      })
      .catch((e) => active && setStatus(e.message));
    return () => {
      active = false;
    };
  }, [data, layer, resource]);
  useEffect(() => {
    let active = true;
    json<Roads>("/api/map/road-offices")
      .then((d) => {
        if (active) {
          setRoads(d);
          setRoadStatus(
            !d.offices.length
              ? "Реальные координаты отделений не загружены."
              : !d.routing_enabled
                ? "Сервис OSRM не настроен. Доступны точки и источники координат."
                : "Выберите от двух до восьми отделений по порядку. Первое и последнее останутся началом и концом маршрута.",
          );
        }
      })
      .catch(() => active && setRoadStatus("Дорожные данные недоступны."));
    return () => {
      active = false;
    };
  }, []);
  const choose = (i: Item) => {
    if (!region) {
      officeRequest.current++;
      setRegion(i);
      setOffice(null);
      setStatus("Выберите отделение.");
      return;
    }
    const request = ++officeRequest.current;
    setOffice(i);
    setAssets([]);
    setAsset(null);
    setStatus("Загрузка оборудования…");
    const p = new URLSearchParams({ office_id: i.id, as_of: data!.as_of });
    json<{ office: Item; assets: Asset[] }>(
      `/api/demo/infrastructure-map/office?${p}`,
    )
      .then((d) => {
        if (request !== officeRequest.current) return;
        setOffice({ ...d.office, open_incidents: i.open_incidents });
        setAssets(d.assets);
        setStatus("");
      })
      .catch((e) => {
        if (request === officeRequest.current) setStatus(e.message);
      });
  };
  const items = data
    ? region
      ? data.offices.filter((i) => i.region_id === region.id)
      : data.regions
    : [];
  const metric = (i: Item) => overuse?.offices[i.id] ?? overuse?.regions[i.id];
  const scenarioRegion = data?.offices.find(
    (office) => office.id === data.scenario?.office_id,
  )?.region_id;
  const marker = (item: Item) => {
    const label = (tone: number, value: string) => ({
      tone,
      label: `${item.name} · ${value}`,
    });
    if (layer === "overuse") {
      const excess = metric(item);
      return label(
        !excess?.comparable_days ? 3 : excess.episode_count ? 2 : 0,
        `перерасход ${n(excess?.excess, 2)}`,
      );
    }
    if (layer === "incidents") {
      return label(
        item.open_incidents === 0 ? 0 : item.open_incidents < 3 ? 1 : 2,
        `открытых инцидентов ${item.open_incidents}`,
      );
    }
    if (layer === "scenario") {
      const changed =
        item.id === data?.scenario?.office_id || item.id === scenarioRegion;
      const value = changed ? data?.scenario?.expected_failures?.delta : null;
      return label(
        value == null ? 3 : value < 0 ? 0 : value === 0 ? 1 : 2,
        `изменение ожидаемых отказов ${n(value, 3)}`,
      );
    }
    if (layer === "risk") {
      const value = item.max_asset_probability;
      return label(
        value == null ? 3 : value < 0.1 ? 0 : value < 0.25 ? 1 : 2,
        `максимальный риск ${pct(value, 100)}`,
      );
    }
    const value = item.novelty_pct;
    return label(
      value == null ? 3 : value >= 65 ? 0 : value >= 35 ? 1 : 2,
      `новизна ${pct(value)}`,
    );
  };
  const overValues = (m?: Metric) =>
    m
      ? [
          `${n(m.excess, 2)} ${units[overuse?.unit || ""] || overuse?.unit || ""}`,
          m.comparable_days ? n(m.episode_count, 0) : "—",
          m.eligible_days
            ? `${m.comparable_days} / ${m.eligible_days}`
            : "Ресурс неприменим",
          `${n(m.estimated_cost_rub, 2)} ₽`,
        ]
      : ["Нет данных", "Нет данных", "Нет данных", "Нет данных"];
  const roadRegions = Array.from(
    new Set(roads?.offices.map((office) => office.region_id)),
  ).sort();
  const localRoads = useMemo(
    () =>
      roads && roadRegion
        ? {
            ...roads,
            offices: roads.offices.filter(
              (office) => office.region_id === roadRegion,
            ),
          }
        : roads,
    [roads, roadRegion],
  );
  const routeRequest = async () => {
    setRouting(true);
    setRoadStatus("Построение маршрута…");
    try {
      const r = await json<Route>("/api/map/route", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ office_ids: selected }),
      });
      setRoute(r);
      setRoadStatus("Маршрут построен.");
    } catch (e) {
      setRoute(null);
      setRoadStatus(e instanceof Error ? e.message : "Ошибка маршрута");
    } finally {
      setRouting(false);
    }
  };
  return (
    <>
      <section className="page-header">
        <div>
          <h1>Карта инфраструктуры</h1>
          <p>Показатели по регионам, оборудование и дорожные маршруты.</p>
        </div>
        <span className="source-pill">Синтетические данные</span>
      </section>
      <section className="card map-controls" aria-label="Настройки карты">
        <label className="field">
          Дата снимка
          <input
            type="date"
            min={data?.date_min}
            max={data?.date_max}
            value={date || data?.as_of || ""}
            disabled={!!data?.scenario}
            onChange={(e) => setDate(e.target.value)}
          />
        </label>
        <label className="field">
          Слой
          <select value={layer} onChange={(e) => setLayer(e.target.value)}>
            <option value="novelty">Новизна</option>
            <option value="risk">Максимальный риск отказа</option>
            <option value="overuse">Перерасход</option>
            <option value="incidents">Открытые инциденты</option>
            {data?.scenario && (
              <option value="scenario">Сравнение сценария</option>
            )}
          </select>
        </label>
        {layer === "overuse" && (
          <label className="field">
            Ресурс
            <select
              value={resource}
              onChange={(e) => setResource(e.target.value)}
            >
              <option value="electricity">Электричество</option>
              <option value="heat">Тепло</option>
              <option value="water">Вода</option>
              <option value="gas">Газ</option>
            </select>
          </label>
        )}
        <p className="map-note">
          {data?.dataset_id}{" "}
          {data && `· горизонт риска ${data.horizon_days} дней`}
        </p>
        {data?.scenario && (
          <p className="map-note">
            {data.scenario.office_id} · ожидаемые первые отказы: база{" "}
            {n(data.scenario.expected_failures?.baseline?.value, 3)} · вариант{" "}
            {n(data.scenario.expected_failures?.variant?.value, 3)} · изменение{" "}
            {n(data.scenario.expected_failures?.delta, 3)} ·{" "}
            <a href="/infrastructure-map">К общей карте</a>
          </p>
        )}
      </section>
      <p role="status" className="map-status">
        {status}
      </p>
      {data && (
        <section className="card map-card">
          <div className="map-heading">
            <h2>{region?.name || "Регионы"}</h2>
            {region && (
              <button
                className="button button-subtle"
                onClick={() => {
                  officeRequest.current++;
                  setRegion(null);
                  setOffice(null);
                  setStatus("Выберите регион.");
                }}
              >
                ← Все регионы
              </button>
            )}
          </div>
          <p className="map-note">
            Аналитическое сравнение по демо-архиву. Выберите столбец или строку
            таблицы. Координаты архива условные и не используются для дорожной
            карты.
          </p>
          <AnalyticMap
            items={items}
            marker={marker}
            onChoose={choose}
            active={office?.id}
            showHeat={layer === "overuse"}
            heat={
              overuse && layer === "overuse"
                ? data.offices
                    .filter((point) => !region || point.region_id === region.id)
                    .map((point) => ({
                      ...point,
                      weight: Number(metric(point)?.excess ?? 0),
                    }))
                : []
            }
          />
          <MapLegend labels={markerLabels[layer]} />
          <Chart
            items={items}
            layer={layer}
            overuse={overuse}
            scenario={data.scenario}
            scenarioRegion={scenarioRegion}
            onChoose={choose}
          />
          {layer === "overuse" && (
            <p className="map-note">
              Яркость показывает плотность перерасхода. Максимум рассчитан
              отдельно для текущего вида. Столбцы показывают суммы по объектам.{" "}
              {overuse &&
                `${overuse.start} — ${overuse.end_exclusive} (конец не включается).`}
            </p>
          )}
          <p className="map-summary">
            {layer === "overuse"
              ? overuse
                ? `Оценено ОПС ${(region ? overuse.regions[region.id] : overuse.summary)?.assessed_offices ?? 0} · ${overValues(region ? overuse.regions[region.id] : overuse.summary).join(" · ")}`
                : "Данные о перерасходе ещё не загружены."
              : `ОПС ${region ? items.length : data.offices.length} · ${summarize(region || data.summary)}`}
          </p>
          <div className="table-wrap" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  {(layer === "overuse"
                    ? [
                        "Название",
                        "Перерасход",
                        "Эпизоды",
                        "Сопоставимые дни",
                        "Оценка стоимости",
                        "Переход",
                      ]
                    : [
                        "Название",
                        "Новизна",
                        "Макс. риск",
                        "Покрытие",
                        "Критичных с новизной <35",
                        "Инциденты",
                        "Переход",
                      ]
                  ).map((h) => (
                    <th key={h} scope="col">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {items.map((i) => (
                  <tr
                    key={i.id}
                    className={office?.id === i.id ? "is-selected" : ""}
                  >
                    <th scope="row">{i.name}</th>
                    {(layer === "overuse"
                      ? overValues(metric(i))
                      : [
                          pct(i.novelty_pct),
                          pct(i.max_asset_probability, 100),
                          pct(i.coverage, 100),
                          n(i.critical_under_35, 0),
                          n(i.open_incidents, 0),
                        ]
                    ).map((v, k) => (
                      <td key={k}>{v}</td>
                    ))}
                    <td>
                      <button
                        onClick={() => choose(i)}
                        aria-label={`Открыть: ${i.name}`}
                      >
                        Открыть
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {office && data && (
        <section className="card map-card">
          <div className="map-heading">
            <h2>{office.name}</h2>
            <div className="map-links">
              <a
                className="button button-subtle"
                href={`/registry?${new URLSearchParams({ id: office.id })}`}
              >
                Открыть в реестре
              </a>
              {layer === "overuse" && overuse && metric(office)?.applicable && (
                <a
                  className="button button-subtle"
                  href={`/anomalies?${new URLSearchParams({ office_id: office.id, resource: overuse.resource, start: overuse.start, end: overuse.end_exclusive })}`}
                >
                  Диагностика перерасхода
                </a>
              )}
              <a
                className="button button-subtle"
                href={`/incidents?${new URLSearchParams({ office_id: office.id })}`}
              >
                Инциденты ОПС
              </a>
              <a
                className="button button-primary"
                href={`/simulation/office?${new URLSearchParams({ office_id: office.id, as_of: data.as_of })}`}
              >
                Прогноз по ОПС
              </a>
            </div>
          </div>
          <p className="map-summary">{summarize(office)}</p>
          {layer === "overuse" && overuse && (
            <p className="map-note">
              {metric(office)?.applicable
                ? overValues(metric(office)).join(" · ")
                : "Для этого ОПС выбранный ресурс отсутствует в архиве."}
            </p>
          )}
          <p className="map-note">
            Выберите оборудование, чтобы увидеть параметры модели.
          </p>
          <div className="table-wrap" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  {[
                    "Оборудование",
                    "Количество",
                    "Критичность",
                    "Новизна",
                    "Риск отказа",
                    "Подробности",
                  ].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {assets.map((a) => (
                  <tr key={a.id}>
                    <th scope="row">{labels[a.type] || a.type}</th>
                    <td>{n(a.quantity, 0)}</td>
                    <td>{critical[a.criticality] || "Нет данных"}</td>
                    <td>{pct(a.novelty_pct)}</td>
                    <td>{pct(a.failure_probability, 100)}</td>
                    <td>
                      <button onClick={() => setAsset(a)}>Подробнее</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!assets.length && (
            <p className="map-note">
              На эту дату оборудование не загружено или отсутствует.
            </p>
          )}
          {asset && (
            <div className="asset-detail">
              <h3>
                {labels[asset.type] || asset.type} · {asset.id}
              </h3>
              <p>
                Ввод {asset.installed_at || "нет данных"} · Возраст{" "}
                {n(asset.age_years)} лет · Срок службы {n(asset.life_years)} лет
              </p>
              <p>
                Новизна {pct(asset.novelty_pct)} · Риск за {data.horizon_days}{" "}
                дней {pct(asset.failure_probability, 100)} · Критичность{" "}
                {critical[asset.criticality] || "Нет данных"}
              </p>
            </div>
          )}
        </section>
      )}
      <section className="card map-card">
        <div className="map-heading">
          <h2>Дорожная карта и маршрут</h2>
          {roads?.can_import && (
            <a className="button button-subtle" href="/geography/import">
              Импорт географии ОПС
            </a>
          )}
        </div>
        <p className="map-note">
          Реальные координаты и дорожный граф загружаются отдельно от
          синтетического архива. {roads?.dataset && `Набор: ${roads.dataset}.`}
        </p>
        <p role="status" className="map-note">
          {roadStatus}
        </p>
        {roads && roads.offices.length > 0 && (
          <>
            {roadRegions.length > 1 && (
              <label className="field">
                Регион дорожной карты
                <select
                  value={roadRegion}
                  disabled={routing}
                  onChange={(event) => {
                    setRoadRegion(event.target.value);
                    setSelected([]);
                    setRoute(null);
                  }}
                >
                  <option value="">Все доступные</option>
                  {roadRegions.map((region) => (
                    <option key={region}>{region}</option>
                  ))}
                </select>
              </label>
            )}
            {localRoads && <RoadMap roads={localRoads} route={route} />}
            {localRoads && (
              <details>
                <summary>
                  Координаты и источники ({localRoads.offices.length})
                </summary>
                <p className="map-note">
                  Источник координат указан для {localRoads.offices.filter((office) => office.geography_source).length} из {localRoads.offices.length} ОПС.
                </p>
                <div className="table-wrap" tabIndex={0}>
                  <table>
                    <thead>
                      <tr>
                        <th>Отделение</th>
                        <th>Регион</th>
                        <th>Широта и долгота</th>
                        <th>Источник</th>
                      </tr>
                    </thead>
                    <tbody>
                      {localRoads.offices.map((office) => (
                        <tr key={office.id}>
                          <th scope="row">
                            <a
                              href={`/registry?${new URLSearchParams({ id: office.id })}`}
                            >
                              {office.name} · {office.code}
                            </a>
                            <br />
                            <small>{office.address_label}</small>
                          </th>
                          <td>{office.region_id}</td>
                          <td>
                            {office.lat}, {office.lon}
                          </td>
                          <td>
                            {office.geography_source ? (
                              <>
                                <a
                                  href={office.geography_source.url}
                                  rel="noreferrer"
                                >
                                  {office.geography_source.label}
                                </a>{" "}
                                · {office.geography_source.as_of}
                              </>
                            ) : (
                              "Координаты из карточки"
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            )}
            {!roads.tile_url && (
              <p className="map-note">
                Подложка карты не настроена; показаны только координаты
                отделений и геометрия маршрута.
              </p>
            )}
            <div className="road-selection">
              <label className="field">
                Добавить отделение
                <select
                  value=""
                  disabled={routing}
                  onChange={(e) => {
                    if (e.target.value) {
                      setSelected([...selected, e.target.value]);
                      setRoute(null);
                    }
                  }}
                >
                  <option value="">Выберите отделение</option>
                  {localRoads?.offices
                    .filter((o) => !selected.includes(o.id))
                    .map((o) => (
                      <option
                        key={o.id}
                        value={o.id}
                        disabled={selected.length >= 8}
                      >
                        {o.name} · {o.code}
                      </option>
                    ))}
                </select>
              </label>
              <ol>
                {selected.map((id) => (
                  <li key={id}>
                    {roads.offices.find((o) => o.id === id)?.name || id}{" "}
                    <button
                      disabled={routing}
                      onClick={() => {
                        setSelected(selected.filter((x) => x !== id));
                        setRoute(null);
                      }}
                    >
                      Удалить
                    </button>
                  </li>
                ))}
              </ol>
              <button
                className="button button-primary"
                disabled={
                  !roads.routing_enabled || selected.length < 2 || routing
                }
                onClick={routeRequest}
              >
                Построить маршрут
              </button>
              {route && (
                <p>
                  {n(route.distance_km, 2)} км · {n(route.minutes, 1)} мин ·{" "}
                  {route.source.label}
                  <br />
                  Порядок:{" "}
                  {route.office_ids
                    .map(
                      (id) =>
                        roads.offices.find((o) => o.id === id)?.name || id,
                    )
                    .join(" → ")}
                </p>
              )}
            </div>
          </>
        )}
      </section>
      <section className="card map-card map-note">
        <h2>Как читать показатели</h2>
        <p>
          Новизна — возрастной индекс от 0 до 100. Веса позиций по критичности:
          3 для высокой, 2 для средней, 1 для остальных. Покрытие — доля веса с
          оценкой. Критичные позиции с новизной ниже 35 учитываются отдельно.
        </p>
        <p>
          Риск — максимальная вероятность первого отказа одной позиции; сумма
          вероятностей даёт ожидаемое число первых отказов. Модель Вейбулла
          использует β = 2 и срок службы из архива в качестве η. Пороги
          демонстрационные.
        </p>
      </section>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
