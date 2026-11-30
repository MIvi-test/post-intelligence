# Пилот рабочего географического слоя

CSV содержит пять публичных почтовых отделений Великого Новгорода. Координаты WGS 84 получены из снимка OpenStreetMap от 30.11.2026. Для главпочтамта используется средняя точка вершин контура здания. Почтовые индексы и адреса сверены с опубликованным списком АО «Почта России». Тип `postal_office` и код региона `RU-NGR` используются в приложении для группировки. Перед эксплуатацией сверяйте состав отделений, режим работы и точки автомобильного подъезда с рабочим реестром. [Список Почты России](https://info.pochta.ru/assets/Spisok_OPS_Posylka_Standart_08_08_24_45a0fa6322.pdf) · [Эталонный справочник](https://info.pochta.ru/support/database/ops)

| Код | Объект OpenStreetMap |
| --- | --- |
| 173000 | [way 88171086](https://www.openstreetmap.org/way/88171086) |
| 173001 | [node 440253779](https://www.openstreetmap.org/node/440253779) |
| 173004 | [node 287826435](https://www.openstreetmap.org/node/287826435) |
| 173007 | [node 3076630006](https://www.openstreetmap.org/node/3076630006) |
| 173015 | [node 440277987](https://www.openstreetmap.org/node/440277987) |

Геоданные © OpenStreetMap contributors, [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Храните эту атрибуцию при использовании выборки или графа. [Лицензия и атрибуция OpenStreetMap](https://www.openstreetmap.org/copyright)

## Граф и запуск

Сохраните снимок один раз. Приведённая выборка покрывает участок города, включающий пять пилотных точек. Для рабочего региона используйте свой снимок OSM в формате `.osm.pbf` и область, достаточно широкую для автомобильных маршрутов. Сохраните исходник и метку версии, чтобы воспроизвести расчёт.

```sh
curl --fail --location -o /tmp/pei-novgorod.osm \
  'https://api.openstreetmap.org/api/0.6/map?bbox=31.255,58.508,31.304,58.536'
infra/prepare-osrm.sh /tmp/pei-novgorod.osm "$PWD/infra/osrm-data" novgorod-2026-11-30/car
export PEI_OSRM_DATA_DIR="$PWD/infra/osrm-data"
export PEI_OSRM_URL=http://osrm:5000
export PEI_OSRM_DATASET=novgorod-2026-11-30/car
docker compose --profile routing up --build -d --wait
```

Контрольная сумма входного файла от 30.11.2026 — `1339b4590539d93f21ade002eb07559103c0017ebbafcb5da5dfc1c4dfc5e00c`. Публичный API выдаёт свежий снимок, поэтому контрольная сумма нового скачивания может отличаться. При новой сборке измените метку графа на фактическую дату снимка. Готовый граф и `manifest.txt` формируются локально. [API OpenStreetMap](https://wiki.openstreetmap.org/wiki/API_v0.6#Retrieving_map_data_by_bounding_box:_GET_/api/0.6/map) · [Подготовка графа OSRM](https://github.com/Project-OSRM/osrm-backend#quick-start)

Войдите администратором и откройте «Импорт географии ОПС» на карте. Скачайте [пилотный CSV](veliky-novgorod.csv), загрузите его и укажите источник `OpenStreetMap · Великий Новгород`, ссылку `https://www.openstreetmap.org/copyright` и дату `2026-11-30`. Проверьте план и подтвердите. Затем выберите точки на дорожной карте. За отображение фона отвечает `PEI_OSM_TILE_URL`. [Настройка подложки](../../docs/integration/COMPOSE.md#дорожная-карта-osrm)

В локальной проверке через Compose выезд через все пять ОПС дал 6,05 км, 11,3 минуты и 183 точки линии OSRM. В Firefox проверены импорт, источники, подложка и построение маршрута.
