#!/usr/bin/env python3
"""Merge overlapping OSM API XML extracts for a local graph build."""

import argparse
from pathlib import Path
from xml.etree import ElementTree as ET


def merge_osm(sources, output):
    objects = {tag: {} for tag in ("node", "way", "relation")}
    all_bounds = []
    for source in sources:
        root = ET.parse(source).getroot()
        if root.tag != "osm" or root.get("version") != "0.6":
            raise ValueError(f"{source}: expected OSM XML version 0.6")
        for element in root:
            if element.tag == "bounds":
                all_bounds.append(element.attrib)
            elif element.tag in objects:
                group = objects[element.tag]
                ident = int(element.attrib["id"])
                previous = group.get(ident)
                if previous is None or int(previous.attrib["version"]) < int(element.attrib["version"]):
                    group[ident] = element

    merged = ET.Element("osm", {"version": "0.6", "generator": "PEI OSM extract merge"})
    if all_bounds:
        bounds = {}
        for key, select in (("minlon", min), ("minlat", min), ("maxlon", max), ("maxlat", max)):
            bounds[key] = select((item[key] for item in all_bounds), key=float)
        ET.SubElement(merged, "bounds", bounds)
    for group in objects.values():
        merged.extend(element for _, element in sorted(group.items()))
    with output.open("xb") as stream:
        ET.ElementTree(merged).write(stream, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", type=Path, nargs="+")
    args = parser.parse_args()
    merge_osm(args.sources, args.output)
