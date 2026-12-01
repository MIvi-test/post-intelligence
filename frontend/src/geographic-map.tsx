import { useEffect, useMemo, useRef, useState } from "react";
import {
  AttributionControl, FullscreenControl, LngLatBounds, Map, NavigationControl, Popup, addProtocol,
  setWorkerUrl, type GeoJSONSource, type MapLayerMouseEvent, type StyleSpecification,
} from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-csp-worker.js?url";
import { PMTiles, Protocol, ResolvedValueCache } from "pmtiles";
import "maplibre-gl/dist/maplibre-gl.css";
import "./geographic-map.css";
import { emptyGeometry, geographicStyle, mapDataUrl } from "./geographic-style";

setWorkerUrl(workerUrl);
const protocol = new Protocol();
for (const archive of ["world.pmtiles", "russia.pmtiles", "novgorod.pmtiles"]) {
  // Keep successful responses reusable without caching failed requests across retries.
  protocol.add(new PMTiles(mapDataUrl(archive), new ResolvedValueCache()));
}
addProtocol("pmtiles", protocol.tile);

type Coordinates = [longitude: number, latitude: number];
export type GeographicOffice = {
  id: string;
  name: string;
  lat: number;
  lon: number;
  address_label?: string;
  color?: string;
  detail?: string;
  href?: string;
  value?: number;
};
type GeographicRegion = GeographicOffice & { count: number };
type MapProps = {
  offices: GeographicOffice[];
  regions?: GeographicRegion[];
  viewportOffices?: GeographicOffice[];
  heatPoints?: GeographicOffice[];
  modelCoordinates?: boolean;
  active?: string;
  selected?: string[];
  route?: Coordinates[];
  showRoute?: boolean;
  showOffices?: boolean;
  showHeat?: boolean;
  overlays?: { id: "crews"; points: GeographicOffice[] }[];
  onChoose?: (id: string) => void;
  onUnavailable?: (reason: string) => void;
  onCoverageError?: (reason: string) => void;
  fullscreen?: boolean;
};

const cityCenter: Coordinates = [31.282, 58.523];
const networkCenter: Coordinates = [62, 57];
const noPoints: GeographicOffice[] = [];
const noRegions: GeographicRegion[] = [];
const noSelection: string[] = [];
const color = "#166e71";
const rootTheme = () => document.documentElement.dataset.theme === "dark";
const coordinate = ({ lon, lat }: GeographicOffice): Coordinates => [lon, lat];
const valid = ([lon, lat]: Coordinates) => Number.isFinite(lon) && Number.isFinite(lat) &&
  Math.abs(lon) <= 180 && Math.abs(lat) < 85;
const inCity = ({ lng, lat }: { lng: number; lat: number }) =>
  lng >= 31.211 && lng <= 31.355 && lat >= 58.477 && lat <= 58.597;

function collection<T extends GeographicOffice>(points: T[], properties: (point: T) => GeoJSON.GeoJsonProperties): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: points.filter((point) => valid(coordinate(point))).map((point) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: coordinate(point) },
      properties: properties(point),
    })),
  };
}

function fit(map: Map, positions: Coordinates[], maxZoom: number, modelCoordinates: boolean) {
  if (!positions.length) {
    map.jumpTo(modelCoordinates ? { center: networkCenter, zoom: 3 } : { center: cityCenter, zoom: 12 });
    return;
  }
  const bounds = new LngLatBounds();
  for (const point of positions) bounds.extend(point);
  if (bounds.getWest() === bounds.getEast() && bounds.getSouth() === bounds.getNorth()) {
    map.jumpTo({ center: bounds.getCenter(), zoom: modelCoordinates ? maxZoom : 16 });
  } else {
    map.fitBounds(bounds, { padding: modelCoordinates ? 58 : 45, maxZoom, duration: 0 });
  }
}

