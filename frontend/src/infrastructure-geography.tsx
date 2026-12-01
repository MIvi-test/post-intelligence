import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { GeographicOffice } from "./geographic-map";
import { LoadableGeographicMap } from "./map-preview";

const layers = {
  offices: "Почтовые отделения",
  energy: "Потребление ресурсов",
  overuse: "Перерасход ресурсов",
  risk: "Риск отказа оборудования",
  incidents: "Активные инциденты",
  overdue: "Просроченные работы",
  weather: "Погодные условия",
  crews: "Ремонтные бригады",
  losses: "Финансовые потери · тепловая карта",
} as const;
type Layer = keyof typeof layers;
export type MapScope = "registry" | "archive";
type Crew = { id: string; name: string; office_id: string | null; lat: number; lon: number; region_id?: string };
type Metrics = {
  unit: string | null;
  start: string | null;
  end_exclusive: string | null;
  as_of: string | null;
  values: Record<string, number | null>;
  crews: Crew[];
  note: string | null;
};

const formatNumber = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const displayCalendarDate = (value: string) => value.split("-").reverse().join(".");
const displayValue = (value: number, unit: string | null) => `${formatNumber.format(value)}${unit ? ` ${unit}` : ""}`;

export function InfrastructureGeography({
  scope, offices, regions, active, selected, route, onChoose, resetKey, rasterFallback, rasterError, onAnalytics, asOf,
}: {
  scope: MapScope;
  offices: GeographicOffice[];
  regions: string[];
  active: string;
  selected: string[];
  route?: [number, number][];
  onChoose: (id: string) => void;
  resetKey: number;
  rasterFallback?: ReactNode;
  rasterError?: string | null;
  onAnalytics: () => void;
  asOf?: string;
}) {
  const [layer, setLayer] = useState<Layer>("offices");
  const [resource, setResource] = useState("electricity");
  const [riskMin, setRiskMin] = useState("");
  const [showOffices, setShowOffices] = useState(true);
  const [showRoute, setShowRoute] = useState(true);
  const [failure, setFailure] = useState("");
  const [coverageError, setCoverageError] = useState("");
  const [renderMode, setRenderMode] = useState<"vector" | "raster">("vector");
  const [mapAttempt, setMapAttempt] = useState(0);
  const [queryAttempt, setQueryAttempt] = useState(0);
  const [response, setResponse] = useState<{ key: string; metrics?: Metrics; error?: string }>();
  const query = new URLSearchParams({ mode: scope, layer, resource });
  if (scope === "archive" && asOf) query.set("as_of", asOf);
  for (const region of regions) query.append("region", region);
  const key = query.toString();
  const metrics = response?.key === key ? response.metrics : undefined;
  const error = response?.key === key ? response.error : undefined;
  useEffect(() => {
    if (layer === "offices") return;
    const request = new AbortController();
    void fetch(`/api/map/layers?${key}`, { signal: request.signal })
      .then(async (result) => {
        const data = await result.json().catch(() => null);
        if (!result.ok || !data) throw new Error(data?.error || "Сервис карты не вернул данные слоя.");
        if (!request.signal.aborted) setResponse({ key, metrics: data });
      })
      .catch((cause) => {
        if (!request.signal.aborted) setResponse({ key, error: (cause as Error).message });
      });
    return () => request.abort();
  }, [key, layer, queryAttempt]);

  const points = useMemo(() => {
    if (layer === "offices" || layer === "crews") return offices;
    const values = metrics?.values ?? {};
    const measured = offices.flatMap(({ id }) => values[id] == null ? [] : [values[id] as number]);
    const minimum = layer === "weather" && measured.length ? Math.min(...measured) : 0;
    const maximum = layer === "risk" ? 100 : layer === "weather" && measured.length ? Math.max(...measured) : Math.max(0, ...measured);
    return offices.flatMap((office) => {
      const value = values[office.id];
      if (layer === "risk" && riskMin && (value == null || value < Number(riskMin))) return [];
      const share = value == null || maximum === minimum ? 0 : (value - minimum) / (maximum - minimum);
      return [{
        ...office,
        color: value == null ? "#738096" : share > 0.66 ? "#c03937" : share > 0.33 ? "#ae5900" : "#166e71",
        value: layer === "losses" && value != null && maximum ? value / maximum : undefined,
        detail: metrics ? `${layers[layer]} · ${value == null ? "нет данных" : displayValue(value, metrics.unit)}` : undefined,
      }];
    });
  }, [layer, metrics, offices, riskMin]);
  const overlays = useMemo(() => layer === "crews" && metrics ? [{
    id: "crews" as const,
    points: metrics.crews.map((crew) => ({
      ...crew,
      detail: "Базовое отделение бригады",
      href: crew.office_id ? `/registry?${new URLSearchParams({ id: crew.office_id })}` : undefined,
    })),
  }] : undefined, [layer, metrics]);

  return <>
    <div className="map-layer-controls" aria-label="Слои географической карты">
      <label className="field">Аналитический слой
        <select aria-label="Аналитический слой" value={layer} onChange={(event) => setLayer(event.target.value as Layer)}>
          {Object.entries(layers).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      {["energy", "overuse", "losses"].includes(layer) && <label className="field">Ресурс
        <select aria-label="Ресурс" value={resource} onChange={(event) => setResource(event.target.value)}>
          <option value="electricity">Электроэнергия</option><option value="heat">Тепло</option>
          <option value="water">Вода</option><option value="gas">Газ</option>
        </select>
      </label>}
      {layer === "risk" && <label className="field">Минимальный риск
        <select aria-label="Минимальный риск" value={riskMin} onChange={(event) => setRiskMin(event.target.value)}>
          <option value="">Любой</option><option value="10">10%</option><option value="25">25%</option><option value="50">50%</option>
        </select>
      </label>}
      <label className="check-label"><input type="checkbox" checked={showOffices} onChange={(event) => setShowOffices(event.target.checked)} />Отделения</label>
      {scope === "registry" && <label className="check-label"><input type="checkbox" checked={showRoute} onChange={(event) => setShowRoute(event.target.checked)} />Дорожный маршрут</label>}
    </div>
    {renderMode === "raster" && rasterFallback ? rasterFallback : !failure && (
        <LoadableGeographicMap
          key={`${resetKey}:${mapAttempt}`}
          offices={points}
          viewportOffices={offices}
          modelCoordinates={scope === "archive"}
          active={active}
          selected={selected}
          route={route}
          showRoute={showRoute}
          showOffices={showOffices}
          showHeat={layer === "losses"}
          overlays={overlays}
          onChoose={onChoose}
          onUnavailable={setFailure}
          onCoverageError={setCoverageError}
          fullscreen={false}
        />
    )}
    {(failure || coverageError) && <div className="notice">
      {(failure || renderMode === "raster") && <p role="status">{failure || coverageError}</p>}
      {rasterError && <p>Резервная подложка недоступна. {rasterError}</p>}
      <div className="map-tools">
        <button type="button" className="button button-subtle" onClick={() => {
          setFailure(""); setCoverageError(""); setRenderMode("vector"); setMapAttempt((value) => value + 1);
        }}>Повторить загрузку локальной карты</button>
        {rasterFallback && renderMode === "vector" && <button className="button button-subtle" type="button" onClick={() => setRenderMode("raster")}>Открыть растровую карту</button>}
        <button type="button" className="button button-subtle" onClick={onAnalytics}>Открыть аналитику сети</button>
      </div>
    </div>}
    {layer !== "offices" && <div className="map-layer-note" aria-live="polite">
      {error ? <>{error} <button type="button" className="button button-subtle"
        onClick={() => { setResponse(undefined); setQueryAttempt((value) => value + 1); }}>Повторить загрузку слоя</button></>
        : !metrics ? "Загрузка данных слоя…"
          : <>{metrics.start && metrics.end_exclusive
            ? `${displayCalendarDate(metrics.start)} — ${displayCalendarDate(metrics.end_exclusive)} (конец не включён) · `
            : metrics.as_of ? `${displayCalendarDate(metrics.as_of)} · ` : ""}
            {layer === "crews" ? `Баз бригад: ${metrics.crews.length}`
              : layer === "risk" && riskMin ? `Точек с риском от ${riskMin}%: ${points.length} из ${offices.length}`
                : `Точек с показателем: ${points.filter(({ id }) => metrics.values[id] != null).length} из ${points.length}`}
            {metrics.note && <p>{metrics.note}</p>}
          </>}
    </div>}
    {layer !== "offices" && layer !== "crews" && layer !== "losses" && <ul className="map-legend" aria-label="Цвета показателей">
      <li><span style={{ color: "#166e71" }}>●</span> Нижняя треть шкалы</li>
      <li><span style={{ color: "#ae5900" }}>●</span> Средняя треть</li>
      <li><span style={{ color: "#c03937" }}>●</span> Верхняя треть</li>
      <li><span style={{ color: "#738096" }}>●</span> Нет данных</li>
    </ul>}
    {layer === "losses" && <ul className="map-legend" aria-label="Плотность финансовых потерь">
      <li><span style={{ color: "#fb963c" }}>●</span> Меньшая плотность потерь</li>
      <li><span style={{ color: "#b72435" }}>●</span> Большая плотность потерь</li>
    </ul>}
    {layer === "crews" && <ul className="map-legend" aria-label="Обозначения бригад">
      <li><span style={{ color: "#7752b6" }}>●</span> База бригады</li>
    </ul>}
  </>;
}
