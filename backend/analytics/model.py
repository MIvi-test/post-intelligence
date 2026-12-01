"""Internal observation types shared by the analytics calculations."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class Office:
    id: str
    region_id: str
    group_id: str
    kind: str
    heating: str
    area_m2: Decimal | None
    heated_area_m2: Decimal | None
    climate_point_id: str | None
    timezone: str


@dataclass(frozen=True)
class Observation:
    office_id: str
    day: date
    resource: str
    unit: str
    quantity: Decimal | None
    variable_cost: Decimal | None
    quality: str
    tariff_id: str | None
    open_hours: Decimal | None
    visitors: int | None
    hdd: Decimal | None = None
    cdd: Decimal | None = None
    unit_rate: Decimal | None = None
    temperature_c: Decimal | None = None


@dataclass(frozen=True)
class HourlyObservation:
    office_id: str
    day: date
    start: datetime
    end: datetime
    quantity: Decimal | None
    unit: str
    is_open: bool | None
    quality: str
    unit_rate: Decimal | None = None
    tariff_id: str | None = None
