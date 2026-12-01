import type { ExpressionSpecification, LayerSpecification, StyleSpecification } from "maplibre-gl";

const osm = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>';
export const mapDataUrl = (path: string) => new URL(`/map-data/${path}`, location.origin).href;
const name: ExpressionSpecification = ["coalesce", ["get", "name_ru"], ["get", "name"], ""];

export function geographicStyle(dark: boolean): StyleSpecification {
  const land = dark ? "#252f3a" : "#f4f0e7";
  const water = dark ? "#182b3d" : "#bcddec";
  const green = dark ? "#263e39" : "#dce9d0";
  const border = dark ? "#71808f" : "#969d9e";
  const ink = dark ? "#e5ebf1" : "#33404a";
  const halo = dark ? "#26323d" : "#fcf9f2";
  const road = dark ? "#778291" : "#fffdfa";
  const arterial = dark ? "#af9478" : "#f1c895";
  const buildings = dark ? "#4c5265" : "#d6c6b7";
  const route = dark ? "#ffc66d" : "#af4800";
  const labels = { "text-color": ink, "text-halo-color": halo, "text-halo-width": 1.25 };
  const font = ["Noto Sans Regular"];
  const city = { source: "novgorod", minzoom: 8 } as const;
  const major = ["motorway", "trunk", "primary", "secondary", "tertiary"];
  const paths = ["footway", "path", "steps", "cycleway", "track", "bridleway"];
  const layers: LayerSpecification[] = [
    { id: "ocean", type: "background", paint: { "background-color": water } },
    { id: "land", type: "fill", source: "world", "source-layer": "country", paint: { "fill-color": land } },
    { id: "countries", type: "line", source: "world", "source-layer": "country", paint: { "line-color": border, "line-width": 0.8 } },
    { id: "landuse", type: "fill", ...city, "source-layer": "landuse", paint: {
      "fill-color": ["match", ["get", "class"],
        ["forest", "wood", "scrub", "park", "garden", "grass", "grassland", "meadow", "recreation_ground", "pitch", "cemetery"], green,
        ["industrial", "railway", "commercial", "retail"], dark ? "#322f40" : "#ebe4ec",
        dark ? "#2b3441" : "#ece7dc"],
      "fill-opacity": 0.78,
    } },
    { id: "water", type: "fill", ...city, "source-layer": "water", paint: { "fill-color": water } },
    { id: "waterways", type: "line", ...city, "source-layer": "waterway", paint: { "line-color": water, "line-width": ["interpolate", ["linear"], ["zoom"], 10, 0.8, 18, 5] } },
    { id: "city-boundaries", type: "line", ...city, "source-layer": "boundary", paint: { "line-color": border, "line-dasharray": [3, 2], "line-width": 1.3 } },
    { id: "street-casing", type: "line", ...city, "source-layer": "road", layout: { "line-cap": "round", "line-join": "round" },
      filter: ["!", ["in", ["get", "class"], ["literal", paths]]],
      paint: { "line-color": border, "line-opacity": 0.6,
        "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.5, 14, ["match", ["get", "class"], major, 4, 2.4], 19, ["match", ["get", "class"], major, 16, 8]] } },
    { id: "streets", type: "line", ...city, "source-layer": "road", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": ["match", ["get", "class"], major, arterial, paths, border, road],
        "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.3, 14, ["match", ["get", "class"], major, 2.8, paths, 0.6, 1.4], 19, ["match", ["get", "class"], major, 13, paths, 2, 6]] } },
    { id: "railways", type: "line", ...city, "source-layer": "railway", paint: { "line-color": border, "line-dasharray": [3, 2] } },
    { id: "buildings", type: "fill", ...city, minzoom: 13, "source-layer": "building",
      paint: { "fill-color": buildings, "fill-outline-color": border } },
    { id: "buildings-3d", type: "fill-extrusion", ...city, minzoom: 15, "source-layer": "building",
      layout: { visibility: "none" }, filter: [">", ["number", ["get", "height"], 0], 0],
      paint: { "fill-extrusion-color": buildings, "fill-extrusion-height": ["get", "height"],
        "fill-extrusion-base": ["number", ["get", "min_height"], 0], "fill-extrusion-opacity": 0.85 } },
    { id: "country-names", type: "symbol", source: "world", "source-layer": "country", minzoom: 2, maxzoom: 8,
      layout: { "text-field": [...name], "text-font": font, "text-size": 13, "text-max-width": 10 }, paint: labels },
    { id: "street-names", type: "symbol", ...city, minzoom: 13, "source-layer": "road",
      layout: { "symbol-placement": "line", "text-field": [...name], "text-font": font, "text-size": 12 }, paint: labels },
    { id: "places", type: "symbol", ...city, "source-layer": "place",
      layout: { "text-field": [...name], "text-font": font, "text-size": ["interpolate", ["linear"], ["zoom"], 8, 12, 16, 16] }, paint: labels },
    { id: "amenities", type: "symbol", ...city, minzoom: 15, "source-layer": "poi",
      layout: { "text-field": [...name], "text-font": font, "text-size": 11, "text-max-width": 9 }, paint: labels },
    { id: "loss-heat", type: "heatmap", source: "heat", layout: { visibility: "none" },
      paint: { "heatmap-weight": ["get", "weight"], "heatmap-intensity": 1.3,
        "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 3, 16, 16, 44],
        "heatmap-color": ["interpolate", ["linear"], ["heatmap-density"], 0, "rgba(255,209,111,0)", 0.15, "#ffda77", 0.45, "#fb963c", 1, "#b72435"],
        "heatmap-opacity": 0.75 } },
    { id: "route-casing", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-width": 7, "line-color": halo } },
    { id: "route-line", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-width": 4.5, "line-color": route } },
    { id: "office-clusters", type: "circle", source: "offices", filter: ["has", "point_count"],
      paint: { "circle-color": "#166e71", "circle-radius": ["step", ["get", "point_count"], 15, 25, 20, 100, 25],
        "circle-stroke-color": "#fff", "circle-stroke-width": 1.5 } },
    { id: "cluster-count", type: "symbol", source: "offices", filter: ["has", "point_count"],
      layout: { "text-field": ["to-string", ["get", "point_count"]], "text-font": font, "text-size": 12, "text-allow-overlap": true },
      paint: { "text-color": "#fff" } },
    { id: "office-points", type: "circle", source: "offices", filter: ["!", ["has", "point_count"]],
      paint: { "circle-color": ["get", "color"], "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 5, 15, 8],
        "circle-stroke-color": "#fff", "circle-stroke-width": 1.5 } },
    { id: "crew-points", type: "circle", source: "crews",
      paint: { "circle-color": "#7752b6", "circle-radius": 9, "circle-stroke-color": "#fff", "circle-stroke-width": 2 } },
    { id: "selection", type: "circle", source: "selection",
      paint: { "circle-color": ["get", "color"], "circle-radius": 11, "circle-stroke-color": ["case", ["get", "active"], "#fcab44", "#fff"],
        "circle-stroke-width": 2.5 } },
    { id: "stop-order", type: "symbol", source: "selection", filter: [">", ["get", "order"], 0],
      layout: { "text-field": ["to-string", ["get", "order"]], "text-font": font, "text-size": 11, "text-allow-overlap": true },
      paint: { "text-color": "#fff" } },
  ];
  return {
    version: 8,
    glyphs: mapDataUrl("fonts/{fontstack}/{range}.pbf").replaceAll("%7B", "{").replaceAll("%7D", "}"),
    sources: {
      world: { type: "vector", url: `pmtiles://${mapDataUrl("world.pmtiles")}`, attribution: "Natural Earth" },
      novgorod: { type: "vector", url: `pmtiles://${mapDataUrl("novgorod.pmtiles")}`, attribution: osm },
      offices: { type: "geojson", data: emptyGeometry(), cluster: true, clusterRadius: 38, clusterMaxZoom: 15 },
      selection: { type: "geojson", data: emptyGeometry() },
      heat: { type: "geojson", data: emptyGeometry() },
      crews: { type: "geojson", data: emptyGeometry() },
      route: { type: "geojson", data: emptyGeometry() },
    },
    layers,
  };
}

export const emptyGeometry = (): GeoJSON.FeatureCollection => ({ type: "FeatureCollection", features: [] });
