import { readFileSync } from 'node:fs';
import geojsonvt from 'geojson-vt';
import vtpbf from 'vt-pbf';

const [path, zooms, max] = process.argv.slice(2);
const source = JSON.parse(readFileSync(path, 'utf8'));
const minzooms = JSON.parse(zooms);
const maxZoom = Number(max);
const tilesByKey = new Map();

for (const [layer, collection] of Object.entries(source)) {
  const index = geojsonvt(collection, {
    maxZoom,
    indexMaxZoom: maxZoom,
    indexMaxPoints: 0,
    tolerance: 3,
    buffer: 64,
  });

  for (const { z, x, y } of index.tileCoords) {
    if (z < minzooms[layer]) continue;
    const tile = index.getTile(z, x, y);
    const features = tile.features
      .filter(({ tags }) => (tags.minzoom ?? 0) <= z)
      .map(({ tags: { minzoom, ...tags }, ...shape }) => ({ ...shape, tags }));
    if (!features.length) continue;
    const key = `${z} ${x} ${y}`;
    const layers = tilesByKey.get(key) ?? {};
    layers[layer] = { features };
    tilesByKey.set(key, layers);
  }
}

for (const [key, layers] of tilesByKey) {
  const tile = vtpbf.fromGeojsonVt(layers, { version: 2, extent: 4096 });
  process.stdout.write(`${key} ${Buffer.from(tile).toString('base64')}\n`);
}
