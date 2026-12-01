# Запуск с PostgreSQL и Caddy

## Локальный запуск

Из корня репозитория выполните:

```sh
docker compose up --build -d --wait
curl --fail http://localhost:8080/healthz
```

При первом запуске `dataset-init` проверяет демонстрационный архив v1 и загружает
его в отдельную схему PostgreSQL `pei_stage_v1`. Веб-приложение запускается после
успешной загрузки и читает релиз из PostgreSQL. Повтор той же партии сохраняет
существующий релиз. Ход загрузки виден через `docker compose logs dataset-init`.
Существующие рабочие записи в схеме приложения не меняются.

Для отдельного стенда с выпущенным архивом v2 используйте отдельные схемы и путь к ZIP на хосте (файл должен быть доступен для чтения пользователю контейнера):

```sh
export PEI_ARCHIVE_HOST_FILE="$PWD/dataset/pei-demo-2026q3-v2.zip"
export PEI_ARCHIVE_DB_SCHEMA=pei_stage_v2
export PEI_ARCHIVE_DATASET_ID=pei-demo-2026q3-v2
export PEI_DB_SCHEMA=pei_demo_v2
docker compose up --build -d --wait
curl --fail http://localhost:8080/healthz
docker compose logs dataset-init
```

Загрузчик сначала выполняет структурную проверку v2, затем аудит контрольных сумм, идентификаторов и известных ссылок. Проверка структуры не подтверждает физическую или финансовую корректность данных. Рабочая схема привязана к идентификатору набора; существующие записи и учётные записи не перезаписываются. Для нового набора нужна отдельная схема. Демо-роли получают область доступа по одному из отделений архива. Учебный архивный маршрут с фиксированными идентификаторами доступен только для v1.
[Как воспроизвести сверку](../data-audit.md#сверка-репозитория-postgresql-с-v1)

Compose использует установленную на хосте модель Qwen из `~/.ollama/models`; каталог должен существовать и быть доступен для чтения контейнеру. Путь можно изменить через `PEI_OLLAMA_MODELS_DIR`. Если модель недоступна, веб-приложение даёт ответы по данным. Состояние Ollama видно через `docker compose logs ollama`. [Настройки помощника](COPILOT.md#режимы-ответа)

Откройте `http://localhost:8080`. В режиме Compose созданы пять демонстрационных учётных записей. Пароль `pei-demo-only`, роли перечислены в [руководстве по доступу](ACCESS.md). `docker compose down` сохраняет данные в именованном томе. При повторном запуске схема и демонстрационные записи проверяются без перезаписи пользовательских данных.

Сборка веб-образа запускает `npm ci` для React и TypeScript и `uv sync --locked` для FastAPI и расчётных библиотек. При прямом запуске с PostgreSQL соберите интерфейс через Node.js 24 и укажите `PEI_DATABASE_URL`. Роли подключения нужно право создавать схемы в выбранной базе.

```sh
export PEI_DATABASE_URL='postgresql://USER:PASSWORD@localhost:5432/pei'
npm ci --prefix frontend
npm run build --prefix frontend
uv sync --locked
uv run --locked python -B -m demo.http_api --demo-users --db-schema pei_demo
```

## Роли, сети и данные

- У PostgreSQL, веб-приложения и Caddy сброшены все Linux capabilities. Все три процесса запускаются без root с `no-new-privileges` и корневой ФС только для чтения. Для сокета PostgreSQL и временных файлов веб-приложения выделены отдельные `tmpfs`. Для хранения нужны тома PostgreSQL и Caddy. Стек использует собственное сетевое пространство Caddy для открытия портов 80 и 443 без capabilities.
- Веб-приложение и PostgreSQL не публикуют порты на хосте. Caddy подключён только к входной сети и внутренней сети приложения. Веб-приложение подключено к сети приложения, отдельной сети базы и исходящей сети для внешней Ollama. Административный API Caddy отключён.
- На новом томе PostgreSQL создаются две роли. Bootstrap-роль находится в окружении контейнера базы. Веб-приложение использует отдельную роль без `SUPERUSER`, `CREATEDB`, `CREATEROLE`, `REPLICATION` и `BYPASSRLS`. Ей нужны `CONNECT` и `CREATE` в одной базе для рабочей и временных схем. Проверка готовности базы подключается именно как эта роль. Веб-проверка проверяет рабочее соединение приложения. [Порядок запуска и health checks в Compose](https://docs.docker.com/compose/how-tos/startup-order/)
- Реестр, роли, сессии, календарь, учёт, история импорта и история симуляций сохраняются в PostgreSQL. При подтверждении PostgreSQL хранит отдельный неизменяемый снимок партии. Предпросмотры используют временные схемы, которые удаляются при закрытии. Для другого набора используйте отдельную постоянную схему. Ранее сохранённые локальные файлы остаются на месте, и приложение их автоматически не переносит.
- Роли создаются скриптом `infra/postgres-init.sh` только при первом запуске пустого тома. Для уже инициализированного тома смена переменных окружения не меняет пароли и привилегии. Можно оставить прежний том и запустить отдельный Compose-проект со свежим томом. Перенос данных и ролей выполняется отдельно. [Официальный образ PostgreSQL](https://hub.docker.com/_/postgres)
- Для планового перезапуска базы используйте `docker compose restart postgres`. Compose перезапустит также веб-сервис. После аварийного перезапуска базы дождитесь статуса `healthy` у PostgreSQL и выполните `docker compose restart web`, чтобы открыть новые соединения.

## Дорожная карта OSRM

Подготовьте дорожный граф для рабочего региона из снимка OpenStreetMap в формате `.osm.pbf`. В примере исходный файл называется `region.osm.pbf`, каталог создаётся из корня репозитория. Выберите небольшой регион для локальной проверки.

```sh
export PEI_OSRM_DATA_DIR="$PWD/infra/osrm-data"
mkdir -p "$PEI_OSRM_DATA_DIR"
cp region.osm.pbf "$PEI_OSRM_DATA_DIR/network.osm.pbf"
osrm_image=ghcr.io/project-osrm/osrm-backend:v6.0.0
docker run --rm --user "$(id -u):$(id -g)" -v "$PEI_OSRM_DATA_DIR:/data" "$osrm_image" osrm-extract -p /opt/car.lua /data/network.osm.pbf
docker run --rm --user "$(id -u):$(id -g)" -v "$PEI_OSRM_DATA_DIR:/data" "$osrm_image" osrm-partition /data/network.osrm
docker run --rm --user "$(id -u):$(id -g)" -v "$PEI_OSRM_DATA_DIR:/data" "$osrm_image" osrm-customize /data/network.osrm
chmod a+rx "$PEI_OSRM_DATA_DIR"
chmod a+r "$PEI_OSRM_DATA_DIR"/network.osrm.*
export PEI_OSRM_URL=http://osrm:5000
export PEI_OSRM_DATASET='region-YYYY-MM-DD/car'
docker compose --profile routing up --build -d --wait
```

OSRM читает граф из внутреннего контейнера с UID 10003. Каталог монтируется только для чтения, сетевой порт доступен внутри Compose, Linux capabilities сброшены. Значение `PEI_OSRM_DATASET` хранит название снимка, дату и профиль, заданные оператором. Стандартный образ включает обзорный и новгородский PMTiles. Необязательный растровый резерв настраивается через `PEI_OSM_TILE_URL` с маркерами `{z}`, `{x}` и `{y}`. Параметры и условия атрибуции описаны в [руководстве по карте](../simulation/INFRASTRUCTURE_MAP.md). Команды подготовки графа сверены с [руководством OSRM](https://github.com/Project-OSRM/osrm-backend#quick-start).

Граф из локального `.osm` или `.osm.pbf` можно подготовить командой `infra/prepare-osrm.sh ИСХОДНИК НОВЫЙ_КАТАЛОГ МЕТКА`. Скрипт проверяет запуск под UID 10003 и записывает SHA-256 исходника, версию образа и профиль в `manifest.txt`. [Пилот с реальными ОПС](../../dataset/geography/README.md)

## Локальный HTTPS через Caddy

Скопируйте `.env.example` в `.env`, задайте `PEI_CADDY_SITE=localhost` и `PEI_PUBLIC_ORIGIN=https://localhost:8443`. Caddy выпустит сертификат через собственный локальный центр сертификации. Веб-приложение проверяет Host и Origin, а при HTTPS отмечает сессии флагом `Secure`. Стек с демонстрационными учётными записями рассчитан на доступ через `127.0.0.1`. Для развёртывания с внешним доступом требуется отдельная настройка учётных записей. [Конфигурация Caddy](https://caddyserver.com/docs/caddyfile/concepts)

```sh
docker compose up -d --wait
docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > /tmp/pei-caddy-local.crt
curl --fail --cacert /tmp/pei-caddy-local.crt https://localhost:8443/healthz
```

## Профиль мониторинга

Для Prometheus и Grafana OSS используется профиль `monitoring`. Он добавляет внутренний сбор HTTP-метрик, готовый дашборд и правила оповещений. Grafana слушает loopback и хранит состояние в отдельной PostgreSQL. [Настройка паролей и запуск](MONITORING.md)

## Проверка перед публикацией

Для внешнего стенда задайте `PEI_DEMO_USERS=0`, новый `PEI_DB_SCHEMA`, внешний HTTPS-адрес в `PEI_PUBLIC_ORIGIN` и соответствующий сайт в `PEI_CADDY_SITE`. Настройте публикацию портов Caddy на нужных интерфейсах. Для первого запуска пустой схемы передайте секрет `PEI_BOOTSTRAP_ADMIN_PASSWORD` длиной от 16 символов. После создания администратора удалите секрет из окружения следующего запуска и заведите индивидуальные учётные записи проверяющих через администрирование. Схема со старыми локальными демо-аккаунтами не подойдёт для внешнего стенда.

На собранном стеке прошли 65 существующих тестов. Через Caddy проверены вход, отказ при чужом Origin, сохранение и повтор прогноза после перезапуска PostgreSQL. При остановке базы `/healthz` и запросы с сессией вернули `503`. Дополнительно проверены локальный TLS, флаг `Secure` и удаление временной схемы предпросмотра при штатном перезапуске веб-сервиса. У всех трёх процессов `CapEff` равен нулю и `NoNewPrivs` равен единице. Порты опубликованы только у Caddy на loopback.
