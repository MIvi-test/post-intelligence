# 10. Архитектура, данные, API и инженерное качество

## 1. Архитектурное решение [TECH-01]

Модульный монолит с отдельным фоновым процессом для импорта, OCR, аналитики, напоминаний и тяжелых симуляций. Разделение по предметным модулям, без преждевременных микросервисов/Kubernetes. Вариант стека (предложение): React + TypeScript, FastAPI/Python, PostgreSQL, NumPy/Pandas/scikit-learn, Apache ECharts, SVG/Canvas для звездного графа, MapLibre либо локальная карта, Tesseract/PaddleOCR, разрешенная LLM, Prometheus/Grafana, Docker Compose, GitLab CI. Конкретные версии, лицензии зависимостей и моделей, доступность в РФ и условия картографических данных проверяются до выбора; список не является результатом лицензионного аудита. Основные функции не требуют внешнего облака. Файлы — приватный volume в MVP, S3-совместимое хранилище как адаптер при масштабировании.

```mermaid
flowchart TD
 U[Desktop / Mobile / PWA] --> P[HTTPS reverse proxy / API]
 P --> B[Backend: modular monolith]
 B --> DB[(PostgreSQL)]
 B --> F[(Private files / S3 adapter)]
 DB --> W[Background worker / scheduler]
 W --> DB
 W --> O[OCR / approved LLM adapter]
 B --> M[Metrics]
 W --> M
 M --> G[Prometheus / Grafana]
```

Модули: identity/access; objects/assets; resources/billing; operations/contractors; configuration; analytics; incident management; maps/graph; optimization/simulation; savings; AI/automation; reporting/audit. Модули общаются через явные сервисные интерфейсы/события. Аналитические функции чистые и покрыты unit-тестами. Worker не требует отдельного брокера в MVP: таблица jobs/outbox с транзакциями и lease; при росте нагрузки адаптер очереди (например, RabbitMQ) без смены бизнес-контрактов.

## 2. Модель данных [TECH-02]

| Сущность | Основные связи и свойства |
|---|---|
| region, office_group, office, office_version | Иерархия/группы, характеристики с периодами действия |
| zone, asset, asset_version, asset_dependency | ОПС, план, оборудование, срок, модель, зависимости |
| resource_type, meter, meter_lifecycle | Ресурс, единица, прибор, коэффициент, периоды, parent |
| reading, reading_revision, consumption_interval | Исходник/версии, подтверждение, измеренный/оцененный расход |
| tariff_version, charge_calculation | Периоды тарифа, источники расхода, версия расчета |
| visitor_count, operating_hours, weather_observation | Факторы базовой линии и агрегации |
| work_type, work_template, work_order, work_event | График, назначение, статусы, сроки, доказательства |
| contractor, crew, crew_skill, availability_window | Компетенции, покрытие, доступность, стоимость |
| anomaly, incident, incident_event, incident_evidence | Причины, эпизоды, потери, SLA, история |
| recommendation, measure, savings_assessment | Расчет, согласование, работы, версия baseline |
| field_definition, type_definition, custom_values | Схемы полей, версии, JSONB для динамических значений |
| rule_version, rule_execution, job, outbox_event | Автоматизации, дедупликация, очередь, повторы |
| model_version, metric_snapshot, peer_group | Модель/входы/выходы, параметры, качество |
| scenario, scenario_run, route_plan, route_stop | Снимок, входы, seed, расчет, версии плана и порядок |
| user, role, permission, scope_grant | Роли и области доступа |
| attachment, import_batch, import_row, audit_event | Файлы, ошибки импорта, журнал аудита |

FK, unique constraints, check constraints, numeric для денег, единицы ресурса, timestamptz. Использовать уникальный ключ принятых показаний на прибор/момент (с отдельной историей версий). Запрет пересекающихся периодов действия тарифа в одинаковой области/категории, валидировать и конкурентные изменения. Индексы `(office_id, measured_at)`, `(meter_id, measured_at)`, статусы/сроки задач, region/type, активные инциденты, GIN для нужных JSONB-полей; при росте объема — партиционирование по времени и материализованные агрегаты. Не применять преждевременно без замеров.

