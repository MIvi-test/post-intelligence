import { assetNames as labels } from "./asset-names";
import { displayCalendarDate } from "./resource-periods";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import * as echarts from "./charts";
import { AnalyticMap, AnalyticViewport, MapLegend, mapColorTokens, useAnalyticViewport, type MapMarker } from "./analytic-map";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "./style.css";
import { SearchableSelect } from "./entity-search";
import { InfrastructureGeography, type MapScope } from "./infrastructure-geography";
import { LoadableGeographicMap } from "./map-preview";

type Item = {
  id: string;
  name: string;
  region_id?: string;
  lat: number | null;
  lon: number | null;
  novelty_pct: number | null;
  max_asset_probability: number | null;
  weighted_risk: number | null;
  critical_max_probability: number | null;
  incomplete_count: number;
  coverage: number | null;
  critical_under_35: number;
  open_incidents: number;
  office_count?: number;
  asset_count: number;
  modeled_count: number;
  expected_failures: number | null;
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
type RegistryOffice = Pick<
  RoadOffice,
  "id" | "code" | "name" | "region_id" | "address_label"
> & {
  group_id?: string;
  status: string;
  dataset_id: string | null;
};
type Roads = {
  offices: RoadOffice[];
  routing_enabled: boolean;
  can_import: boolean;
  tile_url: string | null;
  tile_error?: string | null;
  dataset: string | null;
};
const emptyRoadPoints: RoadOffice[] = [];
const roadPageSize = 50;
type Route = {
  office_ids: string[];
  minutes: number;
  distance_km: number;
  geometry: { type: "LineString"; coordinates: [number, number][] };
  source: { id: string; label: string };
};
const critical: Record<string, string> = {
  high: "Высокая",
  medium: "Средняя",
  low: "Низкая",
};
const markerLabels: Record<string, [string, string | null, string, string]> = {
  novelty: ["65% и выше", "От 35% до 65%", "Ниже 35% или критичный актив ниже 35%", "Нет данных"],
  risk: ["Ниже 10%", "От 10% до 25%", "25% и выше", "Нет данных"],
  incidents: ["0", "1–2", "3 и более", "Нет данных"],
  scenario: ["Риск снизился", "Без изменения", "Риск вырос", "Вне сценария"],
  overuse: ["0 эпизодов", null, "1 эпизод или больше", "Нет данных"],
};
const units: Record<string, string> = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
const n = (v: number | string | null | undefined, d = 1) =>
  v == null || v === "" || !Number.isFinite(Number(v))
    ? "Нет данных"
    : Number(v).toLocaleString("ru-RU", { maximumFractionDigits: d });
const pct = (v: number | null | undefined, scale = 1) =>
  v == null ? "Нет данных" : `${n(v * scale)}%`;
const summarize = (i: Item) =>
  `Позиций ${n(i.asset_count, 0)} · С оценкой ${n(i.modeled_count, 0)} · Покрытие веса ${pct(i.coverage, 100)} · Средний риск ${pct(i.weighted_risk, 100)} · Макс. риск критичных ${pct(i.critical_max_probability, 100)} · Ожидаемые отказы ${n(i.expected_failures, 2)} · Критичных с новизной ниже 35 ${n(i.critical_under_35, 0)} · Открытых инцидентов ${n(i.open_incidents, 0)}`;
async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const body = await response.json().catch(() => null);
  if (!response.ok || body == null)
    throw new Error(body?.error || "Сервис карты не вернул данные. Попробуйте ещё раз.");
  return body as T;
}
async function registryOffices(signal: AbortSignal) {
  const offices: RegistryOffice[] = [];
  let total: number;
  do {
    const page = await json<{ offices: RegistryOffice[]; total: number }>(
      `/api/registry?limit=500&offset=${offices.length}`,
      { signal },
    );
    offices.push(...page.offices);
    total = page.total;
    if (!page.offices.length) break;
  } while (offices.length < total);
  return offices;
}
const params = new URLSearchParams(location.search);
const officeId = params.get("office_id") || params.get("id");
const runId = params.get("run_id");
const requestedRoadRegion = params.get("region") || params.get("region_id");
const defaultMapMode = !params.has("mode") && !requestedRoadRegion && !runId && !params.has("as_of");
const regionName = (id: string, regions?: Item[]) =>
  regions?.find((region) => region.id === id)?.name ??
  (id === "RU-NGR" ? "Новгородская область" : id);
