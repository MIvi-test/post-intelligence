"""Closure comparison over a caller-authorized set of archive offices."""

from datetime import date
from math import isfinite

from backend.simulation.analytical import analyze
from backend.simulation.runner import run
from demo.simulation_lab import _snapshot


def compare_scoped_closure(archive, office_ids, payload):
    """Use observed daily visitors and opening hours, with explicit capacity assumptions.

    The caller must resolve and authorize office_ids against the registry first.
    end is exclusive; no extrapolation or imputation is performed.
    """
    ids = list(office_ids)
    if not ids or len(ids) != len(set(ids)) or any(not isinstance(i, str) or i not in archive.offices for i in ids):
        raise ValueError("Область должна содержать известные архивные отделения без повторов.")
    closed = payload.get("office")
    if closed not in ids:
        raise ValueError("Закрываемое отделение должно входить в выбранную область.")
    try:
        start = date.fromisoformat(payload["start"])
        end = date.fromisoformat(payload["end"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Укажите начало и конец периода в формате ГГГГ-ММ-ДД.") from None
    days = (end - start).days
    if days <= 0 or days > 366 or start < archive.start or end > archive.end:
        raise ValueError("Период должен находиться в архиве и составлять от 1 до 366 дней.")
    operators = payload.get("operators")
    service = payload.get("service_per_hour")
    if type(operators) is not int or not 1 <= operators <= 100:
        raise ValueError("Укажите число операторов от 1 до 100 для каждого ОПС.")
    if type(service) not in (int, float) or not isfinite(service) or not 0 < service <= 1000:
        raise ValueError("Укажите положительную скорость обслуживания на оператора в час.")
    shares = payload.get("shares")
    if not isinstance(shares, dict) or any(target not in ids or target == closed for target in shares):
        raise ValueError("Укажите доли перевода только в другие отделения выбранной области.")
    if any(type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= 1 for value in shares.values()) or sum(shares.values()) > 1 + 1e-12:
        raise ValueError("Доли перевода должны быть от 0 до 1, их сумма не больше 1.")

    calendar = archive._calendar(set(ids), start.isoformat(), end.isoformat())
    offices = {}
    for office_id in sorted(ids):
        entries = [row for (office, _), row in calendar.items() if office == office_id]
        if len(entries) != days or any(hours is None or visitors is None for hours, visitors in entries):
            raise ValueError(f"Для {office_id} отсутствуют часы работы или посещения за весь период; расчёт недоступен.")
        hours = float(sum(row[0] for row in entries))
        visitors = sum(row[1] for row in entries)
        if hours <= 0:
            raise ValueError(f"Для {office_id} нет положительного времени работы за период; расчёт недоступен.")
        offices[office_id] = {"visits": visitors, "open_hours": hours, "operators": operators,
                              "service_per_hour": service}

    snapshot = _snapshot("scoped-office-closure", archive.manifest["dataset_id"], [])
    snapshot["period"] = {"start": start.isoformat(), "end": end.isoformat(), "timezone": "local office day"}
    snapshot["calendar"] = {"working_days": days, "hours_per_workday": 24}
    snapshot["inputs"].update(working_days=days, horizon_years=days / 365.25)
    snapshot["units"].update(visits="visits", open_time="hour")
    snapshot["sources"] = [{"id": archive.manifest["dataset_id"], "origin": "archive office_day"}]
    snapshot["data"] = {"offices": offices}
    result = run(snapshot, {"data": {"closures": {closed: shares}}}, analyze)
    result["scope_metadata"] = {
        "office_ids": sorted(ids), "start": start.isoformat(), "end_exclusive": end.isoformat(),
        "dataset_id": archive.manifest["dataset_id"], "source": "office_day.visitor_count, office_day.open_hours",
        "operators_per_office": operators, "service_per_operator_hour": service, "shares": shares,
        "assumptions": "Средний поток за часы работы; M/M/c, одинаковая заданная мощность каждого ОПС. Нераспределённая доля потеряна или отложена.",
    }
    return result