function popupContent(point: GeographicOffice) {
  const content = document.createElement("div");
  content.className = "geographic-popup";
  const title = document.createElement("strong");
  title.textContent = point.name;
  content.append(title);
  for (const text of [point.address_label, point.detail]) {
    if (!text) continue;
    const line = document.createElement("p");
    line.textContent = text;
    content.append(line);
  }
  if (point.href?.startsWith("/registry?")) {
    const link = document.createElement("a");
    link.href = point.href;
    link.textContent = "Открыть в реестре";
    content.append(link);
  }
  return content;
}

export function GeographicMap({
  offices, regions = noRegions, viewportOffices = regions.length ? regions : offices, heatPoints = offices, modelCoordinates = false,
  active, selected = noSelection, route, showRoute = true, showOffices = true, showHeat = false,
  overlays, onChoose, onUnavailable, onCoverageError, fullscreen = true,
}: MapProps) {
  const frame = useRef<HTMLDivElement>(null);
  const container = useRef<HTMLDivElement>(null);
  const startsWithModel = useRef(modelCoordinates);
  const mapRef = useRef<Map>();
  const popupRef = useRef<Popup>();
  const clicked = useRef<string>();
  const [ready, setReady] = useState(false);
  const [dark, setDark] = useState(rootTheme);
  const [buildings3d, setBuildings3d] = useState(false);
  const [failure, setFailure] = useState("");
  const [coverageError, setCoverageError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [outside, setOutside] = useState(false);
  const style = useMemo(() => geographicStyle(dark), [dark]);
  const crews = overlays?.find(({ id }) => id === "crews")?.points;
  const officeLookup = useMemo(() => new globalThis.Map(offices.map((point) => [point.id, point])), [offices]);
  const crewLookup = useMemo(() => new globalThis.Map(crews?.map((point) => [point.id, point])), [crews]);
  const focused = active ? officeLookup.get(active) : undefined;
  const focusKey = focused && valid(coordinate(focused)) ? JSON.stringify(coordinate(focused)) : "";
  const current = useRef({ onChoose, onUnavailable, onCoverageError, officeLookup, crewLookup });
  current.current = { onChoose, onUnavailable, onCoverageError, officeLookup, crewLookup };
  const viewKey = JSON.stringify(viewportOffices.map(coordinate).filter(valid));
  const routeKey = JSON.stringify(route?.length && route.length > 1 && route.every(valid) ? route : []);
  const maxFitZoom = modelCoordinates ? regions.length ? 7 : 10 : 15;

  useEffect(() => {
    const theme = new MutationObserver(() => setDark(rootTheme()));
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => theme.disconnect();
  }, []);

  useEffect(() => {
    if (!container.current) return;
    const fail = (message: string) => {
      setFailure(message);
      current.current.onUnavailable?.(message);
    };
    let map: Map;
    try {
      map = new Map({
        container: container.current,
        style: geographicStyle(rootTheme()),
        center: startsWithModel.current ? networkCenter : cityCenter, zoom: startsWithModel.current ? 3 : 12,
        minZoom: 1, maxZoom: 20,
        maxPitch: 0, renderWorldCopies: false, cooperativeGestures: true, attributionControl: false,
        locale: {
          "NavigationControl.ZoomIn": "Приблизить",
          "NavigationControl.ZoomOut": "Отдалить",
          "NavigationControl.ResetBearing": "Ориентировать на север",
          "FullscreenControl.Enter": "Развернуть карту",
          "FullscreenControl.Exit": "Выйти из полноэкранного режима",
          "Popup.Close": "Закрыть карточку",
          "ScrollZoomBlocker.CtrlMessage": "Масштаб карты меняется с Ctrl + колёсико",
        },
      });
    } catch {
      fail("Карта недоступна. Браузер не смог запустить WebGL.");
      return;
    }
    mapRef.current = map;
    map.addControl(new NavigationControl(), "top-right");
    map.addControl(new AttributionControl({ compact: false }), "bottom-right");
    if (fullscreen && frame.current) map.addControl(new FullscreenControl({ container: frame.current }), "top-right");
    map.getCanvas().setAttribute("aria-label", "Интерактивная географическая карта");
    const popup = new Popup({ offset: 14, maxWidth: "18rem" });
    popupRef.current = popup;
    const resize = new ResizeObserver(() => map.resize());
    resize.observe(container.current);
    let loaded = false;
    const timeout = window.setTimeout(() => {
      if (!loaded) fail("Локальная карта не загрузилась за 15 секунд. Проверьте доступность файлов /map-data.");
    }, 15000);
    map.on("load", () => {
      loaded = true;
      window.clearTimeout(timeout);
      setReady(true);
    });
    map.on("error", (event) => {
      const source = "sourceId" in event ? event.sourceId : undefined;
      const detail = event.error?.message ?? "";
      if (source === "world" || detail.includes("/world.pmtiles")) {
        fail("Обзорная подложка недоступна. Проверьте файл world.pmtiles и поддержку HTTP Range.");
      } else if (source === "novgorod" || detail.includes("/novgorod.pmtiles")) {
        const message = "Городские тайлы Новгорода недоступны. Проверьте файл novgorod.pmtiles и поддержку HTTP Range.";
        setCoverageError(message);
        current.current.onCoverageError?.(message);
      } else if (source === "russia" || detail.includes("/russia.pmtiles")) {
        setCoverageError("Региональная подложка недоступна. Показаны обзорные границы и данные отделений.");
      } else if (detail.includes(".pbf")) {
        setCoverageError("Не удалось загрузить локальные подписи карты.");
      }
    });
    map.on("webglcontextlost", () => fail("Карта потеряла доступ к WebGL. Повторите загрузку."));
    const checkCoverage = () => {
      setOutside(map.getZoom() >= 11 && !inCity(map.getCenter()));
    };
    map.on("moveend", checkCoverage);
    const clickable = ["office-clusters", "office-points", "crew-points", "selection", "network-regions", "network-region-name"];
    map.on("mouseenter", clickable, () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", clickable, () => { map.getCanvas().style.cursor = ""; });
    map.on("click", clickable, (event: MapLayerMouseEvent) => {
      const feature = event.features?.find(({ layer }) => layer.id === "selection") ?? event.features?.[0];
      if (!feature || feature.geometry.type !== "Point") return;
      const location = feature.geometry.coordinates as Coordinates;
      const props = feature.properties;
      if (props.cluster_id != null) {
        const source = map.getSource<GeoJSONSource>(feature.source);
        void source?.getClusterExpansionZoom(Number(props.cluster_id)).then((zoom) => {
          if (mapRef.current === map) map.easeTo({ center: location, zoom });
        }).catch(() => undefined);
        return;
      }
      if (feature.source === "network-regions") {
        popup.remove();
        current.current.onChoose?.(props.region_id);
        return;
      }
      const isCrew = feature.layer.id === "crew-points";
      const point = (isCrew ? current.current.crewLookup : current.current.officeLookup).get(props.office_id);
      if (!point) return;
      if (!isCrew) {
        clicked.current = point.id;
        current.current.onChoose?.(point.id);
      }
      popup.setLngLat(location).setDOMContent(popupContent(point)).addTo(map);
    });
    return () => {
      window.clearTimeout(timeout);
      resize.disconnect();
      popup.remove();
      map.remove();
      mapRef.current = undefined;
      popupRef.current = undefined;
    };
  }, [attempt, fullscreen]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    for (const layer of style.layers) {
      if (!("paint" in layer) || !map.getLayer(layer.id)) continue;
      for (const [property, value] of Object.entries(layer.paint ?? {})) {
        map.setPaintProperty(layer.id, property, value);
      }
    }
  }, [ready, style]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const positions = JSON.parse(routeKey) as Coordinates[];
    if (positions.length || !focusKey) {
      fit(map, positions.length ? positions : JSON.parse(viewKey) as Coordinates[], maxFitZoom, modelCoordinates);
    }
  }, [ready, viewKey, routeKey, focusKey, maxFitZoom, modelCoordinates]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const line = JSON.parse(routeKey) as Coordinates[];
    const geometry: GeoJSON.FeatureCollection = line.length > 1
      ? { type: "FeatureCollection", features: [{ type: "Feature", geometry: { type: "LineString", coordinates: line }, properties: {} }] }
      : emptyGeometry();
    map.getSource<GeoJSONSource>("route")?.setData(geometry);
  }, [ready, routeKey]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    for (const id of ["route-line", "route-casing"]) {
      map.setLayoutProperty(id, "visibility", showRoute ? "visible" : "none");
    }
  }, [ready, showRoute]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const points = showOffices ? offices : noPoints;
    map.getSource<GeoJSONSource>("offices")?.setData(collection(points, (point) => ({
      office_id: point.id, color: point.color ?? color,
    })));
  }, [ready, offices, showOffices]);

  useEffect(() => {
    if (ready) mapRef.current?.getSource<GeoJSONSource>("network-regions")?.setData(collection(regions, (point) => ({
      region_id: point.id, name: point.name, count: point.count, color: point.color ?? color,
    })));
  }, [ready, regions]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    map.getSource<GeoJSONSource>("heat")?.setData(collection(
      showHeat ? heatPoints.filter(({ value }) => Number.isFinite(value) && Number(value) > 0) : noPoints,
      (point) => ({ weight: Math.min(1, Number(point.value)) }),
    ));
    map.setLayoutProperty("loss-heat", "visibility", showHeat ? "visible" : "none");
  }, [ready, heatPoints, showHeat]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const stops = new globalThis.Map(selected.map((id, index) => [id, index + 1]));
    const highlighted = showOffices ? offices.filter(({ id }) => id === active || stops.has(id)) : [];
    map.getSource<GeoJSONSource>("selection")?.setData(collection(highlighted, (point) => ({
      office_id: point.id, color: point.color ?? color, active: point.id === active, order: stops.get(point.id) ?? 0,
    })));
  }, [ready, offices, active, selected, showOffices]);

  useEffect(() => {
    if (ready) mapRef.current?.getSource<GeoJSONSource>("crews")?.setData(collection(crews ?? [], ({ id }) => ({ office_id: id })));
  }, [ready, crews]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const recentClick = clicked.current;
    clicked.current = undefined;
    if (active && recentClick === active) return;
    popupRef.current?.remove();
    if (!focusKey || routeKey !== "[]") return;
    const zoom = modelCoordinates ? Math.min(11, Math.max(map.getZoom(), 9)) : Math.max(map.getZoom(), 16);
    map.jumpTo({ center: JSON.parse(focusKey) as Coordinates, zoom });
  }, [ready, active, focusKey, routeKey, modelCoordinates]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const enabled = buildings3d && !modelCoordinates;
    map.setMaxPitch(enabled ? 60 : 0);
    map.setPitch(enabled ? 48 : 0);
    map.setLayoutProperty("buildings-3d", "visibility", enabled ? "visible" : "none");
  }, [ready, buildings3d, modelCoordinates]);

  return <div ref={frame} className="geographic-map-frame">
    <div ref={container} className="geographic-map" role="region" aria-label="Географическая карта" hidden={Boolean(failure)} />
    {ready && !failure && !modelCoordinates && <div className="geographic-tools">
      <button type="button" className="button button-subtle" aria-pressed={buildings3d}
        onClick={() => {
          const map = mapRef.current;
          if (!buildings3d && map && map.getZoom() < 15) {
            const center = map.getCenter();
            map.jumpTo({ center: inCity(center) ? center : cityCenter, zoom: 16 });
          }
          setBuildings3d((value) => !value);
        }}>Объёмные здания</button>
    </div>}
    {failure ? <div className="geographic-status" role="status">
      <p>{failure}</p>
      {!onUnavailable && <button className="button button-subtle" type="button" onClick={() => {
        setReady(false);
        setFailure("");
        setCoverageError("");
        setAttempt((value) => value + 1);
      }}>Повторить загрузку</button>}
      {!onUnavailable && offices.length > 0 && <details>
        <summary>Список точек карты</summary>
        <ul>{offices.map((point) => <li key={point.id}>
          {point.name} · {point.address_label || `${point.lat}, ${point.lon}`}
        </li>)}</ul>
      </details>}
    </div> : <p className="geographic-status" role="status">
      {coverageError || (outside ? "Подробные улицы и здания доступны в пределах Великого Новгорода." : "")}
    </p>}
  </div>;
}
