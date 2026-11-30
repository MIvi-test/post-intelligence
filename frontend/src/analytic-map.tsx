import { useEffect, useRef, type CSSProperties } from "react";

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

const colors = [
  "var(--map-good)",
  "var(--map-warn)",
  "var(--map-bad)",
  "var(--map-empty)",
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
                style={{ "--marker": colors[index] } as CSSProperties}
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
  marker,
  onChoose,
  showHeat,
}: {
  items: T[];
  heat?: (Location & { weight: number })[];
  active?: string;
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
          "--marker": colors[tone],
        } as CSSProperties;
        return (
          <button
            key={item.id}
            type="button"
            style={style}
            title={label}
            aria-label={label}
            className={
              active === item.id ? "map-marker is-selected" : "map-marker"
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
