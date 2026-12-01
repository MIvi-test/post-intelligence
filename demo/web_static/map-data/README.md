# Офлайн-подложка карты ОПС

| Файл | Покрытие | Источник |
| --- | --- | --- |
| `world.pmtiles` | Мир, обзорные масштабы z0–6 | Natural Earth 5.1.2, страны Admin 0, 1:110 млн, [общественное достояние](https://www.naturalearthdata.com/about/terms-of-use/) |
| `russia.pmtiles` | Регионы России, z2–8 | Natural Earth 5.1.2, Admin 1, Populated Places, Lakes, Rivers + Lake Centerlines, 1:10 млн, [общественное достояние](https://www.naturalearthdata.com/about/terms-of-use/) |
| `novgorod.pmtiles` | Великий Новгород, z8–15. Границы выборки WGS 84 [31.211, 58.477, 31.355, 58.597], порядок W, S, E, N | Снимки API от 01.12.2026, [© OpenStreetMap contributors, ODbL 1.0](https://www.openstreetmap.org/copyright) |
| `fonts/Noto Sans Regular/*.pbf` | Диапазоны глифов, используемые русскими названиями из архивов | [MapLibre demo tiles](https://github.com/maplibre/demotiles/tree/gh-pages/font), [SIL Open Font License 1.1](fonts/OFL-NotoSans.txt) |

Архивы содержат векторные тайлы MVT v2 в контейнере PMTiles v3. Мир содержит 177 объектов в слое `country` со свойствами `name` и `name_ru`. Слой `country_label` содержит по одной точке подписи на страну с координатами Natural Earth, теми же названиями и числовым `rank` для приоритета подписи. Городские слои — `boundary`, `building`, `landuse`, `place`, `poi`, `railway`, `road`, `water`, `waterway`. У каждого городского объекта есть `class` и, при наличии, `name` с приоритетом `name:ru`. В `boundary` уровням OSM соответствуют числа `admin_level`. Поля зданий `height` и `min_height` измеряются в метрах. Высота определяется по `height` или по `building:levels` с допущением 3 м на этаж. Источник указан в `height_source`. Отсутствие этих данных обозначается отсутствием поля `height`. Улица, здание и другие объекты из разных слоёв могут описывать одно место.

Региональный архив содержит 86 полигонов `region`, 85 точек подписей `region_label`, 585 населённых пунктов `place`, 220 озёр `water` и 187 объектов `waterway`. При наличии источник передаёт `name` и `name_ru`. Для населённых пунктов числовой `rank` отражает приоритет подписи Natural Earth, где меньшее значение имеет больший приоритет. Координаты подписи региона берутся из Natural Earth, а если они вне полигона, используется внутренняя точка. Вода включает объекты, пересекающие полигоны России, целиком, чтобы сохранять непрерывность на границах. Населённые пункты и вода добавляются постепенно в соответствии с округлённым вниз минимальным масштабом Natural Earth.

Внешняя сеть нужна только при сборке данных. За пределами городской выборки доступны региональная и обзорная подложки Natural Earth. Она отображает границы по методике Natural Earth. Артефакты OSM распространяются в составе производной базы на ODbL 1.0. На границе города объекты обрезаны по прямоугольнику, сложные полигоны могут быть неполными, если исходные выгрузки не содержат всех их составляющих.

## Повторное построение

Выполните из корня репозитория в PowerShell. Сборка использует Python 3 и Node.js. Выгрузки OSM при повторном обращении отражают текущее состояние карты. Чтобы пересобрать геометрию снимка 01.12.2026, используйте XML с контрольными суммами из `source-sha256.txt`.

```powershell
$mapInputs = Join-Path (Get-Location) '.map-build'
New-Item -ItemType Directory -Force $mapInputs | Out-Null
$worldSource = 'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_110m_admin_0_countries.geojson'
curl.exe -fSL $worldSource -o "$mapInputs/world.geojson"
$naturalEarthSource = 'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson'
$regionalDatasets = @('admin_1_states_provinces', 'populated_places', 'lakes', 'rivers_lake_centerlines')
foreach ($dataset in $regionalDatasets) {
    $filename = "ne_10m_${dataset}.geojson"
    curl.exe -fSL "$naturalEarthSource/$filename" -o "$mapInputs/$filename"
}

for ($x = 0; $x -lt 4; $x++) {
    for ($y = 0; $y -lt 5; $y++) {
        $west = 31.211 + $x * 0.036
        $south = 58.477 + $y * 0.024
        $bounds = @($west, $south, ($west + 0.036), ($south + 0.024))
        $bbox = ($bounds | ForEach-Object {
            $_.ToString('F3', [System.Globalization.CultureInfo]::InvariantCulture)
        }) -join ','
        curl.exe -fSL "https://api.openstreetmap.org/api/0.6/map?bbox=$bbox" -o "$mapInputs/grid-$x-$y.osm"
    }
}

python -m pip install --target "$mapInputs/python" pmtiles==3.7.0 shapely==2.2.0
npm install --prefix $mapInputs geojson-vt@4.0.2 vt-pbf@3.1.3
Copy-Item scripts/build-map-mvt.mjs $mapInputs
$env:PYTHONPATH = "$mapInputs/python"
python scripts/build-map-archives.py $mapInputs demo/web_static/map-data
```

Чтобы собрать только региональную подложку, загрузите четыре набора `ne_10m_*.geojson`, установите зависимости сборки и добавьте аргумент `--archive russia`. Для обзорной и городской подложек доступны аргументы `--archive world` и `--archive novgorod`.
