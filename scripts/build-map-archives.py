import argparse
import base64
import collections
import gzip
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write
from shapely import box, make_valid
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.ops import polygonize, unary_union


CITY_BOUNDS = (31.211, 58.477, 31.355, 58.597)
WORLD_BOUNDS = (-180, -85.0511287, 180, 85.0511287)
CITY_LAYER_ZOOM = {
    "road": 8, "building": 13, "water": 8, "waterway": 10,
    "landuse": 10, "railway": 9, "place": 9, "poi": 13, "boundary": 8,
}
MAJOR_ROADS = {
    "motorway", "trunk", "primary", "secondary",
    "motorway_link", "trunk_link", "primary_link", "secondary_link",
}


def tags_for(element):
    return {tag.get("k"): tag.get("v") for tag in element.findall("tag")}


def load_osm(input_path):
    nodes, ways, relations = {}, {}, {}
    paths = sorted(input_path.glob("grid-*.osm"))
    if len(paths) != 20:
        raise ValueError(f"Expected 20 OSM extracts, got {len(paths)}")
    for path in paths:
        root = ET.parse(path).getroot()
        for node in root.findall("node"):
            nodes[node.get("id")] = (
                float(node.get("lon")), float(node.get("lat")), tags_for(node),
            )
        for way in root.findall("way"):
            ways[way.get("id")] = (
                [nd.get("ref") for nd in way.findall("nd")], tags_for(way),
            )
        for relation in root.findall("relation"):
            relations[relation.get("id")] = (
                [member.attrib for member in relation.findall("member")], tags_for(relation),
            )
    return nodes, ways, relations


def feature(geometry, props):
    return {"type": "Feature", "geometry": mapping(geometry), "properties": props}


def distance(value):
    match = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*m?\s*", value or "")
    return float(match[1].replace(",", ".")) if match else None


def height_props(tags):
    height = distance(tags.get("height"))
    levels = distance(tags.get("building:levels"))
    min_height = distance(tags.get("min_height"))
    min_level = distance(tags.get("building:min_level"))
    if height is None and not levels:
        return {}
    height_m = height if height is not None else levels * 3
    min_height_m = min_height if min_height is not None else (min_level or 0) * 3
    return {
        "height": height_m,
        "min_height": min(min_height_m, height_m),
        "height_source": "height" if height is not None else "building:levels",
    }


def poi_class(tags):
    return next((tags[key] for key in ("amenity", "shop", "tourism", "historic") if key in tags), None)


def area_class(tags):
    natural = tags.get("natural")
    if natural in ("water", "bay", "wetland") or tags.get("waterway") == "riverbank":
        return "water", tags.get("water", natural or "riverbank")
    if tags.get("building") not in (None, "no") or tags.get("building:part") not in (None, "no"):
        return "building", tags.get("building", tags.get("building:part"))
    if tags.get("landuse") in ("reservoir", "basin"):
        return "water", tags["landuse"]
    if tags.get("landuse") or tags.get("leisure") or natural in ("wood", "scrub", "grassland"):
        return "landuse", tags.get("landuse", tags.get("leisure", natural))
    return None


