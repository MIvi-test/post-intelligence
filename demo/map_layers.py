"""Read-only, office-scoped data for the geographic infrastructure map."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from backend.resources.service import charge_snapshot
from demo.live_diagnosis import diagnose
from demo.office_energy import RESOURCE_UNITS, period_date
from demo.overuse_map import WINDOW_DAYS
from demo.workflow_bridge import archive_rows


OPERATIONS_LAYERS = {"incidents", "overdue", "crews"}
RESOURCE_LAYERS = {"energy", "overuse", "losses"}
LAYERS = OPERATIONS_LAYERS | RESOURCE_LAYERS | {"risk", "weather"}


@dataclass
class ArchiveResourceLayer:
    day: date
    result: dict

    def calculate(self, web):
        self.result["note"] = _archive_layer(web, (), self.day, self.result, {})
        return _serialize(self.result)


def _option(query, name, default, options):
    values = query.get(name, [default])
    if len(values) != 1 or values[0] not in options:
        raise ValueError(f"{name}: допустимые значения — {', '.join(sorted(options))}.")
    return values[0]


def _before(value, cutoff):
    return bool(value) and datetime.fromisoformat(value.replace("Z", "+00:00")) < cutoff


def _archive_events(archive, values, day, layer, *, snapshot):
    if not values:
        return None
    table = "incidents" if layer == "incidents" else "work_orders"
    if not archive.has_table(table):
        return "В демоархиве отсутствует таблица для этого слоя."

    cutoff = datetime.combine(day + timedelta(days=1), time.min, timezone.utc)
    rows = list(archive_rows(archive, table, filters={"office_id": set(values)}))
    closed = set()
    if not snapshot and layer == "incidents" and archive.has_table("incident_events"):
        ids = {row["id"] for row in rows}
        if ids:
            closed = {row["incident_id"] for row in archive_rows(archive, "incident_events", filters={"incident_id": ids})
                      if row["event_type"] == "closed" and _before(row["occurred_at"], cutoff)}

    counts = Counter()
    for row in rows:
        if layer == "incidents":
            if snapshot:
                active = row["status"] not in {"closed", "cancelled"}
            else:
                active = row["id"] not in closed and _before(row["opened_at"], cutoff)
                if not archive.has_table("incident_events"):
                    active = active and not _before(row.get("restored_at"), cutoff)
        elif snapshot and row.get("overdue_at_cutoff") in {"0", "1"}:
            active = row["overdue_at_cutoff"] == "1"
        else:
            active = (_before(row["created_at"], cutoff) and _before(row["due_at"], cutoff)
                      and not _before(row.get("verified_at"), cutoff)
                      and (not snapshot or row["status"] not in {"verified", "cancelled"}))
        if active:
            counts[row["office_id"]] += 1
    values.update((office_id, counts[office_id]) for office_id in values)
    return "Состояние на архивном срезе." if snapshot else "Срез на конец выбранного дня по UTC."


def _archive_crews(archive, regions):
    if not regions or not archive.has_table("crews"):
        return []
    return [
        {"id": row["id"], "name": row.get("name") or row["id"], "office_id": None,
         "region_id": row["region_id"], "lat": float(row["depot_lat"]), "lon": float(row["depot_lon"])}
        for row in archive_rows(archive, "crews", filters={"region_id": regions})
        if row.get("depot_lat") and row.get("depot_lon")
    ]


def _archive_energy(archive, ids, resource, start, end):
    quantities = defaultdict(list)
    for row in archive.daily(resource, [archive.offices[office_id] for office_id in ids], start, end):
        if row.quantity is not None:
            quantities[row.office_id].append(row.quantity)
    return {office_id: sum(items) for office_id, items in quantities.items() if len(items) == (end - start).days}


def _ledger_value(web, office, resource, start, end, layer):
    if layer == "energy":
        store = web.ledger
        with store.transaction():
            if not any(row.include_in_total and row.meter.resource == resource for row in store.meters(office["id"])):
                return None
            left, right = (period_date(day.isoformat(), office) for day in (start, end))
            snapshot = charge_snapshot(store, office_id=office["id"], region_id=office["region_id"],
                                       start=left, end=right, timezone_name=office["timezone"])
        series = next(row for row in snapshot["resources"] if row["resource"] == resource)
        return series["quantity"] if not series["estimated"] else None

    analysis = diagnose(web.ledger, office, resource, start, end)["analysis"]
    if not any(row["observed"] is not None and row["confidence"] == "validated_historical"
               for row in analysis.get("days", [])):
        return None
    metric = "estimated_cost_rub" if layer == "losses" else "excess"
    quantities = [episode[metric] for episode in analysis["episodes"]]
    return sum(quantities) if all(value is not None for value in quantities) else None


def _archive_layer(web, offices, day, result, scope):
    archive = web.archive
    layer, resource, values = (result[key] for key in ("layer", "resource", "values"))
    ids = set(values)
    if layer == "energy":
        values.update(_archive_energy(archive, ids, resource, result["start"], result["end_exclusive"]))
        return "Расход за период по модельным данным демоархива. Для суммы требуется полный ряд."
    if layer in {"overuse", "losses"}:
        report = web.infrastructure_map.overuse(ids, resource, day.isoformat())
        metric = "estimated_cost_rub" if layer == "losses" else "excess"
        values.update((office_id, row[metric]) for office_id, row in report["offices"].items())
        return "Оценка сверх расчётной базы на сопоставимых днях по данным демоархива."
    if layer == "risk":
        report = web.infrastructure_map.overview(ids, day.isoformat())
        values.update((row["id"], risk * 100) for row in report["offices"]
                      if (risk := row["max_asset_probability"]) is not None)
        return f"Максимальная вероятность отказа единицы оборудования за {report['horizon_days']} дней по модели демоархива."
    if layer == "weather":
        weather = archive._weather(ids, day.isoformat(), (day + timedelta(days=1)).isoformat())
        for office_id in ids:
            climate_id = archive.offices[office_id].climate_point_id
            values[office_id] = weather.get((climate_id, day.isoformat()), (None, None, None))[2]
        return "Среднесуточная температура в климатической точке по модельным данным демоархива."
    if layer == "crews":
        regions = {office["region_id"] for office in offices} if not scope.get("scope_id") else set()
        result["crews"] = _archive_crews(archive, regions)
        return "Координаты баз из демоархива. Для доступа на уровне отделения региональные базы скрыты."
    snapshot = day.isoformat() == web.infrastructure_map.source.date_max
    return _archive_events(archive, values, day, layer, snapshot=snapshot)


def _registry_layer(web, offices, now, result):
    layer, resource, values = (result[key] for key in ("layer", "resource", "values"))
    if layer in RESOURCE_LAYERS:
        for office in offices:
            values[office["id"]] = _ledger_value(web, office, resource, result["start"], result["end_exclusive"], layer)
        if layer == "energy":
            return "Для суммы за период требуется полный ряд подтверждённых показаний без расчётного распределения."
        return "Оценка сверх расчётной базы по подтверждённым показаниям на сопоставимых днях."
    if layer == "incidents":
        counts = web.incidents.open_counts(list(values)) if values else {}
        values.update((office_id, counts.get(office_id, 0)) for office_id in values)
    elif layer == "overdue":
        rows = web.operations.list_work(office_ids=values, as_of=now) if values else ()
        counts = Counter(row["office_id"] for row in rows if row["overdue"])
        values.update((office_id, counts[office_id]) for office_id in values)
    elif layer == "crews":
        points = {office["id"]: web._road_point(office) for office in offices}
        for crew in web.incidents.list_crews(set(points)) if points else ():
            office = points[crew["start_office_id"]]
            result["crews"].append({"id": crew["id"], "name": crew["name"], "office_id": office["id"],
                                    "region_id": office["region_id"], "lat": office["lat"], "lon": office["lon"]})
        return "На карте показаны базовые отделения бригад."
    elif layer == "risk":
        return "Для рабочих отделений нет источника данных об оборудовании для расчёта риска."
    elif layer == "weather":
        return "Для рабочих отделений нет источника погодных данных."
    return None


def _serialize(result):
    for key in ("start", "end_exclusive"):
        if result[key] is not None:
            result[key] = result[key].isoformat()
    result["values"] = {office_id: float(value) if value is not None else None
                        for office_id, value in result["values"].items()}
    return result


def infrastructure_layers(web, query):
    """Resolve the caller's scope and prepare expensive read-only archive calculations."""
    mode = _option(query, "mode", "registry", {"archive", "registry"})
    layer = _option(query, "layer", "energy", LAYERS)
    resource = _option(query, "resource", "electricity", RESOURCE_UNITS)
    dates = query.get("as_of", [None])
    if len(dates) != 1:
        raise ValueError("Укажите одну дату среза.")
    action = "operations.read" if layer in OPERATIONS_LAYERS else "energy.read"
    scope = web._scope_filters(action)
    regions = set(query.get("region", [])) - {""}
    if mode == "archive":
        day = web.infrastructure_map.source.validate_date(dates[0])
        end = min(web.archive.end, day + timedelta(days=1))
        offices = [row for row in web._scoped_offices(action) if row["id"] in web.archive.offices
                   and (not regions or row["region_id"] in regions)]
    else:
        now = web.operations.clock()
        day = now.date()
        end = day
        offices = [row for row in web._scoped_offices(action)
                   if (not regions or row["region_id"] in regions) and web._road_point(row) is not None]

    unit = {"risk": "%", "incidents": "шт.", "overdue": "шт.", "weather": "°C", "losses": "₽"}.get(layer)
    start = end - timedelta(days=WINDOW_DAYS)
    if mode == "archive":
        start = max(start, web.archive.start)
    if layer in {"energy", "overuse"}:
        unit = web.archive.resources[resource] if mode == "archive" else RESOURCE_UNITS[resource]

    result = {"layer": layer, "resource": resource, "source": mode, "unit": unit, "as_of": day.isoformat(),
              "start": start if layer in RESOURCE_LAYERS else None,
              "end_exclusive": end if layer in RESOURCE_LAYERS else None,
              "values": {office["id"]: None for office in offices}, "crews": []}
    if mode == "archive" and layer in RESOURCE_LAYERS:
        return ArchiveResourceLayer(day, result)
    result["note"] = (_archive_layer(web, offices, day, result, scope) if mode == "archive"
                      else _registry_layer(web, offices, now, result))
    return _serialize(result)