## 3. API и интеграции [TECH-03]

REST `/api/v1`, OpenAPI, единая схема ошибок (code, message, field_errors, request_id), пагинация и фильтры, строгая валидация. Изменения через транзакции, оптимистичная блокировка (version/If-Match) там, где конкурируют сотрудники. Idempotency-Key для импорта, повторных команд и задач; ключ ограничен субъектом и операцией, конфликт payload с тем же ключом возвращает 409. Версии контрактов и обратная совместимость.

| Метод и путь | Назначение |
|---|---|
| GET/POST `/offices`; GET/PATCH `/offices/{id}` | Реестр и карточка |
| GET/POST `/assets`, `/meters` | Оборудование и приборы |
| GET/POST `/readings`; POST `/readings/{id}/approve` | Показания и подтверждение |
| POST `/imports`; GET `/imports/{id}`; POST `/imports/{id}/commit` | Предпросмотр и сохранение |
| GET/POST `/tariffs`; GET `/consumption` | Тарифы и расход/стоимость |
| GET/POST `/work-orders`; POST `/work-orders/{id}/transitions` | Журнал и действия |
| GET `/analytics/summary`, `/analytics/benchmark`, `/analytics/anomalies` | Метрики |
| GET `/map/layers`, `/map/features` | Слои, bbox/zoom/группа/период |
| GET/POST `/incidents`; POST `/incidents/{id}/transitions` | Инциденты |
| POST `/route-plans`; GET `/route-plans/{id}`; POST `/route-plans/{id}/approve` | Оптимизация и согласование |
| POST `/scenarios`; POST `/scenarios/{id}/runs`; GET `/runs/{id}` | Сценарии и фоновые результаты |
| GET/POST `/recommendations`, `/measures`; GET `/savings` | Портфель и экономия |
| GET/POST `/dictionaries`, `/field-definitions`, `/rules` | Конструктор |
| POST `/rules/{id}/dry-run`; POST `/assistant/query` | Автоматизации и ИИ |
| GET `/exports` / POST `/exports` | Экспорт / создание большого отчета |

Пример типизированного результата модели:

```json
{
  "model": "mmc", "version": "1", "scenario": true,
  "inputs": {"lambda": 10, "mu_per_crew": 4, "crews": 3, "time_unit": "workday", "hours_per_day": 8},
  "status": "stable", "utilization": 0.8333333333,
  "mean_wait_workday": 0.3511235955, "p_wait": 0.7022471910,
  "assumptions": ["Poisson arrivals", "exponential service", "homogeneous crews", "FCFS"],
  "data_origin": "synthetic"
}
```

Неустойчивое состояние: `status=unstable`, ожидание `null`, объяснение; не передавать Infinity в JSON. CSV/XLSX содержит идентификаторы, даты, единицы, версию расчета, качество, область. Защита от spreadsheet formula injection при экспорте пользовательского текста. API для будущих 1С/учетных систем: сервисный токен ограниченного scope, mapping внешних идентификаторов, идемпотентный импорт, журнал синхронизации; не заявлять фактическую интеграцию без доступа к системам.

## 4. Безопасность [TECH-04]

Серверный RBAC + область доступа на каждый объект/запрос, включая агрегаты, выгрузки, AI, файлы, фоновые задачи. Deny by default, проверки IDOR, запрет повышения ролей самим пользователем. Пароли — современный алгоритм хеширования (например Argon2id), защищенные cookie/токены, срок жизни сессии, HTTPS для публичной ссылки, CSRF для cookie-based auth, CORS allowlist, rate limiting, лимиты файлов и типов, экранирование выводов. Защита от SQL injection через параметры ORM, загрузка файлов по сгенерированным ключам вне public webroot; проверка содержимого, ограничение распаковки XLSX, сканирование при возможности. Разрешать только синтетические публичные данные, отдельные demo-учетки. Секреты через env/CI secret storage, `.env.example` без реальных значений; не логировать токены/PII. Аудит входов, доступа, показаний, тарифов, правил, ролей, работ и согласований: кто, когда, что изменилось, причина, correlation id. Аудит защищен от обычного редактирования; более строгая неизменяемость — расширение. LLM не выполняет привилегированные действия.