def city_layers(input_path):
    nodes, ways, relations = load_osm(input_path)
    layers = collections.defaultdict(list)
    coverage = box(*CITY_BOUNDS)

    def add(layer, classification, shape, tags, **properties):
        if shape.is_empty:
            return
        clipped = shape.intersection(coverage)
        for part in clipped.geoms if clipped.geom_type == "GeometryCollection" else [clipped]:
            if part.is_empty or part.geom_type.removeprefix("Multi") != shape.geom_type.removeprefix("Multi"):
                continue
            props = {"class": classification, **properties}
            name = tags.get("name:ru", tags.get("name"))
            if name:
                props["name"] = name
            layers[layer].append(feature(part, props))

    def way_line(way_id):
        refs, _ = ways.get(way_id, ([], {}))
        coords = [nodes[ref][:2] for ref in refs if ref in nodes]
        if len(coords) >= 2 and len(coords) == len(refs):
            return LineString(coords)
        return None

    def add_area(shape, tags):
        classified = area_class(tags)
        if classified:
            layer, classification = classified
            props = height_props(tags) if layer == "building" else {}
            add(layer, classification, shape, tags, **props)
        classification = poi_class(tags)
        if classification and (tags.get("name") or tags.get("name:ru")):
            add("poi", classification, shape.representative_point(), tags)

    relation_area_members = set()
    for members, tags in relations.values():
        members_with_lines = [
            (member, line)
            for member in members if member["type"] == "way"
            if (line := way_line(member["ref"])) is not None
        ]
        if tags.get("boundary") == "administrative":
            admin_level = tags.get("admin_level", "")
            for _, line in members_with_lines:
                add("boundary", "administrative", line, tags,
                    admin_level=int(admin_level) if admin_level.isdigit() else 0)
        if tags.get("type") != "multipolygon" or not (area_class(tags) or poi_class(tags)):
            continue
        outer = [
            line for member, line in members_with_lines
            if member["role"] in ("outer", "")
        ]
        inner = [
            line for member, line in members_with_lines if member["role"] == "inner"
        ]
        exterior = unary_union(list(polygonize(outer)))
        if not exterior.is_empty:
            shape = exterior.difference(unary_union(list(polygonize(inner))))
            add_area(shape, tags)
            relation_area_members.update(
                member["ref"] for member, _ in members_with_lines
                if area_class(ways[member["ref"]][1]) == area_class(tags)
            )

    for way_id, (_, tags) in ways.items():
        classification = area_class(tags)
        if not (
            classification or poi_class(tags) or tags.get("highway") or
            tags.get("railway") or tags.get("waterway")
        ):
            continue
        line = way_line(way_id)
        if line is None:
            continue
        if tags.get("highway") and tags.get("area") != "yes":
            road = tags["highway"]
            minzoom = 8 if road in MAJOR_ROADS else 11
            if road in ("footway", "path", "steps", "service", "cycleway", "track", "pedestrian"):
                minzoom = 13
            add("road", road, line, tags, minzoom=minzoom)
        if tags.get("railway") in ("rail", "narrow_gauge", "light_rail", "tram"):
            add("railway", tags["railway"], line, tags)
        if tags.get("waterway") in ("river", "stream", "canal", "drain", "ditch"):
            add("waterway", tags["waterway"], line, tags)
        if line.is_ring and len(line.coords) >= 4 and way_id not in relation_area_members:
            polygon = make_valid(Polygon(line))
            if polygon.geom_type == "GeometryCollection":
                polygon = unary_union([part for part in polygon.geoms if part.geom_type in ("Polygon", "MultiPolygon")])
            add_area(polygon, tags)

    for lon, lat, tags in nodes.values():
        name = tags.get("name:ru", tags.get("name"))
        if not name:
            continue
        if tags.get("place"):
            add("place", tags["place"], Point(lon, lat), tags)
        classification = poi_class(tags)
        if classification:
            add("poi", classification, Point(lon, lat), tags)
    return layers


def world_layers(path):
    countries = json.loads(path.read_text(encoding="utf-8"))["features"]
    for country in countries:
        names = country["properties"]
        country["properties"] = {"name": names["NAME"], "name_ru": names["NAME_RU"]}
    return {"country": countries}


def archive(name, layers, minzooms, maxzoom, bounds, attribution, args):
    source = {
        layer: {"type": "FeatureCollection", "features": features}
        for layer, features in sorted(layers.items())
    }
    source_path = args.input / f"{name}.geojson-build.json"
    source_path.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    fields = {}
    for layer, features in source.items():
        fields[layer] = {
            field: "Number" if isinstance(value, (int, float)) else "String"
            for item in features["features"]
            for field, value in item["properties"].items()
            if field != "minzoom"
        }
    command = [
        "node", str(args.input / "build-map-mvt.mjs"), str(source_path),
        json.dumps(minzooms), str(maxzoom),
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        tiles = []
        for row in process.stdout:
            z, x, y, encoded = row.split()
            tiles.append((zxy_to_tileid(int(z), int(x), int(y)), base64.b64decode(encoded)))
        if process.wait():
            raise RuntimeError(f"MVT encoder exited with code {process.returncode}")

    metadata = {
        "name": name,
        "attribution": attribution,
        "vector_layers": [
            {"id": layer, "fields": fields[layer], "minzoom": minzooms[layer], "maxzoom": maxzoom}
            for layer in source
        ],
    }
    header = {
        "tile_compression": Compression.GZIP,
        "tile_type": TileType.MVT,
        "center_zoom": 2 if name == "world" else 12,
        **{f"{edge}_e7": round(coord * 10_000_000) for edge, coord in zip(
            ("min_lon", "min_lat", "max_lon", "max_lat"), bounds, strict=True
        )},
    }
    with write(args.output / f"{name}.pmtiles") as writer:
        for tile_id, tile in sorted(tiles):
            writer.write_tile(tile_id, gzip.compress(tile, mtime=0))
        writer.finalize(header, metadata)
    print(f"{name}: {len(tiles)} tiles, features by layer: " +
          ", ".join(f"{layer}={len(items)}" for layer, items in layers.items()))


def main():
    parser = argparse.ArgumentParser(description="Build local world and Novgorod vector archives")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    archive("world", world_layers(args.input / "world.geojson"), {"country": 0}, 6,
            WORLD_BOUNDS, "Natural Earth", args)
    archive("novgorod", city_layers(args.input), CITY_LAYER_ZOOM, 15, CITY_BOUNDS,
            '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>', args)


if __name__ == "__main__":
    main()
