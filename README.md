# Post Energy Intelligence

**Post Energy Intelligence (PEI)** — аналитический и операционный комплекс управления энергоэффективностью, эксплуатационной устойчивостью и экономикой сети отделений почтовой связи (ОПС).

Проект реализует замкнутый контур энергоменеджмента:
**измерить → обнаружить → объяснить → назначить действие → выполнить → измерить эффект → скорректировать план**.

Расчётное ядро написано на Python 3.11+. Приложение хранит данные в PostgreSQL через Psycopg, а зависимости фиксируются в `uv.lock`. Веб-интерфейс работает без отдельной сборки фронтенда.

---

## Содержание

- [Ключевые возможности](#ключевые-возможности)
- [Архитектура и структура репозитория](#архитектура-и-структура-репозитория)
- [Требования и быстрый старт](#требования-и-быстрый-старт)
- [Веб-интерфейс и ролевая модель](#веб-интерфейс-и-ролевая-модель)
- [Модули и примеры использования](#модули-и-примеры-использования)
  - [1. Учёт ресурсов и начисления (`backend.resources`)](#1-учёт-ресурсов-и-начисления-backendresources)
  - [2. Энергоаналитика и детекторы (`backend.analytics`)](#2-энергоаналитика-и-детекторы-backendanalytics)
  - [3. Рекомендации и оценка эффекта (`backend.savings`)](#3-рекомендации-и-оценка-эффекта-backendsavings)
  - [4. Сквозной сценарий (`demo.energy_workflow`)](#4-сквозной-сценарий-demoenergy_workflow)
  - [5. Движок симуляции и ТМО (`backend.simulation`)](#5-движок-симуляции-и-тмо-backendsimulation)
- [Демонстрационный датасет](#демонстрационный-датасет)
- [Тестирование](#тестирование)
- [Карта документации](#карта-документации)
- [Принципы работы с данными и границы MVP](#принципы-работы-с-данными-и-границы-mvp)

---

## Ключевые возможности

| Подсистема | Реализованная функциональность |
|---|---|
| **Учёт ресурсов (`backend/resources`)** | Учёт 4 ресурсов (электричество, тепло, вода/водоотведение, газ), накопительные и интервальные приборы, смена счётчиков и сброс регистра, ручной ввод, предпросмотр и атомарный/частичный импорт CSV/XLSX, версионирование тарифов, расчёт переменных начислений с сохранением происхождения, экспорт отчётов в CSV/XLSX. |
| **Энергоаналитика (`backend/analytics`)** | Агрегация по ОПС/группе/региону/сети (`summary`), сравнение периодов (`compare`, включая `year-ago` и нормализацию по дням), бенчмаркинг в сопоставимой группе (`peer`), обнаружение перерасхода и утечек (`anomalies`), диагностика ночной нагрузки по почасовым профилям (`night`). |
| **Экономия и рекомендации (`backend/savings`)** | Формирование карточек рекомендаций с проверяемым расчётом остатка и стоимости (`recommend`), верификация модернизации LED по парным дням и инженерной формуле (`led`), разделение объёмного и тарифного эффектов (`tariff-change`), годовой расчёт эффекта и простой окупаемости CAPEX/OPEX (`annual`). |
| **Simulation Engine (`backend/simulation`)** | Аналитическое ядро (`sim-analytics/1.0.0`): стационарные очереди M/M/1, M/M/c (рекуррентный Эрланг B/C без переполнения), M/G/1 Поллачека–Хинчина, модель надёжности Вейбулла и подбор оптимального числа бригад по бюджету и SLA. Сценарный движок: воспроизводимые снимки `baseline` vs `variant`, каскады закрытий и отключений, дискретно-событийная симуляция (DES) со сменами, квалификациями и запчастями, парный Монте-Карло с общими случайными числами. |
| **Локальный веб-сервис (`demo/energy_web.py`)** | Браузерный интерфейс на loopback: энергообзор по 4 ресурсам, ручной ввод до 48 показаний, загрузка CSV/XLSX с предпросмотром, журнал подтверждённых импортов с экспортом, реестр ОПС с версионированием и архивированием, календарь эксплуатации с шаблонами и созданием работ из рекомендаций, 5 ролей с серверной проверкой прав и сессиями `HttpOnly`. |
| **Синтетический датасет (`dataset/`)** | Воспроизводимый архив `pei-demo-2026q3-v1.zip`: 300 ОПС, 10 регионов, 12 кварталов истории (01.10.2023–30.09.2026), 12 эталонных проверочных сценариев, манифест SHA-256 и отчёт валидации. |

---

## Архитектура и структура репозитория

```mermaid
flowchart LR
    DS["dataset/pei-demo-2026q3-v1.zip<br/>Синтетический архив (300 ОПС)"]
    RES["backend/resources<br/>Учёт, приборы, импорт/экспорт, тарифы"]
    ANA["backend/analytics<br/>Сводки, бенчмарки, аномалии, ночь"]
    SAV["backend/savings<br/>Рекомендации, LED, тарифы, ROI"]
    SIM["backend/simulation<br/>ТМО, Вейбулл, сценарии, DES, Монте-Карло"]
    WF["demo/energy_workflow.py<br/>Сквозные CLI-сценарии"]
    WEB["demo/energy_web.py<br/>Веб-интерфейс, реестр, календарь, роли"]

    DS --> RES
    DS --> ANA
    DS --> SAV
    RES --> WF
    ANA --> SAV
    ANA --> WF
    SAV --> WF
    WF --> WEB
    RES --> WEB
    SIM -. "Контракт analyze + run" .-> WEB
```

### Дерево каталогов

```text
.
├── backend/
│   ├── resources/          # Учёт ресурсов, PostgreSQL, импорт CSV/XLSX, биллинг, экспорт
│   ├── analytics/          # Метрики, сравнения, peer-группы, детектор аномалий и ночной нагрузки
│   ├── savings/            # Рекомендации, кейсы (LED, смена тарифа), финансовый расчёт и окупаемость
│   └── simulation/         # ТМО (queueing), Вейбулл (reliability), analytical, runner, cascades, events, monte_carlo
├── demo/
│   ├── energy_web.py       # Локальный HTTP-сервер веб-демо (порт 8765 по умолчанию)
│   ├── energy_workflow.py  # Сквозной CLI-воркфлоу (monthly / hourly)
│   ├── office_registry.py  # Реестр ОПС с историей версий и архивированием
│   ├── import_history.py   # Постоянный журнал подтверждённых партий импорта
│   ├── operations.py       # Календарь эксплуатации, статусы работ и шаблоны
│   ├── access.py           # 5 ролей, хеширование паролей, серверные сессии и области доступа
│   └── web_static/         # Статика веб-интерфейса (HTML/CSS/JS без сборщиков)
├── dataset/
│   ├── pei-demo-2026q3-v1.zip  # Готовый синтетический архив данных
│   └── TASK_DATASET.md         # Правила генерации и перечень 12 проверочных сценариев
├── docs/
│   ├── 00_README.md .. 12_AUTOMATION_VALUE.md  # Комплексное ТЗ и архитектура целевой системы
│   ├── contracts/          # Контракты Simulation Engine и жизненного цикла запусков
│   ├── resources/          # Документация и решения модуля учёта ресурсов
│   ├── analytics/          # Документация и решения модуля энергоаналитики
│   ├── savings/            # Документация, решения и требования к данным модуля экономии
│   ├── simulation/         # Документация аналитического ядра и сценариев симуляции
│   └── integration/        # Документация сквозного демо, веба, календаря, ролей и ресурсов UI
└── tests/
    ├── resources/          # 15 тестов учёта, импорта/экспорта, тарификации и workspace
    ├── analytics/          # 9 тестов метрик, аномалий и ночной диагностики
    ├── savings/            # 8 тестов рекомендаций и финансового расчёта
    ├── simulation/         # 21 тест аналитического ядра, сценариев, каскадов, DES и Монте-Карло
    └── workflow/           # 12 тестов сквозного воркфлоу, веб-сервера, реестра, календаря и доступа
```

---

## Требования и быстрый старт

- Для готового демо нужны Docker и Docker Compose. Для разработки нужны Node.js 24, `uv`, Python 3.11+ и PostgreSQL.
- Все команды запускаются из корня репозитория.

### Запуск веб-приложения (рекомендуемый способ знакомства)

```sh
docker compose up --build -d --wait
```

Откройте **http://localhost:8080**. Compose собирает React и TypeScript, запускает FastAPI с пятью ролями, PostgreSQL и Caddy. Только Caddy публикует порты на хосте. [Настройки Compose и запуск через HTTPS](docs/integration/COMPOSE.md)

Prometheus и Grafana OSS запускаются отдельным профилем. [Настройка мониторинга](docs/integration/MONITORING.md)

При добавлении отделения выберите Новгородскую область и введите «Великий Новгород, Дворцовая улица, 2/1». Реестр подставит координаты из локального снимка и покажет источник. Снимок охватывает пять адресов. Для остальных адресов можно ввести координаты вручную или загрузить CSV с источником. Ссылку на исходный документ можно указать в карточке ОПС. [Пилот Великого Новгорода](dataset/geography/README.md)

Для ручного ввода по демо-отделению откройте «Импорт показаний», выберите ресурс и месяцы, затем нажмите «Ввести вручную». Форма предложит даты граничных показаний. Для рабочего отделения укажите счётчик и тариф в разделе «Учёт ресурсов». Показания вводятся там же, а фактическая сумма из документа сохраняется через «Расходы по квитанциям» в карточке ОПС.

Дорожные маршруты подключаются через профиль `routing` после подготовки графа OpenStreetMap. [Подготовка графа и запуск OSRM](docs/integration/COMPOSE.md#дорожная-карта-osrm)

Для прямого запуска используйте [команды сборки интерфейса и запуска FastAPI](docs/integration/COMPOSE.md#локальный-запуск). Адрес по умолчанию — `http://127.0.0.1:8765`.

Доступные параметры сервера:
- `--port PORT` — порт HTTP-сервера на `127.0.0.1` (по умолчанию `8765`).
- `--archive PATH` — путь к ZIP-архиву данных (по умолчанию `dataset/pei-demo-2026q3-v1.zip`).
- `--db-schema NAME` — схема PostgreSQL (по умолчанию `PEI_DB_SCHEMA` или `pei_demo`).
- `--demo-users` — создать 5 демо-учётных записей и включить проверку прав на сервере.

---

## HTTP API

[Спецификация OpenAPI](demo/web_static/openapi.yaml) доступна на запущенном стенде по адресу [http://localhost:8080/openapi.yaml](http://localhost:8080/openapi.yaml). [Вход и пример запросов](docs/integration/API.md)

В `/data-import` собраны входы в импорт показаний, географии и мероприятий, а также сверка квитанций. Начисления на главной агрегируются по выбранной области и открываются с теми же фильтрами в финансах. [Примеры импорта](examples/import/README.md) · [Аудит архива](docs/data-audit.md) · [Карта тезисов защиты](docs/presentation-traceability.md)

## Веб-интерфейс и ролевая модель

### Основные страницы

| URL | Назначение |
|---|---|
| `/` | Главная с областью доступа, открытыми инцидентами и сравнением потребления выбранного ОПС. |
| `/resources` | Потребление и расходы по четырём ресурсам. Выбор ОПС, прошлый месяц, квартал или год, почасовая диагностика, ручной ввод, предпросмотр CSV/XLSX, журнал и выгрузка. |
| `/registry` | Реестр ОПС: поиск, фильтры, создание и редактирование карточек отделений, архивирование, восстановление, история версий и сравнение двух ОПС по расходу на м² и на посетителя. |
| `/infrastructure-map` | Аналитические слои новизны, риска и перерасхода, сравнение сохранённых сценариев и дорожная карта для карточек с координатами. |
| `/savings-portfolio` | Портфель экономии. Подбор мер по бюджету и горизонту и сверка постпериода LED из демо-архива. |
| `/operations` | Календарь эксплуатации: планирование работ (уборка, ТО, поверка, ремонт, осмотр, диагностика, модернизация), переходы статусов с проверкой версии, просрочки и напоминания на 24 часа, регулярные шаблоны (недельные/месячные), создание диагностики напрямую из карточки рекомендации. |
| `/copilot` | ИИ-помощник по рискам, перерасходу, портфелю, прогнозу, бригадам и календарю. [Режимы и примеры](docs/integration/COPILOT.md) |
| `/login` | Вход в систему (при запуске с `--demo-users`). |
| `/simulation` | Лаборатория сценариев. Прогноз отказов по выбранному ОПС, бригады, старение и модернизация, закрытие ОПС, Монте‑Карло и кризисный расчёт. |
| `/simulation/history` | Сохранённые прогнозы по ОПС с повтором расчёта по сохранённому снимку. |
| `/navigation` | Кризисный навигатор. Сравнение кратчайшего маршрута одной бригады с маршрутом по минимуму потерь и затрат. |

На всех страницах меню «Тема» переключает системный, светлый и тёмный режимы. Сценарий и статус интеграции описаны в [документации лаборатории](docs/simulation/LAB.md).

### Паспорт ОПС и справочники

- В реестре откройте карточку ОПС и нажмите «Редактировать». Укажите ФИО и роль ответственного. В сохранённой карточке можно привязать учётную запись сотрудника этого ОПС или региона. Данные доступны в паспорте и истории версий.
- Откройте «Настройка полей и справочников» от имени администратора. Добавленный вид работы доступен в календаре и повторяющихся шаблонах. Справочник типов оборудования задаёт подписи в паспорте и прогнозе. Справочник ресурсов задаёт названия и порядок четырёх поддерживаемых ресурсов в учёте и сравнении.

### Демо-учётные записи (`--demo-users`)

Пароль для всех тестовых учётных записей: **`pei-demo-only`**

| Логин | Область доступа | Основные права |
|---|---|---|
| `employee` | ОПС `DEMO-OPS-0012` | Просмотр данных, предпросмотр импорта, выполнение назначенных на себя работ. |
| `office_manager` | ОПС `DEMO-OPS-0012` | Полный цикл импорта и подтверждения, правка карточки своего ОПС, планирование и проверка работ. |
| `operations` | Регион `R01` | Планирование, назначение, выполнение и проверка эксплуатационных работ по региону. |
| `regional_manager` | Регион `R01` | Просмотр показателей, создание, редактирование и архивирование карточек ОПС своего региона. |
| `admin` | Вся сеть | Управление карточками ОПС и учётными записями. |

> Проверки доступа выполняются на сервере до пагинации; пароли хешируются с индивидуальной солью, cookie сессии выдаётся с флагами `HttpOnly` и `SameSite=Strict` (срок действия 8 часов).

---

## Модули и примеры использования

### 1. Учёт ресурсов и начисления (`backend.resources`)

Расчёт расхода и переменного начисления напрямую из демо-архива (пример с заменой прибора на ОПС 0018 в августе 2026):

```sh
uv run --locked python -m backend.resources dataset/pei-demo-2026q3-v1.zip DEMO-OPS-0018 2026-08
```

Работа с постоянной схемой PostgreSQL (`workspace`). Подключение задаётся через `PEI_DATABASE_URL`:

```sh
# Регистрация прибора, ручной ввод показания, перевод статуса, публикация тарифа
uv run --locked python -m backend.resources.workspace pei_ledger register-meter meter.json
uv run --locked python -m backend.resources.workspace pei_ledger reading reading.json
uv run --locked python -m backend.resources.workspace pei_ledger transition READING_ID confirmed --actor supervisor
uv run --locked python -m backend.resources.workspace pei_ledger tariff tariff.json

# Предпросмотр и подтверждение импорта CSV/XLSX
uv run --locked python -m backend.resources.workspace pei_ledger import-preview OFFICE file.csv --actor operator
uv run --locked python -m backend.resources.workspace pei_ledger import-confirm BATCH_ID --actor operator

# Расчёт за период и экспорт в XLSX/CSV
uv run --locked python -m backend.resources.workspace pei_ledger calculate OFFICE 2026-08-01 2026-09-01 --timezone Europe/Moscow
uv run --locked python -m backend.resources.workspace pei_ledger calculation CALCULATION_ID --output report.xlsx
```

Полный перечень команд и форматов JSON см. в [docs/resources/README.md](docs/resources/README.md).

---

### 2. Энергоаналитика и детекторы (`backend.analytics`)

Границы дат полуоткрытые `[start, end)` в местном календаре ОПС:

```sh
# Сводка по региону и ресурсу
uv run --locked python -m backend.analytics dataset/pei-demo-2026q3-v1.zip summary 2026-08-01 2026-09-01 --region-id R01 --resource gas

# Сравнение с аналогичным периодом прошлого года
uv run --locked python -m backend.analytics dataset/pei-demo-2026q3-v1.zip compare 2026-08-01 2026-09-01 --office-id DEMO-OPS-0018 --reference year-ago

# Бенчмаркинг ОПС в сопоставимой группе (медиана и квартильный диапазон)
uv run --locked python -m backend.analytics dataset/pei-demo-2026q3-v1.zip peer 2026-08-01 2026-09-01 --office-id DEMO-OPS-0018

# Обнаружение аномалии/утечки воды (ОПС 0015)
uv run --locked python -m backend.analytics dataset/pei-demo-2026q3-v1.zip anomalies 2026-08-01 2026-08-16 --office-id DEMO-OPS-0015 --resource water

# Диагностика ночной нагрузки по почасовым данным (ОПС 0012)
uv run --locked python -m backend.analytics dataset/pei-demo-2026q3-v1.zip night 2026-07-06 2026-07-23 --office-id DEMO-OPS-0012
```

Подробности см. в [docs/analytics/README.md](docs/analytics/README.md).

---

### 3. Рекомендации и оценка эффекта (`backend.savings`)

```sh
# Карточка рекомендации по ночному перерасходу (ОПС 0012)
uv run --locked python -m backend.savings recommend DEMO-OPS-0012 2026-07-06 2026-07-23 --method night

# Карточка рекомендации по утечке воды (ОПС 0015)
uv run --locked python -m backend.savings recommend DEMO-OPS-0015 2026-08-01 2026-08-16 --resource water

# Сверка парного и инженерного расчёта модернизации LED (ОПС 0021)
uv run --locked python -m backend.savings led

# Разложение эффекта смены тарифа на физический и ценовой факторы (ОПС 0025)
uv run --locked python -m backend.savings tariff-change

# Условный годовой расчёт экономии и простой окупаемости
uv run --locked python -m backend.savings annual --area 200 --annual-intensity 180 --rate 8 --reduction 0.2 --capex 60000 --annual-opex-delta 0
```

Подробности см. в [docs/savings/README.md](docs/savings/README.md) и [docs/savings/DATA_REQUIREMENTS.md](docs/savings/DATA_REQUIREMENTS.md).

---

### 4. Сквозной сценарий (`demo.energy_workflow`)

Связывает импорт показаний, расчёт начислений, энергоаналитику и рекомендации во временной схеме PostgreSQL (по умолчанию на `DEMO-OPS-0012`, можно указать `--office-id`):

```sh
# Помесячное сравнение (август 2026 против августа 2025)
uv run --locked python -m demo.energy_workflow monthly 2026-08-01 2026-09-01 2025-08-01 2025-09-01

# Почасовая диагностика с обнаружением ночной нагрузки (6–22 июля 2026)
uv run --locked python -m demo.energy_workflow hourly 2026-07-06 2026-07-23

# Период без почасовых данных — честный возврат статуса недостаточности данных
uv run --locked python -m demo.energy_workflow hourly 2026-06-15 2026-06-21
```

Подробности и контрольные цифры см. в [docs/integration/README.md](docs/integration/README.md).

В «Потреблении и расходах» откройте режим «По часам» для ОПС 0012 и выберите период с 06.07.2026 по 23.07.2026, без включения конечной даты. В блоке «Потребление по часам» выберите день и сравните график с таблицей. Часовые интервалы показаны по местному времени отделения. В архиве почасовые профили есть у части отделений.

---

### 5. Движок симуляции и ТМО (`backend.simulation`)

Модуль состоит из независимого аналитического ядра (`backend/simulation/analytical.py`, `queueing.py`, `reliability.py`) и сценарного движка (`runner.py`, `cascades.py`, `events.py`, `monte_carlo.py`), связанных строгим внутренним контрактом ([docs/contracts/SIMULATION_ENGINE.md](docs/contracts/SIMULATION_ENGINE.md)).

Пример сквозного сравнения сценария «4 бригады vs 3 бригады» (контрольный тест T14/T15):

```python
from backend.simulation.analytical import analyze
from backend.simulation.runner import run

snapshot = {
    "id": "snap-demo-1",
    "version": "1",
    "period": {"start": "2026-01-01", "end": "2027-01-01", "timezone": "Europe/Moscow"},
    "calendar": {"id": "cal-2026", "version": "1", "hours_per_workday": 8},
    "units": {"money": "RUB", "time": "workdays"},
    "sources": [{"id": "demo-control/1", "origin": "synthetic"}],
    "inputs": {
        "planned": 10,
        "other": 0,
        "assets": [],
        "horizon_years": 1,
        "working_days": 250,
        "mu": 4,
        "crews": 4,
        "candidates": [3, 4, 5, 6],
        "crew_cost": 8000,
        "waiting_loss": 15000,
        "wait_limit_days": 1,
        "quantile": 0.95,
        "budget": None,
        "max_wait_breach": None,
    },
    "data": {},
}

result = run(snapshot, {"inputs": {"crews": 3}}, analyze)
print("Baseline mean wait (days):", result["baseline"]["analytical"]["queue"]["mean_wait"])   # ≈ 0.05330945
print("Variant mean wait (days):", result["variant"]["analytical"]["queue"]["mean_wait"])     # ≈ 0.35112360
print("Optimal crews:", result["baseline"]["analytical"]["best_crews"])                       # 4
```

Поддерживаемые сценарии и расширения:
- 10 сценарных направлений SIM-01: погодные аномалии, старение активов (Вейбулл), сокращение подрядчиков, рост посещаемости, тарифный шок, модернизация (CAPEX/окупаемость), региональная авария, сокращение бюджета, каскадное закрытие ОПС, отключение электроснабжения.
- Дискретно-событийная симуляция `backend.simulation.events.simulate` (смены бригад, квалификации, склад и поставки запчастей, кризисный и стационарный режимы).
- Парный Монте-Карло `backend.simulation.monte_carlo.compare` с воспроизводимым seed, общими случайными числами для A/B, p95/p99 и частичной выдачей при дедлайне.

Подробности см. в [docs/simulation/ANALYTICS.md](docs/simulation/ANALYTICS.md), [docs/simulation/SCENARIOS.md](docs/simulation/SCENARIOS.md) и [docs/contracts/SIMULATION_RUN.md](docs/contracts/SIMULATION_RUN.md).

---

## Демонстрационный датасет

В репозитории поставляется готовый синтетический пакет **[dataset/pei-demo-2026q3-v1.zip](dataset/pei-demo-2026q3-v1.zip)**:
- **Масштаб:** 300 вымышленных ОПС в 10 регионах, 12 кварталов истории (`01.10.2023` — `30.09.2026`), плановое ТО до конца декабря 2026.
- **Происхождение:** все записи помечены `dataset_id=pei-demo-2026q3-v1`, `is_synthetic=true`, `synthetic_assumption`; персональных данных нет; фиксированное зерно генерации `20261129`.
- **Проверка целостности и состава:**

```sh
unzip -t dataset/pei-demo-2026q3-v1.zip
unzip -p dataset/pei-demo-2026q3-v1.zip manifest.json
```

### Ключевые эталонные сценарии в архиве

| Сценарий | ОПС (`DEMO-OPS-`) | Что проверяется |
|---|---|---|
| Ночная нагрузка | `0012` | 6–19 июля 2026: `+0,55 кВт` в закрытые часы, устранение после ремонта. |
| Утечка воды | `0015` | 3–12 августа 2026: `+0,25 м³/сут`, прекращение после ремонта. |
| Деградация HVAC | `0017` | 13–26 июля 2026: `+28%` к энергопотреблению кондиционера. |
| Замена счётчика | `0018` | 16 августа 2026: новый регистр с 1 кВт·ч, объединение расхода двух приборов. |
| Ошибки импорта | `0019` | Дубликат, пропуск значения, обратная разность и неверная единица в `raw_readings`. |
| Просроченное ТО | `0020` | Незавершённая работа со сроком 21 сентября 2026. |
| Модернизация LED | `0021` | С 1 августа 2026: замена 60 Вт → 32 Вт, парные дни и CAPEX. |
| Смена тарифа | `0025` | 1 июля 2026: сопоставление одного объёма по двум ставкам. |
| Холодная волна | `0001–0010`, `0027` | 20–24 января 2026: `-9 °C`, 10 отказов в очереди двух бригад и контрольный ОПС. |
| Временное закрытие | `0016` | 15 сентября 2026: перераспределение 45% и 30% потока в соседние ОПС. |
| Незакрытый кризис | `0022–0024` | 3 открытые заявки разной критичности на 30 сентября 2026 с матрицей маршрутов. |
| Чистые контроли | `0272–0273`, `0280–0281`, `0288–0289`, `0298–0299` | По два ОПС каждого архетипа без инцидентов в другом регионе. |

Подробное описание генерации и всех таблиц см. в [dataset/TASK_DATASET.md](dataset/TASK_DATASET.md).

---

## Тестирование

Все 5 тестовых наборов (65 тестов) запускаются через `uv` и стандартный `unittest`. Для тестов хранилищ используйте отдельную базу PostgreSQL, в которой тестовая роль может создавать временные схемы:

```sh
uv run --locked python -m unittest discover -s tests/resources
uv run --locked python -m unittest discover -s tests/analytics
uv run --locked python -m unittest discover -s tests/savings
uv run --locked python -m unittest discover -s tests/simulation
uv run --locked python -m unittest discover -s tests/workflow
```

| Набор тестов | Количество | Покрытие |
|---|---|---|
| `tests/resources` | 15 | Накопительный/интервальный учёт, смена счётчика, импорт CSV/XLSX, биллинг, экспорт, CLI `workspace`. |
| `tests/analytics` | 9 | Сводки, сравнения, peer-группы, детекторы аномалий и ночной нагрузки. |
| `tests/savings` | 8 | Карточки рекомендаций, кейсы LED/тарифов, финансовые расчёты и окупаемость. |
| `tests/simulation` | 21 | ТМО M/M/1 и M/M/c (Эрланг B/C), Вейбулл, экономика бригад, снимки, каскады, DES, Монте-Карло. |
| `tests/workflow` | 12 | Сквозные сценарии, веб-сервер, реестр ОПС, календарь эксплуатации, ролевой доступ. |

---

## Карта документации

### Руководства реализованных модулей и контракты

- **Учёт ресурсов:** [docs/resources/README.md](docs/resources/README.md), [docs/resources/DECISIONS.md](docs/resources/DECISIONS.md)
- **Энергоаналитика:** [docs/analytics/README.md](docs/analytics/README.md), [docs/analytics/DECISIONS.md](docs/analytics/DECISIONS.md)
- **Экономия и рекомендации:** [docs/savings/README.md](docs/savings/README.md), [docs/savings/DECISIONS.md](docs/savings/DECISIONS.md), [docs/savings/DATA_REQUIREMENTS.md](docs/savings/DATA_REQUIREMENTS.md)
- **Simulation Engine:** [docs/simulation/ANALYTICS.md](docs/simulation/ANALYTICS.md), [docs/simulation/SCENARIOS.md](docs/simulation/SCENARIOS.md), [docs/contracts/SIMULATION_ENGINE.md](docs/contracts/SIMULATION_ENGINE.md), [docs/contracts/SIMULATION_RUN.md](docs/contracts/SIMULATION_RUN.md)
- **Интеграция и веб-демо:** [docs/integration/README.md](docs/integration/README.md), [docs/integration/WEB.md](docs/integration/WEB.md), [docs/integration/RESOURCES_WEB.md](docs/integration/RESOURCES_WEB.md), [docs/integration/OPERATIONS.md](docs/integration/OPERATIONS.md), [docs/integration/ACCESS.md](docs/integration/ACCESS.md), [docs/integration/DECISIONS.md](docs/integration/DECISIONS.md)
- **Датасет:** [dataset/TASK_DATASET.md](dataset/TASK_DATASET.md)

### Комплексное техническое задание (`docs/`)

- [00_README.md](docs/00_README.md) — концепция, приоритеты P0/P1/P2 и правила интерпретации
- [01_PRODUCT.md](docs/01_PRODUCT.md) — цели, бизнес-требования, роли и границы
- [02_CORE_OPERATIONS.md](docs/02_CORE_OPERATIONS.md) — реестр, цифровой паспорт, ресурсы, учёт и эксплуатация
- [03_ENERGY_ANALYTICS.md](docs/03_ENERGY_ANALYTICS.md) — бенчмаркинг, прогноз, аномалии, бюджет, качество данных
- [04_INFRASTRUCTURE_MAP.md](docs/04_INFRASTRUCTURE_MAP.md) — инфраструктурная карта, индексы и временная шкала
- [05_CRISIS_NAVIGATOR.md](docs/05_CRISIS_NAVIGATOR.md) — инциденты, приоритизация и диспетчеризация
- [06_SIMULATION_MATH.md](docs/06_SIMULATION_MATH.md) — математика ТМО, Вейбулла, каскадов, DES и Монте-Карло
- [07_SAVINGS_PORTFOLIO.md](docs/07_SAVINGS_PORTFOLIO.md) — рекомендации, инвестиции, окупаемость и верификация экономии
- [08_AUTOMATION_AI.md](docs/08_AUTOMATION_AI.md) — автоматизация, правила и AI Copilot
- [09_UX.md](docs/09_UX.md) — экраны и пользовательские сценарии
- [10_ARCHITECTURE.md](docs/10_ARCHITECTURE.md) — целевая архитектура, БД, API и безопасность
- [11_ACCEPTANCE_DELIVERY.md](docs/11_ACCEPTANCE_DELIVERY.md) — приёмка, эталонные тесты T01–T21 и поставка
- [12_AUTOMATION_VALUE.md](docs/12_AUTOMATION_VALUE.md) — KPI и экономическая ценность автоматизации

---

## Принципы работы с данными и границы MVP

- **Честная маркировка данных:** фактические (или загруженные) показания, модельные оценки и синтетические допущения разделяются явно. При нехватке данных, пропусках или неустойчивой очереди система возвращает `null` и причину, а не подставляет фиктивные числа.
- **Точность и календарь:** денежные суммы и физические объёмы в учёте, аналитике и экономии передаются десятичными строками (`Decimal`); временные окна полуоткрытые `[start, end)` в местном часовом поясе каждого ОПС.
- **Границы демо:** Compose использует синтетический архив, PostgreSQL и Caddy. Корпоративный IdP/SSO, фоновые задачи, публичный REST API сценариев и внешние уведомления описаны в `docs/10_ARCHITECTURE.md` и `docs/contracts/`.