## 5. Надежность и фоновые задачи [TECH-05]

Изменение бизнес-состояния и запись события/outbox — одна транзакция, если требуется гарантировать фоновую обработку. Доставка at-least-once; обработчики идемпотентны, имеют unique event/action key. Worker выбирает задачи с блокировкой/lease (например `FOR UPDATE SKIP LOCKED` для короткой операции назначения), выполняет вне долгой транзакции, heartbeat, ограничение попыток, backoff с jitter, статус failed, повтор вручную, аудит. При падении lease истекает и задача доступна заново; результат и отметка выполнения сохраняются атомарно там, где возможно. Для внешних уведомлений использовать стабильный ключ и учитывать, что exactly-once доставки не гарантируется. Периодические задания уникальны по шаблону и периоду. Тайм-ауты OCR/LLM, fallback; ограничение параллелизма тяжелых симуляций. Сценарии работают с immutable snapshot и отдельными результатами, не меняют production-данные.

Резервное копирование: pg_dump и согласованная копия файлов/manifest, хранение отдельно от основного volume, проверка восстановления в чистой среде; целевые RPO/RTO определяются пилотом, для демо — документировать реально проверенный сценарий. Миграции версионируются; rollback совместимых приложений, резервная копия перед необратимой миграцией. Не удалять volumes при обновлении.

Для Simulation Lab правила фиксации входов, повторной доставки и гонки между отменой и завершением определены в [контракте запуска](contracts/SIMULATION_RUN.md).

## 6. Масштабируемость и наблюдаемость [TECH-06]

Stateless API для горизонтального масштабирования, пул соединений, пагинация, выборка по области, предварительные агрегаты по офису/ресурсу/дню/месяцу, инвалидировать измененные периоды. Карта возвращает bbox/zoom и кластеры, логический граф загружается по выбранным связям. Файлы отдельно от БД. Сценарии ограничены по горизонту, количеству узлов и прогонов, очередь и cancellation. Целевой проверочный набор 10–40 тыс. синтетических ОПС; не обещать производительность без нагрузочного теста. Собирать p50/p95/p99 API latency, RPS, ошибки, DB latency/pool, queue depth/age, длительность OCR и симуляций, задержку расписания, успешность импорта/бэкапа, ресурсы CPU/RAM/disk. Не включать office_id/user_id в высококардинальные метки Prometheus. Логи структурированы с request/trace id, без секретов. Health endpoints: liveness для процесса, readiness для критичных зависимостей, отдельный статус необязательного AI. Smoke-тест проверяет не только HTTP 200, но и смысл ответа (создание/чтение demo-объекта, расчеты), с изолированными тестовыми данными.

## 7. Развертывание [TECH-07]

Репозиторий: `frontend/`, `backend/`, `tests/`, `infra/`, `docs/`, `demo/`, `compose.yaml`, `.env.example`, `.gitlab-ci.yml`, `README.md`. `docker compose up --build -d` (или единый `./start.sh` для настройки безопасных demo-параметров, миграций и seed) запускает сервисы; seed идемпотентен и не перезаписывает данные. Обязательные сервисы стартуют без внешнего OCR/LLM API; отдельный профиль для мониторинга/локальной модели по ресурсам. CI: lint, unit, integration с PostgreSQL, build, scan зависимостей/секретов/образа, smoke, публикация образа; защищенные переменные, MR изолированы от prod. Build once/promote по digest, деплой с health-check и rollback. Ссылку для жюри разместить на доступном хосте с HTTPS, тестовыми аккаунтами и синтетикой. Фактическое размещение и доступность проверяются командой.
