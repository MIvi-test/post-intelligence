# Мониторинг PEI

Профиль `monitoring` запускает Prometheus 3.13.5 LTS, Grafana OSS 13.3.2 и отдельную PostgreSQL для Grafana. Конфигурация источника и шесть панелей загружаются автоматически. [Выпуски Prometheus](https://prometheus.io/download/) · [Выпуск Grafana](https://github.com/grafana/grafana/releases/tag/v13.3.2) · [Конфигурация Grafana из файлов](https://grafana.com/docs/grafana/latest/administration/provisioning/)

## Запуск

Задайте отдельные пароли в локальном окружении или в закрытом `.env` по примеру `.env.example`. При первом запуске PostgreSQL создаёт собственную роль Grafana. Для смены пароля уже созданной роли обновите пароль в PostgreSQL и окружении Grafana согласованно.

```sh
export PEI_GRAFANA_ADMIN_PASSWORD="$(openssl rand -hex 24)"
export PEI_GRAFANA_DB_PASSWORD="$(openssl rand -hex 24)"
export PEI_GRAFANA_DB_ADMIN_PASSWORD="$(openssl rand -hex 24)"
docker compose --profile monitoring up --build -d --wait
```

Откройте `http://127.0.0.1:3000/d/pei-monitoring` и войдите как `admin` с заданным паролем. Порт Grafana можно задать через `PEI_GRAFANA_PORT`. Grafana доступна на loopback. Для удалённого доступа используйте свой SSH-туннель или контур операторского доступа. Caddy обслуживает вход в PEI. Источник Grafana использует плагин Prometheus из закреплённого образа. [Плагин Prometheus](https://grafana.com/docs/grafana/latest/datasources/prometheus/#plugin-updates)

Сеть мониторинга используется для запросов к Prometheus и `web:9108/metrics`. У этих интерфейсов нет опубликованных портов. Grafana хранит состояние в отдельной PostgreSQL с собственной ролью приложения. Все сервисы профиля работают без root и Linux capabilities, с запретом повышения привилегий и корневой ФС только для чтения. Обычный `docker compose up --build -d --wait` доступен без профиля и переменных Grafana.

## Сигналы и проверка

Дашборд показывает доступность веб-приложения, RPS, долю HTTP 5xx, p95/p99 и число и длительность импорта, OCR, расчётов маршрутов, симуляций и ответов помощника. Длительность измеряется до отправки заголовков ответа. Состав меток ограничен методом, шаблоном маршрута, классом ответа и фиксированными именами операций.

```sh
docker compose --profile monitoring exec -T prometheus \
  promtool check config /etc/prometheus/prometheus.yml
docker compose --profile monitoring exec -T prometheus \
  wget -qO- 'http://127.0.0.1:9090/api/v1/query?query=up%7Bjob%3D%22pei%22%7D'
```

В рабочем профиле запрос вернёт `up=1`. Выполните импорт или задайте вопрос помощнику, дождитесь ближайшего сбора метрик и откройте соответствующую панель. Ошибки HTTP 4xx учитываются как отклонённые запросы, а 5xx как ошибки сервера.

Остановите `web` в изолированном проверочном стеке. Когда недоступность длится две минуты, правило `PEITargetDown` переходит в состояние `firing`. После запуска `web` правило сбрасывается. Второе правило следит за долей 5xx выше 5% на протяжении пяти минут при наличии минимум 30 запросов в пятиминутном окне. Состояние правил доступно через внутренний интерфейс Prometheus. Доставка оповещений во внешние системы оформляется отдельной интеграцией. [Правила оповещений Prometheus](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)

В контрольном Compose-стеке Grafana выполнила восемь запросов шести панелей. Через локальный HTTPS с доверенным сертификатом Caddy проверены вход, флаг Secure и метрики импорта, OCR, симуляции, маршрута и помощника. Проверка `promtool` подтвердила правило высокой доли 5xx на тестовой последовательности запросов.
