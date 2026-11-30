"""Save a manually checked receipt and the exact accounting snapshot used to compare it."""

import json
import re
from decimal import Decimal

from backend.database import install_schema
from demo.office_energy import RESOURCE_UNITS, calculate


_SCHEMA = """
CREATE TABLE IF NOT EXISTS receipt_comparison (
    office_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    calculation_id TEXT NOT NULL REFERENCES charge_calculation(id),
    actor TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    inputs JSONB NOT NULL,
    comparison JSONB NOT NULL,
    PRIMARY KEY(office_id, request_id)
);
CREATE INDEX IF NOT EXISTS receipt_comparison_office_time
    ON receipt_comparison(office_id, recorded_at DESC, request_id);
"""
_RESULT_COLUMNS = "request_id, calculation_id, actor, recorded_at, inputs, comparison"


class ReceiptConflict(ValueError):
    """An idempotency key has already been used with different receipt values."""


def _amount(raw, label, places):
    if not isinstance(raw, str) or not re.fullmatch(rf"[0-9]{{1,12}}(?:[,.][0-9]{{1,{places}}})?", raw):
        raise ValueError(f"Введите {label} без разделителей разрядов, до {places} знаков после запятой.")
    return format(Decimal(raw.replace(",", ".")).normalize(), "f")


def _inputs(payload):
    resource = payload.get("resource")
    if not isinstance(resource, str) or resource not in RESOURCE_UNITS:
        raise ValueError("Выберите ресурс.")
    basis = payload.get("amount_basis")
    if basis not in ("variable", "total"):
        raise ValueError("Укажите, какую сумму подтверждаете.")
    source = payload.get("source", "manual")
    if source not in ("manual", "ocr"):
        raise ValueError("Укажите источник значений квитанции.")
    if payload.get("confirmed") is not True:
        raise ValueError("Подтвердите ручную сверку с квитанцией.")
    return {"resource": resource, "start": payload["start"], "end": payload["end"], "amount_basis": basis,
            "quantity": _amount(payload["quantity"], "объём", 6), "source": source,
            "amount_rub": _amount(payload["amount_rub"], "сумму в рублях", 2)}


def _delta(reported, computed):
    return format(Decimal(reported) - Decimal(computed), "f") if computed is not None else None


class ReceiptComparisons:
    def __init__(self, ledger):
        self.ledger = ledger
        install_schema(ledger.db, _SCHEMA)

    def list_for_office(self, office_id):
        return self.ledger.db.execute(
            f"""SELECT {_RESULT_COLUMNS} FROM receipt_comparison
                WHERE office_id = %s ORDER BY recorded_at DESC, request_id LIMIT 20""",
            (office_id,),
        ).fetchall()

    def save(self, office, payload, actor):
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
            raise ValueError("Неверный идентификатор запроса сверки.")
        inputs = _inputs(payload)
        office_id = office["id"]
        with self.ledger.transaction():
            prior = self.ledger.db.execute(
                f"SELECT {_RESULT_COLUMNS} FROM receipt_comparison WHERE office_id = %s AND request_id = %s",
                (office_id, request_id),
            ).fetchone()
            if prior is not None:
                if prior["inputs"] != inputs:
                    raise ReceiptConflict("Этот запрос уже использован для другой сверки.")
                return prior
            snapshot = calculate(self.ledger, office, inputs)
            charge = next((row for row in snapshot["resources"] if row["resource"] == inputs["resource"]), None)
            if charge is None:
                raise ValueError("Сначала настройте прибор выбранного ресурса.")
            variable = charge["variable_charge_rub"]
            result = {
                "unit": charge["unit"], "quantity": charge["quantity"], "variable_charge_rub": variable,
                "estimated": charge["estimated"], "quantity_delta": _delta(inputs["quantity"], charge["quantity"]),
                "amount_delta_rub": _delta(inputs["amount_rub"], variable) if inputs["amount_basis"] == "variable" else None,
            }
            return self.ledger.db.execute(
                f"""INSERT INTO receipt_comparison (office_id, request_id, calculation_id, actor, inputs, comparison)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb) RETURNING {_RESULT_COLUMNS}""",
                (office_id, request_id, snapshot["id"], actor, json.dumps(inputs), json.dumps(result)),
            ).fetchone()
