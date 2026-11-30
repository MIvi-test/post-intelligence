"""Persistent resource ledger for offices created in the registry."""

import re
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from backend.resources.accounting import Meter
from backend.resources.billing import TariffVersion
from backend.resources.repository import RegisteredMeter
from backend.resources.service import calculate_charges, office_tariffs, register_tariff


RESOURCE_UNITS = {"electricity": "kWh", "heat": "Gcal", "water": "m3", "gas": "m3"}


def period_date(value, office):
    return datetime.combine(date.fromisoformat(value), time.min, ZoneInfo(office["timezone"]))


def _unit(resource):
    if not isinstance(resource, str) or resource not in RESOURCE_UNITS:
        raise ValueError("Выберите электричество, тепло, воду или газ.")
    return RESOURCE_UNITS[resource]


def _meter(office, resource, payload, meter_id):
    serial = payload.get("serial")
    if not isinstance(serial, str) or not 1 <= len(serial.strip()) <= 80:
        raise ValueError("Введите серийный номер длиной от 1 до 80 символов.")
    installed_at = period_date(payload["installed_at"], office)
    meter = Meter(id=meter_id, office_id=office["id"], resource=resource,
                  unit=_unit(resource), installed_at=installed_at)
    return RegisteredMeter(meter, serial.strip())


def _tariff(office, resource, payload, tariff_id):
    unit = _unit(resource)
    start = period_date(payload["tariff_start"], office)
    end = period_date(payload["tariff_end"], office)
    raw_rate = payload["rate"]
    if not isinstance(raw_rate, str) or not re.fullmatch(r"[0-9]{1,6}(?:[.,][0-9]{1,6})?", raw_rate):
        raise ValueError("Введите ставку в рублях за единицу ресурса.")
    rate = Decimal(raw_rate.replace(",", "."))
    if rate > 100_000:
        raise ValueError("Ставка должна быть от 0 до 100 000 ₽ с точностью до 6 знаков.")
    return TariffVersion(id=tariff_id, version=1, start=start, end=end, rate=rate, resource=resource,
                         unit=unit, office_id=office["id"], vat_included=payload.get("vat_included"),
                         source="office_registry")


def configure(store, office, payload):
    resource = payload.get("resource", "electricity")
    _unit(resource)
    key = f"{office['id']}/{resource}"
    meter = _meter(office, resource, payload, key)
    tariff = _tariff(office, resource, payload, key)
    with store.transaction():
        if any(entry.meter.resource == resource for entry in store.meters(office["id"])):
            raise ValueError("Для этого ресурса уже настроен счётчик.")
        store.register_meter(meter)
        register_tariff(store, tariff)


def replace_meter(store, office, payload):
    previous_id = payload.get("meter_id")
    with store.transaction():
        previous = next((entry for entry in store.meters(office["id"]) if entry.meter.id == previous_id), None)
        if previous is None:
            raise ValueError("Выберите счётчик этого отделения.")
        resource = previous.meter.resource
        meter = _meter(office, resource, payload, f"{office['id']}/{resource}/{uuid4().hex}")
        store.replace_meter(previous_id, meter)


def change_tariff(store, office, payload):
    resource = payload.get("resource")
    _unit(resource)
    tariff = _tariff(office, resource, payload, f"{office['id']}/{resource}/{uuid4().hex}")
    with store.transaction():
        if not any(entry.meter.resource == resource for entry in store.meters(office["id"])):
            raise ValueError("Сначала настройте счётчик этого ресурса.")
        periods = [item for item in office_tariffs(store, office["id"]) if item.resource == resource]
        same_period = next((item for item in periods if item.start == tariff.start and item.end == tariff.end), None)
        if same_period is not None:
            register_tariff(store, replace(tariff, id=same_period.id))
            return
        previous = next((item for item in periods if item.start < tariff.start < item.end), None)
        if previous:
            if tariff.end < previous.end:
                raise ValueError("Новый тариф должен покрывать оставшийся срок прежнего тарифа.")
            register_tariff(store, replace(previous, end=tariff.start))
        register_tariff(store, tariff)


def calculate(store, office, payload):
    start = period_date(payload["start"], office)
    end = period_date(payload["end"], office)
    if not 0 < (end.date() - start.date()).days <= 366:
        raise ValueError("Выберите период положительной длительности до 366 дней.")
    if not store.meters(office["id"]):
        raise ValueError("Сначала настройте счётчик и тариф.")
    return calculate_charges(store, office_id=office["id"], region_id=office["region_id"],
                             start=start, end=end, timezone_name=office["timezone"])
