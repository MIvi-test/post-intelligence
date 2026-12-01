# Автомобильный граф Великого Новгорода

Граф OSRM 6.0.0 использует профиль `car` и алгоритм MLD. Границы выборки `31.220,58.495,31.340,58.600` охватывают 19 отделений из двух [CSV реестра](../dataset/geography/README.md) и дороги между ними. Для маршрутов за пределами выборки нужен более широкий региональный снимок. Исходные данные © OpenStreetMap contributors, ODbL 1.0. [Атрибуция OpenStreetMap](https://www.openstreetmap.org/copyright)

Для первой сборки скачайте четыре пересекающихся по границам фрагмента. Большой запрос к этому API может превысить лимит числа точек. Сохраните фрагменты и объединённый XML, чтобы пересобирать тот же граф без сети. При повторном скачивании укажите в метке фактическую дату нового снимка. [OpenStreetMap API](https://wiki.openstreetmap.org/wiki/API_v0.6#Retrieving_map_data_by_bounding_box:_GET_/api/0.6/map)

```sh
set -e
snapshot=$(mktemp -d)
api=https://api.openstreetmap.org/api/0.6/map
curl -fsSLo "$snapshot/sw.osm" "$api?bbox=31.220,58.495,31.277,58.548"
curl -fsSLo "$snapshot/se.osm" "$api?bbox=31.277,58.495,31.340,58.548"
curl -fsSLo "$snapshot/nw.osm" "$api?bbox=31.220,58.548,31.277,58.600"
curl -fsSLo "$snapshot/ne.osm" "$api?bbox=31.277,58.548,31.340,58.600"
python3 infra/merge-osm-xml.py "$snapshot/novgorod-city.osm" \
  "$snapshot/sw.osm" "$snapshot/se.osm" "$snapshot/nw.osm" "$snapshot/ne.osm"

export PEI_OSRM_DATA_DIR="$PWD/infra/osrm-data"
export PEI_OSRM_DATASET="veliky-novgorod-city-$(date +%F)/car"
export PEI_OSRM_URL=http://osrm:5000
sh infra/prepare-osrm.sh "$snapshot/novgorod-city.osm" "$PEI_OSRM_DATA_DIR" "$PEI_OSRM_DATASET"
docker compose --profile routing up --build -d --wait caddy osrm
```

Для подготовки укажите новый каталог графа. `manifest.txt` содержит SHA-256 исходника, версию образа, профиль и метку графа. После подготовки графа и образов маршруты рассчитываются без доступа к OpenStreetMap. Для локального запуска приложения вне Compose укажите адрес доступного OSRM в `PEI_OSRM_URL`. Отображение подложки настраивается отдельно. [Параметры Compose](../docs/integration/COMPOSE.md#дорожная-карта-osrm)

## Контрольная проверка

Снимок от 01.12.2026 объединён из четырёх фрагментов по командам выше. SHA-256 объединённого XML — `f76837d7174958f6a97be1b86bbc2c98f8274cc05b50e89fd8d0796475ad9665`. На локальном OSRM 6.0.0 для 19 отделений получены времена всех 342 направленных пар. Расстояния привязки координат отделений к графу составили 4,0–29,4 м.

На [дорожной карте региона](../docs/simulation/INFRASTRUCTURE_MAP.md) выберите `173009 → 173025 → 173003 → 173014 → 173017 → 173011 → 173013`. Для этого снимка маршрут составил 22,33 км и 36,68 мин, геометрия содержала 518 координат. Первая и последняя точки фиксированы. При запросе с точкой за пределами радиуса привязки граф вернул ошибку, а приложение не сформировало геометрию маршрута. Точка привязки показывает ближайший сегмент автомобильного графа. Проезд к фактическому входу уточняет диспетчер.