const layerTitles: Record<string, string> = {
  novelty: "Остаток ресурса по возрасту, %",
  risk: "Максимальная вероятность отказа, %",
  overuse: "Эпизоды перерасхода",
  incidents: "Открытые инциденты",
  scenario: "Изменение ожидаемых первых отказов",
};
function Chart({
  items,
  layer,
  overuse,
  scenario,
  scenarioRegion,
  marker,
  onChoose,
}: {
  items: Item[];
  layer: string;
  overuse: Overuse | null;
  scenario?: Scenario;
  scenarioRegion?: string;
  marker: (item: Item) => MapMarker;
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
      .map((i) => ({ name: i.name, value: value(i) ?? null, id: i.id, tone: marker(i).tone }))
      .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity));
    const unwatchTheme = echarts.watchChartPalette((theme) => {
      const palette = getComputedStyle(document.documentElement);
      chart.setOption({
        tooltip: {
          backgroundColor: theme.surface,
          borderColor: theme.line,
          textStyle: { color: theme.ink },
          trigger: "axis",
          renderMode: "richText",
          valueFormatter: (value: unknown) =>
            value == null ? "Нет данных" : n(Number(value), 3),
        },
        grid: { left: 160, right: 35, top: 20, bottom: 35, containLabel: false },
        xAxis: {
          type: "value",
          axisLabel: { color: theme.muted },
          nameTextStyle: { color: theme.ink },
          splitLine: { lineStyle: { color: theme.line } },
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
          axisLabel: { width: 145, overflow: "truncate", color: theme.ink },
        },
        series: [
          {
            type: "bar",
            data: rows.map((row) => ({
              value: row.value,
              itemStyle: { color: palette.getPropertyValue(mapColorTokens[row.tone]).trim() },
            })),
            label: {
              show: true,
              position: "right",
              color: theme.ink,
              formatter: (entry: { value: unknown }) => n(Number(entry.value), 3),
            },
            barMaxWidth: 24,
          },
        ],
      });
    });
    chart.on("click", (p) => {
      const item = items.find((i) => i.id === rows[p.dataIndex]?.id);
      if (item) onChoose(item);
    });
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(el.current);
    return () => {
      resize.disconnect();
      unwatchTheme();
      chart.dispose();
    };
  }, [items, layer, overuse, scenario, scenarioRegion, marker, onChoose]);
  return (
    <div
      ref={el}
      role="img"
      aria-label="Сравнение показателя по объектам; те же значения доступны в таблице"
      style={{ height: Math.max(240, items.length * 35 + 55) }}
    />
  );
}
function RoadMap({
  roads,
  route,
  active,
  selected,
  onChoose,
}: {
  roads: Roads;
  route: Route | null;
  active: string;
  selected: string[];
  onChoose: (id: string) => void;
}) {
  const el = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const points = useRef<L.LayerGroup | null>(null);
  const [tileError, setTileError] = useState(false);
  useEffect(() => {
    if (!el.current) return;
    const map = L.map(el.current, { scrollWheelZoom: false });
    mapRef.current = map;
    points.current = L.layerGroup().addTo(map);
    const resize = new ResizeObserver(() => map.invalidateSize());
    resize.observe(el.current);
    return () => {
      resize.disconnect();
      map.remove();
      mapRef.current = null;
      points.current = null;
    };
  }, []);
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const bounds = L.latLngBounds(
      roads.offices.map((o) => [o.lat, o.lon] as L.LatLngTuple),
    );
    if (route)
      route.geometry.coordinates.forEach(([lon, lat]) =>
        bounds.extend([lat, lon]),
      );
    if (bounds.isValid()) {
      map.fitBounds(bounds, { padding: [25, 25], maxZoom: 13 });
    } else {
      map.setView([61, 90], 3);
    }
  }, [roads, route]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !roads.tile_url) return;
    setTileError(false);
    const tiles = L.tileLayer(roads.tile_url, {
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      maxZoom: 19,
    })
      .on("tileerror", () => setTileError(true))
      .addTo(map);
    return () => {
      tiles.remove();
    };
  }, [roads.tile_url]);
  useEffect(() => {
    const map = mapRef.current;
    const group = points.current;
    if (!map || !group) return;
    group.clearLayers();
    roads.offices.forEach((o) => {
      const order = selected.indexOf(o.id);
      const label = document.createElement("span");
      label.textContent = [o.name, o.address_label].filter(Boolean).join(" · ");
      const icon = L.divIcon({
        className: `road-pin${active === o.id ? " is-selected" : ""}`,
        html: order < 0 ? "●" : String(order + 1),
        iconSize: [28, 28],
      });
      L.marker([o.lat, o.lon], {
        icon,
        title: label.textContent,
        alt: label.textContent,
      })
        .addTo(group)
        .bindTooltip(label)
        .on("click", () => onChoose(o.id));
    });
    if (route) {
      L.polyline(
        route.geometry.coordinates.map(([lon, lat]) => [lat, lon]),
        { color: "#e6613b", weight: 5 },
      ).addTo(group);
    }
  }, [roads, route, active, selected, onChoose]);
  useEffect(() => {
    const office = roads.offices.find((o) => o.id === active);
    if (office && !route) {
      const map = mapRef.current;
      if (map) map.setView([office.lat, office.lon], Math.max(map.getZoom(), 12));
    }
  }, [active, roads, route]);
  return (
    <>
      <div
        ref={el}
        className="road-map"
        aria-label="Дорожная карта отделений"
      />
      <p className="map-note">
        {!roads.tile_url || tileError
          ? "Подложка недоступна. Показана схема координат; список отделений доступен ниже."
          : "Масштаб меняется кнопками + и −. Колёсико прокручивает страницу."}
      </p>
    </>
  );
}
function MapFrame({
  label,
  children,
  controls,
}: {
  label: string;
  children: React.ReactNode;
  controls?: React.ReactNode;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    const update = () =>
      setExpanded(document.fullscreenElement === frame.current);
    document.addEventListener("fullscreenchange", update);
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);
  return (
    <div className="map-frame" ref={frame} aria-label={label}>
      <div className="map-tools">
        {controls}
        {document.fullscreenEnabled && (
          <button
            type="button"
            className="button button-subtle"
            onClick={() => {
              const change = expanded
                ? document.exitFullscreen()
                : frame.current?.requestFullscreen();
              void change?.catch(() => setExpanded(false));
            }}
          >
            {expanded ? "Выйти из полноэкранного режима" : "Развернуть карту"}
          </button>
        )}
      </div>
      {children}
    </div>
  );
}
function App() {
  const [data, setData] = useState<Overview | null>(null),
    [date, setDate] = useState(
      () => new URLSearchParams(location.search).get("as_of") || "",
    ),
    [layer, setLayer] = useState("novelty"),
    [resource, setResource] = useState("electricity"),
    [regionIds, setRegionIds] = useState<string[]>([]),
    [selectedOffices, setSelectedOffices] = useState<string[]>([]),
    [office, setOffice] = useState<Item | null>(null),
    [assets, setAssets] = useState<Asset[]>([]),
    [asset, setAsset] = useState<Asset | null>(null),
    [overuseData, setOveruse] = useState<Overuse | null>(null),
    [status, setStatus] = useState("Загрузка карты…"),
    [mode, setMode] = useState(
      params.get("mode") === "analytics" || (!params.has("mode") && Boolean(runId || params.has("as_of")))
        ? "analytics"
        : "road",
    ),
    [overviewRetry, setOverviewRetry] = useState(0),
    [roadRetry, setRoadRetry] = useState(0),
    [roadScope, setRoadScope] = useState<MapScope>(params.get("scope") === "archive" ? "archive" : "registry"),
    [detailStatus, setDetailStatus] = useState(""),
    [showComparison, setShowComparison] = useState(false),
    [roads, setRoads] = useState<Roads | null>(null),
    [roadRegionsSelected, setRoadRegionsSelected] = useState<string[]>([]),
    [roadGroup, setRoadGroup] = useState(""),
    [roadAvailability, setRoadAvailability] = useState(""),
    [roadOfficeStatus, setRoadOfficeStatus] = useState(""),
    [assetType, setAssetType] = useState(""),
    [registry, setRegistry] = useState<RegistryOffice[] | null>(null),
    [registryFailed, setRegistryFailed] = useState(false),
    [roadOffice, setRoadOffice] = useState(officeId || ""),
    [roadStatus, setRoadStatus] = useState("Загрузка дорожных данных…"),
    [selected, setSelected] = useState<string[]>([]),
    [route, setRoute] = useState<Route | null>(null),
    [routing, setRouting] = useState(false);
  const officeRequest = useRef(0);
  const viewport = useAnalyticViewport();
  const [useAnalyticFallback, setUseAnalyticFallback] = useState(false);
  const [analyticMapError, setAnalyticMapError] = useState("");
  const [analyticMapAttempt, setAnalyticMapAttempt] = useState(0);
  const { zoom, changeZoom } = viewport;
  const overuse = layer === "overuse" && overuseData?.resource === resource ? overuseData : null;
  const initialSelection = useRef(true);
  const initialRoadRegion = useRef(true);
  const [overviewFailed, setOverviewFailed] = useState(false);
  useEffect(() => {
    let active = true;
    officeRequest.current++;
    setOverviewFailed(false);
    setStatus("Загрузка карты…");
    setData(null);
    setSelectedOffices([]);
    setOffice(null);
    const p = new URLSearchParams();
    if (date) p.set("as_of", date);
    if (runId) p.set("run_id", runId);
    json<Overview>(`/api/demo/infrastructure-map?${p}`)
      .then((d) => {
        if (!active) return;
        setData(d);
        setRegionIds((selected) => selected.filter((id) => d.regions.some((region) => region.id === id)));
        if (d.scenario) setLayer("scenario");
        setStatus(d.regions.length ? "" : "В архиве нет доступных регионов.");
        if (initialSelection.current) {
          initialSelection.current = false;
          const id = officeId || d.scenario?.office_id;
          const initialOffice = d.offices.find((entry) => entry.id === id);
          const initialRegion = d.regions.find(
            (entry) => entry.id === initialOffice?.region_id,
          );
          if (initialOffice && officeId && defaultMapMode && !params.has("scope")) setRoadScope("archive");
          if (initialRegion && initialOffice) {
            setRegionIds([initialRegion.id]);
            setSelectedOffices([initialOffice.id]);
            loadOffice(initialOffice, d.as_of);
          }
        }
      })
      .catch(() => {
        if (!active) return;
        setOverviewFailed(true);
        setStatus(
          "Не удалось загрузить аналитическую карту. Попробуйте ещё раз.",
        );
      });
    return () => {
      active = false;
    };
  }, [date, overviewRetry]);
  useEffect(() => {
    if (!data || layer !== "overuse") {
      setOveruse(null);
      if (data?.regions.length) setStatus("");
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
              ? ""
              : "На этот период сопоставимых данных нет.",
          );
        }
      })
      .catch(
        () =>
          active &&
          setStatus(
            "Не удалось загрузить данные о перерасходе. Выберите ресурс заново или откройте другой слой.",
          ),
      );
    return () => {
      active = false;
    };
  }, [data, layer, resource]);
  useEffect(() => {
    if (mode !== "road") return;
    const request = new AbortController();
    setRoadStatus("Загрузка дорожных данных…");
    json<Roads>("/api/map/road-offices", { signal: request.signal })
      .then((d) => {
        if (!request.signal.aborted) {
          setRoads(d);
          if (initialRoadRegion.current) {
            initialRoadRegion.current = false;
            const officeRegion = d.offices.find((office) => office.id === officeId)?.region_id;
            const initialRegion = requestedRoadRegion || officeRegion;
            if (initialRegion) setRoadRegionsSelected([initialRegion]);
          }
          setRoadStatus(
            !d.offices.length
              ? "Реальные координаты отделений не загружены."
              : !d.routing_enabled
                ? "Дорожные маршруты недоступны. Локальный сервис OSRM не настроен."
                : "",
          );
        }
      })
      .catch((cause) => {
        if (!request.signal.aborted)
          setRoadStatus(`Не удалось загрузить рабочие координаты. ${(cause as Error).message}`);
      });
    setRegistryFailed(false);
    registryOffices(request.signal)
      .then((entries) => {
        if (!request.signal.aborted) setRegistry(entries);
      })
      .catch(() => {
        if (!request.signal.aborted) {
          setRegistry(null);
          setRegistryFailed(true);
        }
      });
    return () => request.abort();
  }, [mode, roadRetry]);

  const clearOffice = () => {
    officeRequest.current++;
    setOffice(null);
    setDetailStatus("");
  };
  const selectRegions = (ids: string[]) => {
    setRegionIds(ids);
    const valid = new Set(data?.offices.filter((entry) => entry.region_id && ids.includes(entry.region_id)).map((entry) => entry.id));
    setSelectedOffices((selected) => selected.filter((id) => valid.has(id)));
    if (office && !valid.has(office.id)) clearOffice();
    changeZoom(1);
  };
  const loadOffice = (i: Item, asOf: string) => {
    const request = ++officeRequest.current;
    setOffice(i);
    setAssets([]);
    setAsset(null);
    setAssetType("");
    setDetailStatus("Загрузка оборудования…");
    const p = new URLSearchParams({ office_id: i.id, as_of: asOf });
    json<{ office: Item; assets: Asset[] }>(
      `/api/demo/infrastructure-map/office?${p}`,
    )
      .then((d) => {
        if (request !== officeRequest.current) return;
        setOffice({ ...d.office, open_incidents: i.open_incidents });
        setAssets(d.assets);
        setDetailStatus(
          d.assets.length
            ? ""
            : "На дату снимка в архиве нет оборудования этого отделения.",
        );
      })
      .catch(() => {
        if (request === officeRequest.current)
          setDetailStatus(
            "Не удалось загрузить оборудование. Выберите отделение повторно.",
          );
      });
  };
  const choose = (i: Item) => {
    if (!data) return;
    if (!i.region_id) {
      selectRegions([i.id]);
      return;
    }
    if (!regionIds.includes(i.region_id)) selectRegions([...regionIds, i.region_id]);
    setSelectedOffices((selected) => selected.includes(i.id) ? selected : [...selected, i.id]);
    loadOffice(i, data.as_of);
  };
  const toggleMarker = (item: Item) => {
    if (!selectedOffices.includes(item.id)) {
      choose(item);
      return;
    }
    setSelectedOffices((selected) => selected.filter((id) => id !== item.id));
    if (office?.id === item.id) clearOffice();
  };
  const region = regionIds.length === 1 ? data?.regions.find((entry) => entry.id === regionIds[0]) : undefined;
  const visibleOffices = data?.offices.filter((i) => !regionIds.length || (i.region_id && regionIds.includes(i.region_id))) ?? [];
  const items = regionIds.length ? visibleOffices : data?.regions ?? [];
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
        excess?.excess == null
          ? "нет данных"
          : `перерасход ${n(excess.excess, 2)} ${units[overuse?.unit || ""] || overuse?.unit || ""}`,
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
      item.critical_under_35 > 0 ? 2 : value == null ? 3 : value >= 65 ? 0 : value >= 35 ? 1 : 2,
      `новизна ${pct(value)}${item.critical_under_35 > 0 ? ` · критичных активов с новизной ниже 35%: ${item.critical_under_35}` : ""}`,
    );
  };
  const overValues = (m?: Metric) =>
    m
      ? [
          m.excess == null
            ? "Нет данных"
            : `${n(m.excess, 2)} ${units[overuse?.unit || ""] || overuse?.unit || ""}`,
          m.comparable_days ? n(m.episode_count, 0) : "—",
          m.eligible_days
            ? `${m.comparable_days} / ${m.eligible_days}`
            : "Ресурс неприменим",
          m.estimated_cost_rub == null
            ? "Нет данных"
            : `${n(m.estimated_cost_rub, 2)} ₽`,
        ]
      : ["Нет данных", "Нет данных", "Нет данных", "Нет данных"];
  const maxExcess = Math.max(0, ...visibleOffices.map((point) => Number(overuse?.offices[point.id]?.excess ?? 0)));
  const heatPoints = maxExcess ? visibleOffices.flatMap(({ id, name, lat, lon }) => {
    const value = Number(overuse?.offices[id]?.excess ?? 0) / maxExcess;
    return lat == null || lon == null || value <= 0 ? [] : [{ id, name, lat, lon, value }];
  }) : [];
  const mapPalette = getComputedStyle(document.documentElement);
  const analyticPoints = items.flatMap((item) => {
    if (item.lat == null || item.lon == null) return [];
    const indicator = marker(item);
    return [{
      ...item, lat: item.lat, lon: item.lon,
      color: mapPalette.getPropertyValue(mapColorTokens[indicator.tone]).trim(),
      detail: indicator.label.slice(item.name.length + 3),
      href: item.region_id ? `/registry?${new URLSearchParams({ id: item.id })}` : undefined,
    }];
  });
  const archivePoints = useMemo(() => (data?.offices ?? []).flatMap((point): RoadOffice[] =>
    point.lat == null || point.lon == null || !point.region_id ? [] : [{
      ...point, lat: point.lat, lon: point.lon, region_id: point.region_id,
      code: point.id, address_label: "", geography_source: null,
    }]), [data]);
  const roadPoints = roadScope === "archive" ? archivePoints : roads?.offices ?? emptyRoadPoints;
  const roadEntries = useMemo(() => {
    const entries = new Map<string, RegistryOffice>(
      (registry ?? [])
        .filter((o) => Boolean(o.dataset_id) === (roadScope === "archive") && o.status !== "archived")
        .map((o) => [o.id, o]),
    );
    for (const o of roadPoints) {
      if (!entries.has(o.id))
        entries.set(o.id, { ...o, status: "", dataset_id: null });
    }
    return Array.from(entries.values());
  }, [registry, roadPoints, roadScope]);
  const roadRegions = Array.from(
    new Set(roadEntries.map((o) => o.region_id)),
  ).sort();
  const roadGroups = Array.from(
    new Set(
      roadEntries
        .filter((o) => !roadRegionsSelected.length || roadRegionsSelected.includes(o.region_id))
        .flatMap((o) => (o.group_id ? [o.group_id] : [])),
    ),
  ).sort();
  const roadCoordinates = useMemo(
    () => new Set(roadPoints.map((o) => o.id)),
    [roadPoints],
  );
  const filteredRoads = useMemo(
    () =>
      roadEntries.filter(
        (o) =>
          (!roadRegionsSelected.length || roadRegionsSelected.includes(o.region_id)) &&
          (!roadGroup || o.group_id === roadGroup) &&
          (!roadOfficeStatus || o.status === roadOfficeStatus) &&
          (!roadAvailability ||
            roadCoordinates.has(o.id) === (roadAvailability === "present")),
      ),
    [
      roadEntries,
      roadRegionsSelected,
      roadGroup,
      roadOfficeStatus,
      roadAvailability,
      roadCoordinates,
    ],
  );
  const localRoads = useMemo(() => {
    const ids = new Set(filteredRoads.map((o) => o.id));
    return {
      tile_url: roads?.tile_url ?? null, dataset: roads?.dataset ?? null,
      can_import: roads?.can_import ?? false, routing_enabled: Boolean(roads?.routing_enabled) && roadScope === "registry",
      offices: roadPoints.filter((o) => ids.has(o.id)),
    };
  }, [roads, roadPoints, roadScope, filteredRoads]);
  const visibleRoadPoints = useMemo(() => new Map(localRoads.offices.map((o) => [o.id, o])), [localRoads]);
  const geographicPoints = useMemo(() => localRoads.offices.map((o) => ({
    ...o, href: `/registry?${new URLSearchParams({ id: o.id })}`,
  })), [localRoads]);
  const activeRoad = filteredRoads.find((o) => o.id === roadOffice);
  const activeRoadPoint = visibleRoadPoints.get(roadOffice);
  const [roadReset, setRoadReset] = useState(0);
  const [roadPage, setRoadPage] = useState(0);
  useEffect(() => { setRoadPage(0); }, [filteredRoads]);
  const lastRoadPage = Math.max(0, Math.ceil(filteredRoads.length / roadPageSize) - 1);
  const currentRoadPage = Math.min(roadPage, lastRoadPage);
  const firstRoadRow = currentRoadPage * roadPageSize;
  const roadPageRows = filteredRoads.slice(firstRoadRow, firstRoadRow + roadPageSize);
  const clearRoute = () => {
    setSelected([]);
    setRoute(null);
    setRoadStatus("");
  };
  const changeRoadFilter =
    (update: (value: string) => void) => (value: string) => {
      update(value);
      setRoadOffice("");
      clearRoute();
    };
  const resetRoadRegions = (values: string[]) => {
    setRoadRegionsSelected(values);
    setRoadGroup("");
    setRoadOffice("");
    clearRoute();
  };
  const toggleRoadStop = (id: string) => {
    if (routing || (!selected.includes(id) && selected.length >= 8)) return;
    setSelected((stops) => stops.includes(id) ? stops.filter((stop) => stop !== id) : [...stops, id]);
    setRoute(null);
    setRoadStatus("");
  };
  const exportRoads = () => {
    const cell = (value: string) => {
      const safe = /^[=+@-]/.test(value.trimStart()) ? "'" + value : value;
      return '"' + safe.replaceAll('"', '""') + '"';
    };
    const rows = (
      selected.length
        ? selected.flatMap((id) => filteredRoads.find((o) => o.id === id) ?? [])
        : filteredRoads
    ).map((o) => [
      o.code,
      o.name,
      regionName(o.region_id, data?.regions),
      o.address_label ?? "",
    ]);
    const csv = [["Код ОПС", "Отделение", "Регион", "Адрес"], ...rows]
      .map((row) => row.map(cell).join(";"))
      .join("\r\n");
    const url = URL.createObjectURL(
      new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "Отделения.csv";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
  };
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
    } catch (cause) {
      setRoute(null);
      setRoadStatus(`Дорожный маршрут не построен. ${(cause as Error).message}`);
    } finally {
      setRouting(false);
    }
  };
  return (
    <>
      <header className="map-page-header">
        <h1>Карта инфраструктуры</h1>
        <p>
          {mode === "analytics"
            ? "Синтетический архив · условная схема сети"
            : "Реальные координаты из реестра отделений"}
        </p>
      </header>
      <div className="map-modes" role="group" aria-label="Режим карты">
        <button
          type="button"
          className={
            mode === "analytics"
              ? "button button-primary"
              : "button button-subtle"
          }
          aria-pressed={mode === "analytics"}
          onClick={() => setMode("analytics")}
        >
          Аналитика сети
        </button>
        <button
          type="button"
          className={
            mode === "road" ? "button button-primary" : "button button-subtle"
          }
          aria-pressed={mode === "road"}
          onClick={() => setMode("road")}
        >
          Отделения на карте
        </button>
      </div>
      {mode === "analytics" && (
        <>
          <section
            className="card map-controls"
            aria-label="Настройки аналитической карты"
          >
            <SearchableSelect
              label="Регионы"
              multiple
              value={regionIds}
              onChange={selectRegions}
              disabled={!data}
              options={[
                { value: "", label: "Вся сеть" },
                ...(data?.regions ?? []).map((o) => ({
                  value: o.id,
                  label: o.name,
                  search: o.id,
                })),
              ]}
            />
            <SearchableSelect
              label="Отделение для просмотра"
              value={office?.id || ""}
              onChange={(value) => {
                const entry = visibleOffices.find((item) => item.id === value);
                if (entry) choose(entry);
                else {
                  clearOffice();
                  setSelectedOffices([]);
                }
              }}
              disabled={!data}
              options={[
                { value: "", label: "Без выбора" },
                ...visibleOffices.map((o) => ({
                  value: o.id,
                  label: o.name,
                  search: `${o.id} ${o.region_id || ""}`,
                })),
              ]}
            />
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
                <option value="novelty">Возраст и остаток ресурса</option>
                <option value="risk">Максимальный риск отказа</option>
                <option value="overuse">Перерасход</option>
                <option value="incidents">Открытые инциденты</option>
                <option value="condition" disabled>
                  Техническое состояние · нет данных
                </option>
                <option value="maintenance" disabled>
                  Просроченное обслуживание · нет данных
                </option>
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
              {data &&
                `Снимок демо-архива от ${displayCalendarDate(data.as_of)} · горизонт риска ${n(data.horizon_days, 0)} дней`}
            </p>
            {data?.scenario && (
              <p className="map-note">
                {data.scenario.office_id} · ожидаемые первые отказы: база{" "}
                {n(data.scenario.expected_failures?.baseline?.value, 3)} ·
                вариант {n(data.scenario.expected_failures?.variant?.value, 3)}{" "}
                · изменение {n(data.scenario.expected_failures?.delta, 3)} ·{" "}
                <a href="/infrastructure-map">К общей карте</a>
              </p>
            )}
          </section>
          {status && (
            <p role="status" className="map-status">
              {status}
            </p>
          )}
          {overviewFailed && (
            <button
              type="button"
              className="button button-subtle map-retry"
              onClick={() => setOverviewRetry((value) => value + 1)}
            >
              Повторить загрузку
            </button>
          )}
          {data && (
            <section className="card map-card">
              <div className="map-heading">
                <h2>{region?.name ?? (regionIds.length ? "Отделения выбранных регионов" : "Регионы сети")}</h2>
                {!!regionIds.length && (
                  <button
                    className="button button-subtle"
                    onClick={() => selectRegions([])}
                  >
                    ← Все регионы
                  </button>
                )}
              </div>
              {analyticMapError && <p className="map-note" role="status">{analyticMapError}</p>}
              <div className="map-legend-panel">
                <h3>
                  {layerTitles[layer]}
                  {layer === "overuse" && overuse
                    ? ` · объём за период, ${units[overuse.unit] || overuse.unit}`
                    : ""}
                </h3>
                <MapLegend labels={markerLabels[layer]} />
              </div>
              <p className="map-note">
                Модельные координаты демоархива. {regionIds.length
                  ? "Выбирайте отделения на карте или в списке."
                  : useAnalyticFallback ? "Выберите регион, чтобы открыть его отделения."
                    : "Число на маркере показывает количество ОПС. Нажмите на группу для приближения или на регион для перехода к отделениям."}
              </p>
              <MapFrame
                label="Аналитическая карта"
                controls={useAnalyticFallback ? (
                  <>
                    <button
                      type="button"
                      className="button button-subtle"
                      aria-label="Уменьшить схему"
                      disabled={zoom === 1}
                      onClick={() => changeZoom(zoom - 0.5)}
                    >
                      −
                    </button>
                    <button
                      type="button"
                      className="button button-subtle"
                      aria-label="Увеличить схему"
                      disabled={zoom === 4}
                      onClick={() => changeZoom(zoom + 0.5)}
                    >
                      +
                    </button>
                    <button
                      type="button"
                      className="button button-subtle"
                      onClick={() => changeZoom(1)}
                    >
                      Сбросить масштаб
                    </button>
                    <button className="button button-subtle" type="button" onClick={() => {
                      setUseAnalyticFallback(false);
                      setAnalyticMapError("");
                      setAnalyticMapAttempt((value) => value + 1);
                    }}>Открыть географическую карту</button>
                  </>
                ) : <button className="button button-subtle" type="button" onClick={() => {
                  setAnalyticMapAttempt((value) => value + 1);
                }}>Сбросить масштаб</button>}
              >
                {useAnalyticFallback ? <AnalyticViewport viewport={viewport}>
                  <AnalyticMap
                    items={items}
                    marker={marker}
                    onChoose={toggleMarker}
                    active={office?.id}
                    selected={selectedOffices}
                    showHeat={layer === "overuse"}
                    heat={overuse ? visibleOffices.map((point) => ({
                      ...point,
                      weight: Number(metric(point)?.excess ?? 0),
                    })) : []}
                  />
                </AnalyticViewport> : <LoadableGeographicMap
                  key={analyticMapAttempt}
                  offices={regionIds.length ? analyticPoints : []}
                  regions={regionIds.length ? undefined : analyticPoints.map((point) => ({ ...point, count: point.office_count ?? 0 }))}
                  heatPoints={heatPoints}
                  active={office?.id}
                  selected={selectedOffices}
                  showHeat={layer === "overuse"}
                  modelCoordinates
                  onChoose={(id) => {
                    const item = items.find((entry) => entry.id === id);
                    if (item) toggleMarker(item);
                  }}
                  onUnavailable={(cause) => { setAnalyticMapError(cause); setUseAnalyticFallback(true); }}
                  fullscreen={false}
                />}
              </MapFrame>
              {selectedOffices.length > 0 && <div className="map-heading">
                <p role="status">Выбрано отделений: {selectedOffices.length}</p>
                <button className="button button-subtle" type="button" onClick={() => {
                  setSelectedOffices([]);
                  clearOffice();
                }}>Снять выбор</button>
              </div>}
              {layer === "overuse" && (
                <p className="map-note">
                  Яркость показывает плотность перерасхода. Максимум рассчитан
                  отдельно для текущего вида. Столбцы показывают суммы по
                  объектам.{" "}
                  {overuse &&
                    `${displayCalendarDate(overuse.start)} — ${displayCalendarDate(overuse.end_exclusive)} (конец не включается).`}
                </p>
              )}
              <p className="map-summary">
                {regionIds.length > 1
                  ? `ОПС ${items.length} · Регионов ${regionIds.length}`
                  : layer === "overuse"
                  ? overuse
                    ? `Оценено ОПС ${(region ? overuse.regions[region.id] : overuse.summary)?.assessed_offices ?? 0} · ${overValues(region ? overuse.regions[region.id] : overuse.summary).join(" · ")}`
                    : "Данные о перерасходе ещё не загружены."
                  : `ОПС ${region ? items.length : data.offices.length} · ${summarize(region || data.summary)}`}
              </p>
              {items.length ? (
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
                              "Средний риск",
                              "Макс. риск",
                              "Макс. риск критичных",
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
                          className={selectedOffices.includes(i.id) ? "is-selected" : ""}
                        >
                          <th scope="row">{i.name}</th>
                          {(layer === "overuse"
                            ? overValues(metric(i))
                            : [
                                pct(i.novelty_pct),
                                pct(i.weighted_risk, 100),
                                pct(i.max_asset_probability, 100),
                                pct(i.critical_max_probability, 100),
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
              ) : (
                <p className="map-note">В выбранной области нет объектов.</p>
              )}
              {items.length > 0 && (
                <details
                  className="map-comparison"
                  onToggle={(event) =>
                    setShowComparison(event.currentTarget.open)
                  }
                >
                  <summary>Сравнить на диаграмме</summary>
                  {showComparison && (
                    <Chart
                      items={items}
                      layer={layer}
                      overuse={overuse}
                      scenario={data.scenario}
                      scenarioRegion={scenarioRegion}
                      marker={marker}
                      onChoose={choose}
                    />
                  )}
                </details>
              )}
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
                  {layer === "overuse" &&
                    overuse &&
                    metric(office)?.applicable && (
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
              {detailStatus && (
                <p role="status" className="map-note">
                  {detailStatus}
                </p>
              )}
              {assets.length > 0 && (
                <SearchableSelect
                  label="Тип оборудования"
                  value={assetType}
                  onChange={(value) => {
                    setAssetType(value);
                    setAsset(null);
                  }}
                  options={[
                    { value: "", label: "Все типы" },
                    ...Array.from(new Set(assets.map((a) => a.type))).map(
                      (type) => ({ value: type, label: labels[type] || type }),
                    ),
                  ]}
                />
              )}
              {assets.length > 0 && (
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
                      {assets
                        .filter((a) => !assetType || a.type === assetType)
                        .map((a) => (
                          <tr key={a.id}>
                            <th scope="row">{labels[a.type] || a.type}</th>
                            <td>{n(a.quantity, 0)}</td>
                            <td>{critical[a.criticality] || "Нет данных"}</td>
                            <td>{pct(a.novelty_pct)}</td>
                            <td>{pct(a.failure_probability, 100)}</td>
                            <td>
                              <button onClick={() => setAsset(a)}>
                                Подробнее
                              </button>
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              )}
              {asset && (
                <div className="asset-detail">
                  <h3>
                    {labels[asset.type] || asset.type} · {asset.id}
                  </h3>
                  <p>
                    Ввод {asset.installed_at ? displayCalendarDate(asset.installed_at) : "нет данных"} · Возраст{" "}
                    {n(asset.age_years)} лет · Срок службы {n(asset.life_years)}{" "}
                    лет
                  </p>
                  <p>
                    Новизна {pct(asset.novelty_pct)} · Риск за{" "}
                    {data.horizon_days} дней{" "}
                    {pct(asset.failure_probability, 100)} · Критичность{" "}
                    {critical[asset.criticality] || "Нет данных"}
                  </p>
                </div>
              )}
            </section>
          )}
          <section className="card map-card map-note">
            <h2>Как читать показатели</h2>
            <p>
              Новизна — возрастной индекс от 0 до 100. Веса позиций по
              критичности: 3 для высокой, 2 для средней, 1 для остальных.
              Покрытие — доля веса с оценкой. Критичные позиции с новизной ниже
              35 учитываются отдельно.
            </p>
            <p>
              Риск — максимальная вероятность первого отказа одной позиции;
              сумма вероятностей даёт ожидаемое число первых отказов. Модель
              Вейбулла использует β = 2 и срок службы из архива в качестве η.
              Пороги демонстрационные.
            </p>
          </section>
        </>
      )}
      {mode === "road" && (
        <>
          <section
            className="card map-controls"
            aria-label="Настройки дорожной карты"
          >
            <label className="field">
              Набор отделений
              <select value={roadScope} disabled={routing} onChange={(event) => {
                setRoadScope(event.target.value as MapScope);
                setRoadOfficeStatus("");
                resetRoadRegions([]);
              }}>
                <option value="registry">Рабочий реестр</option>
                <option value="archive">Демоархив · модельные координаты</option>
              </select>
            </label>
            <SearchableSelect
              label="Регионы"
              multiple
              value={roadRegionsSelected}
              onChange={resetRoadRegions}
              disabled={routing}
              options={[
                { value: "", label: "Все регионы" },
                ...roadRegions.map((id) => ({
                  value: id,
                  label: regionName(id, data?.regions),
                  search: id,
                })),
              ]}
            />
            {roadGroups.length > 0 && (
              <SearchableSelect
                label="Группа"
                value={roadGroup}
                disabled={routing}
                onChange={changeRoadFilter(setRoadGroup)}
                options={[
                  { value: "", label: "Все группы" },
                  ...roadGroups.map((id) => ({ value: id, label: id })),
                ]}
              />
            )}
            <SearchableSelect
              label="Отделение"
              value={activeRoad?.id || ""}
              onChange={setRoadOffice}
              options={[
                { value: "", label: "Все отделения" },
                ...filteredRoads.map((o) => ({
                  value: o.id,
                  label: `${o.name} · ${o.code}`,
                  search: `${o.id} ${o.address_label || ""}`,
                })),
              ]}
            />
            {registry && (
              <>
                <label className="field">
                  Координаты
                  <select
                    value={roadAvailability}
                    disabled={routing}
                    onChange={(event) =>
                      changeRoadFilter(setRoadAvailability)(event.target.value)
                    }
                  >
                    <option value="">Любые</option>
                    <option value="present">Есть координаты</option>
                    <option value="missing">Без координат</option>
                  </select>
                </label>
                <label className="field">
                  Статус отделения
                  <select
                    value={roadOfficeStatus}
                    disabled={routing}
                    onChange={(event) =>
                      changeRoadFilter(setRoadOfficeStatus)(event.target.value)
                    }
                  >
                    <option value="">Все статусы</option>
                    <option value="active">Работает</option>
                    <option value="temporarily_closed">Временно закрыто</option>
                  </select>
                </label>
              </>
            )}
          </section>
          <section className="card map-card">
            <div className="map-heading">
              <h2>Расположение отделений</h2>
              {roadScope === "registry" && roads?.can_import && (
                <a className="button button-subtle" href="/geography/import">
                  Импорт координат ОПС
                </a>
              )}
            </div>
            {roadScope === "archive" && <p className="map-note">
              Точки демоархива используют модельные координаты. Дорожные маршруты строятся по рабочему реестру.
            </p>}
            {roadScope === "registry" && !roads && roadStatus && (
              <p role="status" className="map-note">
                {roadStatus}
              </p>
            )}
            {roadScope === "registry" && !roads && roadStatus.startsWith("Не удалось") && (
              <button
                type="button"
                className="button button-subtle map-retry"
                onClick={() => setRoadRetry((value) => value + 1)}
              >
                Повторить загрузку
              </button>
            )}
            <MapFrame
              label="Дорожная карта"
              controls={<button type="button" className="button button-subtle" onClick={() => {
                setRoadOffice("");
                setRoadReset((value) => value + 1);
              }}>Сбросить масштаб</button>}
            >
              <InfrastructureGeography
                scope={roadScope}
                offices={geographicPoints}
                regions={roadRegionsSelected}
                route={route?.geometry.coordinates}
                active={roadOffice}
                selected={route?.office_ids ?? selected}
                onChoose={setRoadOffice}
                resetKey={roadReset}
                asOf={data?.as_of}
                onAnalytics={() => setMode("analytics")}
                rasterError={roads?.tile_error}
                rasterFallback={localRoads.tile_url ? <RoadMap
                  key={roadReset} roads={localRoads} route={route} active={roadOffice}
                  selected={selected} onChoose={setRoadOffice}
                /> : undefined}
              />
            </MapFrame>
            <ul className="map-legend" aria-label="Обозначения дорожной карты">
              <li>● Отделение</li>
              <li>◎ Выбранное отделение</li>
              <li>① Порядок остановок</li>
              {route && <li>━ Дорожный маршрут</li>}
            </ul>
            {(roads || data) && !localRoads.offices.length && (
              <div className="map-note" role="status">
                {roadPoints.length
                  ? "У отделений по выбранным фильтрам нет точек на карте."
                  : roadScope === "archive" ? "В доступной части демоархива нет координат."
                    : "В доступной части реестра нет рабочих координат."}
              </div>
            )}
            {registryFailed && (
              <p role="status" className="map-note">
                Не удалось загрузить список реестра. Доступны точки с координатами; фильтры по группе и статусу временно недоступны.
              </p>
            )}
            {localRoads && (
              <p className="map-summary">
                {registry
                  ? `На карте ${n(localRoads.offices.length, 0)} из ${n(filteredRoads.length, 0)} отделений`
                  : `На карте отделений с координатами — ${n(localRoads.offices.length, 0)}`}
              </p>
            )}
            {activeRoad && (
              <div className="asset-detail">
                <h3>
                  {activeRoad.name} · {activeRoad.code}
                </h3>
                <p>
                  {activeRoad.address_label || "Адрес отсутствует"} ·{" "}
                  {regionName(activeRoad.region_id, data?.regions)}
                </p>
                <p>
                  {activeRoadPoint ? (
                    activeRoadPoint.geography_source ? (
                      <>
                        <a
                          href={activeRoadPoint.geography_source.url}
                          rel="noreferrer"
                        >
                          {activeRoadPoint.geography_source.label}
                        </a>{" "}
                        · {displayCalendarDate(activeRoadPoint.geography_source.as_of)}
                      </>
                    ) : (
                      roadScope === "archive" ? "Модельные координаты" : "Координаты из карточки отделения"
                    )
                  ) : (
                    "Координаты отсутствуют"
                  )}
                </p>
                <a
                  href={`/registry?${new URLSearchParams({ id: activeRoad.id })}`}
                >
                  Открыть в реестре
                </a>
                {activeRoadPoint && roadScope === "registry" && <button className="button button-subtle" type="button"
                  disabled={routing || (!selected.includes(activeRoad.id) && selected.length >= 8)}
                  onClick={() => toggleRoadStop(activeRoad.id)}>
                  {selected.includes(activeRoad.id) ? "Удалить остановку" : "Добавить в маршрут"}
                </button>}
              </div>
            )}
            {roadScope === "registry" && localRoads.offices.length > 0 && (
              <section className="road-selection">
                <h3>Дорожный маршрут</h3>
                <p className="map-note">
                  Выберите от двух до восьми отделений. Первое и последнее
                  отделения станут началом и концом маршрута.{" "}
                  {roads?.dataset && `Дорожный граф — ${roads.dataset}.`}
                </p>
                <SearchableSelect
                  label="Добавить остановку"
                  value=""
                  disabled={routing || selected.length >= 8}
                  onChange={toggleRoadStop}
                  options={localRoads.offices
                    .filter((o) => !selected.includes(o.id))
                    .map((o) => ({
                      value: o.id,
                      label: `${o.name} · ${o.code}`,
                      search: `${o.id} ${o.address_label}`,
                    }))}
                />
                {selected.length > 0 && (
                  <ol>
                    {selected.map((id) => (
                      <li key={id}>
                        {roadEntries.find((o) => o.id === id)?.name || id}
                        <button
                          type="button"
                          disabled={routing}
                          onClick={() => toggleRoadStop(id)}
                        >
                          Удалить
                        </button>
                      </li>
                    ))}
                  </ol>
                )}
                <button
                  type="button"
                  className="button button-primary"
                  disabled={
                    !roads?.routing_enabled || selected.length < 2 || routing
                  }
                  onClick={routeRequest}
                >
                  {routing ? "Построение маршрута…" : "Построить маршрут"}
                </button>
                <p role="status" className="map-note">
                  {roadStatus ||
                    (!roads?.routing_enabled
                      ? "Дорожные маршруты недоступны. Локальный сервис OSRM не настроен."
                      : "")}
                </p>
                {route && (
                  <p>
                    {n(route.distance_km, 2)} км · {n(route.minutes)} мин ·{" "}
                    {route.source.label}
                    <br />
                    {route.office_ids
                      .map(
                        (id) =>
                          roadEntries.find((o) => o.id === id)?.name || id,
                      )
                      .join(" → ")}
                  </p>
                )}
              </section>
            )}
            <div className="map-heading">
              <h3>Отделения по выбранным фильтрам</h3>
              <button
                type="button"
                className="button button-subtle"
                disabled={!filteredRoads.length}
                onClick={exportRoads}
              >
                {selected.length ? "Выгрузить остановки" : "Выгрузить список"}
              </button>
            </div>
            {filteredRoads.length ? (
              <div className="table-wrap" tabIndex={0}>
                <table>
                  <thead>
                    <tr>
                      <th>Отделение</th>
                      <th>Регион</th>
                      <th>Широта и долгота</th>
                      <th>Источник координат</th>
                      <th>Действие</th>
                    </tr>
                  </thead>
                  <tbody>
                    {roadPageRows.map((o) => {
                      const point = visibleRoadPoints.get(o.id);
                      return (
                        <tr
                          key={o.id}
                          className={roadOffice === o.id ? "is-selected" : ""}
                        >
                          <th scope="row">
                            {o.name} · {o.code}
                            <br />
                            <small>{o.address_label}</small>
                          </th>
                          <td>{regionName(o.region_id, data?.regions)}</td>
                          <td>
                            {point
                              ? `${n(point.lat, 5)} · ${n(point.lon, 5)}`
                              : roads
                                ? "Нет координат"
                                : "Нет сведений"}
                          </td>
                          <td>
                            {point?.geography_source ? (
                              <>
                                <a
                                  href={point.geography_source.url}
                                  rel="noreferrer"
                                >
                                  {point.geography_source.label}
                                </a>{" "}
                                · {displayCalendarDate(point.geography_source.as_of)}
                              </>
                            ) : point ? (
                              roadScope === "archive" ? "Модельные координаты" : "Карточка отделения"
                            ) : (
                              "—"
                            )}
                          </td>
                          <td>
                            <button
                              type="button"
                              onClick={() => setRoadOffice(o.id)}
                              aria-label={`Выбрать ${o.name}`}
                            >
                              {point ? "Показать на карте" : "Выбрать"}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              roads && (
                <p className="map-note">По выбранным фильтрам отделений нет.</p>
              )
            )}
            {lastRoadPage > 0 && <div className="map-tools" aria-label="Страницы списка отделений">
              <button type="button" className="button button-subtle" disabled={currentRoadPage === 0}
                onClick={() => setRoadPage(currentRoadPage - 1)}>Назад</button>
              <span role="status">{n(firstRoadRow + 1, 0)}–{n(firstRoadRow + roadPageRows.length, 0)} из {n(filteredRoads.length, 0)}</span>
              <button type="button" className="button button-subtle" disabled={currentRoadPage === lastRoadPage}
                onClick={() => setRoadPage(currentRoadPage + 1)}>Дальше</button>
            </div>}
          </section>
        </>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
