"""Persistent electricity ledger for offices created in the registry."""

import re
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from backend.resources.accounting import Meter
from backend.resources.billing import TariffVersion
from backend.resources.repository import RegisteredMeter
from backend.resources.service import calculate_charges, register_tariff


def period_date(value, office):
    return datetime.combine(date.fromisoformat(value), time.min, ZoneInfo(office["timezone"]))


def configure(store, office, payload):
    serial = payload["serial"]
    if not isinstance(serial, str) or not 1 <= len(serial.strip()) <= 80:
        raise ValueError("Введите серийный номер длиной от 1 до 80 символов.")
    installed_at = period_date(payload["installed_at"], office)
    tariff_start = period_date(payload["tariff_start"], office)
    tariff_end = period_date(payload["tariff_end"], office)
    raw_rate = payload["rate"]
    if not isinstance(raw_rate, str) or not re.fullmatch(r"[0-9]{1,6}(?:[.,][0-9]{1,6})?", raw_rate):
        raise ValueError("Введите ставку в рублях за кВт·ч.")
    rate = Decimal(raw_rate.replace(",", "."))
    if rate > 100_000:
        raise ValueError("Ставка должна быть от 0 до 100 000 ₽/кВт·ч с точностью до 6 знаков.")
    office_id = office["id"]
    meter = Meter(id=f"{office_id}/electricity", office_id=office_id, resource="electricity",
                  unit="kWh", installed_at=installed_at)
    tariff = TariffVersion(id=f"{office_id}/electricity", version=1, start=tariff_start, end=tariff_end,
                           rate=rate, resource="electricity", unit="kWh", office_id=office_id,
                           vat_included=payload.get("vat_included"), source="office_registry")
    with store.transaction():
        if store.meters(office_id):
            raise ValueError("Для отделения уже настроен учёт электроэнергии.")
        store.register_meter(RegisteredMeter(meter, serial.strip()))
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
