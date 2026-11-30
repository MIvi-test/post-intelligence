import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from "react";

type Location = {
  id: string;
  name: string;
  lat: number | null;
  lon: number | null;
};
type Positioned = Location & { lat: number; lon: number };
type Coordinates = [number, number];
type HeatPoint = { position: Coordinates; weight: number };
export type MapMarker = { tone: number; label: string };

export const mapColorTokens = [
  "--map-good",
  "--map-warn",
  "--map-bad",
  "--map-empty",
];
const symbols = ["●", "▲", "!", "?"];

export function MapLegend({ labels }: { labels: (string | null)[] }) {
  return (
    <ul className="map-legend" aria-label="Условные обозначения">
      {labels.map(
        (label, index) =>
          label && (
            <li className="map-key" key={label}>
              <span
                className="map-swatch"
                style={{ "--marker": `var(${mapColorTokens[index]})` } as CSSProperties}
                aria-hidden="true"
              >
                {symbols[index]}
              </span>
              {label}
            </li>
          ),
      )}
    </ul>
  );
}

const maxZoom = 4;

export function useAnalyticViewport() {
  const ref = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const anchor = useRef<{ x: number; y: number; left: number; top: number }>();
  const changeZoom = (value: number, x?: number, y?: number) => {
    const viewport = ref.current;
    const next = Math.max(1, Math.min(maxZoom, value));
    if (!viewport || next === zoom) return;
    const left = x ?? viewport.clientWidth / 2;
    const top = y ?? viewport.clientHeight / 2;
    anchor.current = {
      x: (viewport.scrollLeft + left) / zoom,
      y: (viewport.scrollTop + top) / zoom,
      left,
      top,
    };
    setZoom(next);
  };
  useLayoutEffect(() => {
    const point = anchor.current;
    if (!point) return;
    ref.current?.scrollTo(point.x * zoom - point.left, point.y * zoom - point.top);
    anchor.current = undefined;
  }, [zoom]);
  return { ref, zoom, changeZoom };
}

export function AnalyticViewport({ viewport, children }: {
  viewport: ReturnType<typeof useAnalyticViewport>;
  children: ReactNode;
}) {
  const { ref, zoom, changeZoom } = viewport;
  const pointer = useRef<{ id: number; x: number; y: number; left: number; top: number }>();
  const dragging = useRef(false);
  const [isDragging, setIsDragging] = useState(false);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const wheel = (event: WheelEvent) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      const bounds = element.getBoundingClientRect();
      changeZoom(zoom + (event.deltaY < 0 ? 0.5 : -0.5), event.clientX - bounds.left, event.clientY - bounds.top);
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, [ref, zoom, changeZoom]);

  const endDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (pointer.current?.id !== event.pointerId) return;
    pointer.current = undefined;
    setIsDragging(false);
  };

  return <div
    className="analytic-viewport"
    data-zoomed={zoom > 1}
    data-dragging={isDragging}
    ref={ref}
    tabIndex={0}
    role="region"
    aria-label="Схема сети. При увеличении перемещайтесь перетаскиванием или клавишами со стрелками."
    onPointerDown={(event) => {
      if (event.button !== 0 || !event.isPrimary) return;
      dragging.current = false;
      if (zoom === 1) return;
      pointer.current = {
        id: event.pointerId, x: event.clientX, y: event.clientY,
        left: event.currentTarget.scrollLeft, top: event.currentTarget.scrollTop,
      };
    }}
    onPointerMove={(event) => {
      const start = pointer.current;
      if (start?.id !== event.pointerId) return;
      const x = event.clientX - start.x, y = event.clientY - start.y;
      if (!dragging.current) {
        if (Math.hypot(x, y) < 6) return;
        dragging.current = true;
        setIsDragging(true);
        event.currentTarget.setPointerCapture(event.pointerId);
      }
      event.currentTarget.scrollTo(start.left - x, start.top - y);
    }}
    onPointerLeave={(event) => { if (!dragging.current) endDrag(event); }}
    onPointerUp={endDrag}
    onPointerCancel={endDrag}
    onClickCapture={(event) => {
      if (!dragging.current || event.detail === 0) return;
      event.preventDefault();
      event.stopPropagation();
      dragging.current = false;
    }}
    onKeyDown={(event) => {
      if (event.key !== "+" && event.key !== "-" && event.key !== "=") return;
      event.preventDefault();
      changeZoom(zoom + (event.key === "-" ? -0.5 : 0.5));
    }}
  >
    <div style={{ width: `${zoom * 100}%`, height: `${zoom * 100}%` }}>{children}</div>
  </div>;
}

