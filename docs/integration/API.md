# HTTP API веб-демо

Спецификация OpenAPI 3.1 перечисляет маршруты запущенного приложения. В ней указаны методы, параметры, схема входа, ответы и ошибки. Расчётные ответы могут содержать дополнительные поля модели. Файл доступен [в репозитории](../../demo/web_static/openapi.yaml) и на стенде как `/openapi.yaml`. Его можно импортировать в Swagger Editor. [Стандарт OpenAPI 3.1](https://spec.openapis.org/oas/v3.1.0)

## Вход и запрос реестра

Запустите `docker compose up --build -d --wait`. Выполните команды из отдельной оболочки:

```sh
(
  set -e
  base=http://localhost:8080
  cookies=$(mktemp)
  trap 'rm -f "$cookies"' EXIT
  curl --fail-with-body -sS -c "$cookies" \
    -H 'Content-Type: application/json' \
    -d '{"username":"employee","password":"pei-demo-only"}' \
    "$base/api/auth/login"
  curl --fail-with-body -sS -b "$cookies" \
    "$base/api/registry?region_id=R01&limit=20&offset=0"
  curl --fail-with-body -sS -b "$cookies" \
    -H 'Content-Type: application/json' -d '{}' "$base/api/auth/logout"
)
```

При входе сервер выдаёт cookie `pei_demo_session`. Запускайте запросы к настроенному адресу стенда. Если клиент передаёт `Origin`, значение должно совпадать со схемой, хостом и портом этого адреса. Локальное демо содержит пять [учётных записей и областей доступа](ACCESS.md).

Swagger Editor подходит для просмотра и проверки файла. Для вызовов используйте браузерную сессию на том же адресе, что и приложение, либо HTTP-клиент с хранилищем cookie. Для скачанного файла задайте адрес запущенного стенда в настройках клиента.

Порядок пробного запуска и подтверждения действия описан в [конструкторе правил](AUTOMATION.md).