function hasCoordinates(point: Location): point is Positioned {
  return Number.isFinite(point.lat) && Number.isFinite(point.lon);
}

function HeatRaster({ points }: { points: HeatPoint[] }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const width = 144;
  const height = 88;
  useEffect(() => {
    const context = canvas.current?.getContext("2d");
    if (!context) return;
    context.clearRect(0, 0, width, height);
    const radius = 0.17;
    const field = new Float32Array(width * height);
    for (const {
      position: [originX, originY],
      weight,
    } of points) {
      const minX = Math.max(0, Math.floor((originX - radius) * width));
      const maxX = Math.min(width - 1, Math.ceil((originX + radius) * width));
      const minY = Math.max(0, Math.floor((originY - radius) * height));
      const maxY = Math.min(height - 1, Math.ceil((originY + radius) * height));
      for (let y = minY; y <= maxY; y++) {
        for (let x = minX; x <= maxX; x++) {
          const distance =
            ((x / width - originX) ** 2 + (y / height - originY) ** 2) /
            radius ** 2;
          if (distance < 1)
            field[y * width + x] += weight * (1 - distance) ** 2;
        }
      }
    }
    const peak = field.reduce((maximum, value) => Math.max(maximum, value), 0);
    if (!peak) return;
    const image = context.createImageData(width, height);
    field.forEach((value, index) => {
      const intensity = value / peak;
      image.data.set(
        [245, 180 * (1 - intensity), 32, 190 * Math.sqrt(intensity)],
        index * 4,
      );
    });
    context.putImageData(image, 0, 0);
  }, [points]);
  return (
    <canvas
      ref={canvas}
      className="map-heat-field"
      width={width}
      height={height}
      aria-hidden="true"
    />
  );
}

export function AnalyticMap<T extends Location>({
  items,
  heat = [],
  active,
  selected = [],
  marker,
  onChoose,
  showHeat,
}: {
  items: T[];
  heat?: (Location & { weight: number })[];
  active?: string;
  selected?: string[];
  marker: (item: T) => MapMarker;
  onChoose: (item: T) => void;
  showHeat: boolean;
}) {
  const valid = items.filter((point): point is T & Positioned =>
    hasCoordinates(point),
  );
  const heatPoints = heat.filter(
    (point): point is Positioned & { weight: number } => hasCoordinates(point),
  );
  if (!valid.length && !heatPoints.length) {
    return (
      <p className="map-note">
        Координат на этой схеме нет. Объекты доступны в таблице.
      </p>
    );
  }

  const extent = [...valid, ...heatPoints];
  const minLat = Math.min(...extent.map((point) => point.lat));
  const maxLat = Math.max(...extent.map((point) => point.lat));
  const minLon = Math.min(...extent.map((point) => point.lon));
  const maxLon = Math.max(...extent.map((point) => point.lon));
  function project(item: Positioned): Coordinates {
    return [
      0.1 +
        (maxLon === minLon ? 0.5 : (item.lon - minLon) / (maxLon - minLon)) *
          0.8,
      0.1 +
        (maxLat === minLat ? 0.5 : (maxLat - item.lat) / (maxLat - minLat)) *
          0.8,
    ];
  }

  return (
    <div
      className="map-canvas"
      role="group"
      aria-label={
        showHeat ? "Плотность перерасхода на схеме" : "Схема объектов"
      }
    >
      {showHeat && (
        <HeatRaster
          points={heatPoints
            .filter((point) => point.weight > 0)
            .map((point) => ({
              position: project(point),
              weight: point.weight,
            }))}
        />
      )}
      {valid.map((item) => {
        const { tone, label } = marker(item);
        const [x, y] = project(item);
        const style = {
          left: `${x * 100}%`,
          top: `${y * 100}%`,
          "--marker": `var(${mapColorTokens[tone]})`,
        } as CSSProperties;
        return (
          <button
            key={item.id}
            type="button"
            style={style}
            title={label}
            aria-label={label}
            aria-pressed={item.id === active || selected.includes(item.id)}
            className={
              active === item.id || selected.includes(item.id) ? "map-marker is-selected" : "map-marker"
            }
            onClick={() => onChoose(item)}
          >
            <span aria-hidden="true">{symbols[tone]}</span>
            {valid.length <= 20 && (
              <span className="map-marker-tag" aria-hidden="true">
                {item.id.split("-").at(-1)}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
