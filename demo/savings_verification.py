"""Evaluate and freeze the post-period of an approved maintenance work."""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from backend.analytics.anomalies import analyze_anomalies
from backend.database import install_schema, write_transaction
from backend.savings.finance import PairedDay, paired_savings
from demo.energy_workflow import _encode


_SCHEMA = """
CREATE TABLE IF NOT EXISTS operations_savings (
    work_id TEXT PRIMARY KEY REFERENCES operations_work (id),
    office_id TEXT NOT NULL,
    resource TEXT NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    assessment JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS operations_savings_scope
    ON operations_savings (office_id, resource, period_start, period_end);
"""


def _day(value):
    if not isinstance(value, str):
        raise ValueError("Укажите даты в формате ГГГГ-ММ-ДД.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Укажите даты в формате ГГГГ-ММ-ДД.") from exc
    if parsed.isoformat() != value:
        raise ValueError("Укажите даты в формате ГГГГ-ММ-ДД.")
    return parsed


def _assessment_period(work, history, office, payload):
    if work["status"] != "verified":
        raise ValueError("Оценка доступна после подтверждения выполнения работы.")
    completed = next(event for event in reversed(history) if event["status"] == "completed")
    timestamp = completed["recorded_at"]
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp)
    completed_on = timestamp.astimezone(ZoneInfo(office["timezone"])).date()
    intervention = _day(payload.get("intervention_date"))
    if intervention > completed_on:
        raise ValueError("Дата вмешательства не может быть позже регистрации выполнения.")
    return intervention, completed_on


def _rate(archive, tariff_id):
    tariff = archive.rates.get(tariff_id)
    if not tariff or tariff.get("vat_mode") not in {"gross", "gross_assumed", "net"}:
        return None, None
    try:
        rate = Decimal(str(tariff["unit_rate"]))
    except (KeyError, InvalidOperation, TypeError, ValueError):
        return None, None
    if not rate.is_finite() or rate < 0:
        return None, None
    return rate, tariff["vat_mode"]


def _synthetic_result(archive, office, resource, intervention, start, end):
    if office["id"] not in archive.offices or not archive.start <= intervention < end <= archive.end:
        raise ValueError("Для этих дат и ОПС нет синтетических данных.")
    archive_office = archive.offices[office["id"]]
    history_start = max(archive.start, date.fromordinal(max(1, intervention.toordinal() - 730)))
    observations = list(archive.daily(resource, [archive_office], history_start, end))
    if not observations:
        raise ValueError("В архиве нет суточного ряда для выбранного ресурса.")
    modeled = analyze_anomalies(observations, intervention, end)
    # The model is frozen at intervention even when the requested post-period begins later.
    pairs = []
    for row in modeled["days"]:
        if row["day"] < start:
            continue
        if row["baseline_method"] not in {"weather_adjusted", "activity_adjusted"}:
            continue
        rate, vat_mode = _rate(archive, row["tariff_id"])
        pairs.append(PairedDay(
            row["day"], resource, archive.resources[resource], row["expected"], row["observed"],
            rate, current_tax_basis=vat_mode, current_tariff_id=row["tariff_id"],
        ))
    estimate = paired_savings(pairs, start=start, end=end, resource=resource, unit=archive.resources[resource])
    return {
        "source": "synthetic",
        "source_detail": archive.evidence(),
        "baseline": {
            "method": "pre_intervention_daily_regression",
            "model_version": modeled["model_version"],
            "training": modeled["training"],
            "validation": modeled["validation"],
        },
        "start": start,
        "end": end,
        "unit": estimate["unit"],
        "baseline_quantity": estimate["baseline_quantity"],
        "actual_quantity": estimate["post_quantity"],
        "quantity_savings": estimate["quantity_savings"],
        "variable_savings_rub": estimate["variable_savings_rub"],
        "tariff_effect_rub": None,
        "bill_change_rub": None,
        "coverage": estimate["coverage"],
        "series": estimate["daily"],
    }


def _month_result(archive, imports, office, resource, intervention, payload):
    saved = imports.get(payload.get("import_token"))
    if saved["office_id"] != office["id"]:
        raise LookupError("Импорт не найден для этого ОПС.")
    report = saved["report"]
    if (
        saved["mode"] != "monthly" or report["resource"] != resource
        or not saved["receipt"].get("applied")
        or report["source"]["data_origin"] != "uploaded_unverified"
        or not report.get("reference") or not report.get("current")
    ):
        raise ValueError("Выберите подтверждённый пользовательский импорт месячных показаний этого ресурса.")
    reference, current = report["reference"], report["current"]
    ref_start, ref_end = _day(reference["start"]), _day(reference["end_exclusive"])
    start, end = _day(current["start"]), _day(current["end_exclusive"])
    if ref_end > intervention or start <= intervention:
        raise ValueError("Базовый месяц должен закончиться до вмешательства, постпериод — начаться после него.")
    def full_month(left, right):
        return left.day == 1 and right.day == 1 and (right.year * 12 + right.month) == (left.year * 12 + left.month + 1)

    if (not full_month(ref_start, ref_end) or not full_month(start, end)
            or ref_start.year == start.year or ref_start.month != start.month
            or (ref_end - ref_start) != (end - start)):
        raise ValueError("Для сопоставимости выберите одинаковые календарные месяцы разных лет.")
    context = payload.get("comparability_note")
    if not isinstance(context, str) or not context.strip() or len(context) > 600:
        raise ValueError("Опишите сопоставимость погоды, режима работы и посещаемости, а также другие изменения.")
    baseline = Decimal(reference["quantity"]) if reference["quantity"] is not None else None
    actual = Decimal(current["quantity"]) if current["quantity"] is not None else None
    saving = baseline - actual if baseline is not None and actual is not None else None
    current_ids, prior_ids = current["tariff_ids"], reference["tariff_ids"]
    current_rate, current_basis = _rate(archive, current_ids[0]) if len(current_ids) == 1 else (None, None)
    prior_rate, prior_basis = _rate(archive, prior_ids[0]) if len(prior_ids) == 1 else (None, None)
    variable = saving * current_rate if saving is not None and current_rate is not None else None
    tariff_effect = (
        baseline * (current_rate - prior_rate)
        if variable is not None and prior_rate is not None and current_basis == prior_basis else None
    )
    return {
        "source": "approved_import",
        "source_detail": {
            "import_token": saved["token"], "import_saved_at": saved["saved_at"],
            "readings": report["source"]["readings"], "tariffs": report["source"]["tariffs"],
            "current_tariff_ids": current_ids, "baseline_tariff_ids": prior_ids,
            "current_rate": current_rate, "baseline_rate": prior_rate,
            "current_tax_basis": current_basis, "baseline_tax_basis": prior_basis,
        },
        "baseline": {
            "method": "same_calendar_month",
            "model_version": "same-month-v1",
            "start": ref_start,
            "end": ref_end,
            "calculation_id": reference["calculation_id"],
            "comparability_note": context.strip(),
        },
        "actual_calculation_id": current["calculation_id"],
        "start": start,
        "end": end,
        "unit": report["unit"],
        "baseline_quantity": baseline,
        "actual_quantity": actual,
        "quantity_savings": saving,
        "variable_savings_rub": variable,
        "tariff_effect_rub": tariff_effect,
        "bill_change_rub": tariff_effect - variable if tariff_effect is not None else None,
    }


class SavingsVerification:
    def __init__(self, database):
        self.db = database.connect()
        try:
            install_schema(self.db, _SCHEMA)
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def get(self, work_id):
        row = self.db.execute(
            "SELECT assessment FROM operations_savings WHERE work_id=%s", (work_id,),
        ).fetchone()
        return row["assessment"] if row else None

    def save(self, work, history, office, payload, *, archive, import_history, actor):
        intervention, completed_on = _assessment_period(work, history, office, payload)
        resource = payload.get("resource")
        if not isinstance(resource, str) or resource not in archive.resources:
            raise ValueError("Выберите ресурс для оценки.")
        source = payload.get("source")
        if source == "approved_import":
            result = _month_result(archive, import_history, office, resource, intervention, payload)
        elif source == "synthetic":
            start, end = _day(payload.get("start")), _day(payload.get("end"))
            if not intervention < start < end or (end - intervention).days > 366:
                raise ValueError("Выберите постпериод после дня вмешательства в пределах 366 дней.")
            result = _synthetic_result(archive, office, resource, intervention, start, end)
        else:
            raise ValueError("Выберите источник измерений.")
        result.update({
            "work_id": work["id"], "work_version": work["version"], "office_id": office["id"],
            "resource": resource, "intervention_date": intervention, "completed_on": completed_on,
            "assessed_by": actor, "currency": "RUB", "cost_scope": "variable_component",
        })
        if result["quantity_savings"] is None:
            return {**result, "status": "insufficient_data"}
        if source == "synthetic":
            return {**result, "status": "demonstration"}
        result["status"] = "assessed"
        serialized = json.dumps(result, ensure_ascii=False, default=_encode, allow_nan=False)
        with write_transaction(self.db):
            existing = self.get(work["id"])
            if existing is not None:
                prior = {key: value for key, value in existing.items() if key != "assessed_by"}
                proposed = {key: value for key, value in json.loads(serialized).items() if key != "assessed_by"}
                if prior != proposed:
                    raise ValueError("Оценка для этой работы уже сохранена.")
                return existing
            overlap = self.db.execute(
                """SELECT 1 FROM operations_savings WHERE office_id=%s AND resource=%s
                   AND period_start < %s AND period_end > %s LIMIT 1""",
                (office["id"], resource, result["end"], result["start"]),
            ).fetchone()
            if overlap:
                raise ValueError("Этот ресурс и постпериод уже учтены в оценке другой работы ОПС.")
            self.db.execute(
                """INSERT INTO operations_savings
                   (work_id, office_id, resource, period_start, period_end, assessment)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
                (work["id"], office["id"], resource, result["start"], result["end"], serialized),
            )
        return json.loads(serialized)

    def list_for_offices(self, office_ids, resource, start, end):
        """Return frozen assessments on verified works within an authorized window."""
        if not office_ids:
            return []
        rows = self.db.execute(
            """SELECT s.assessment, w.title, w.planned_day FROM operations_savings AS s
               JOIN operations_work AS w ON w.id = s.work_id AND w.office_id = s.office_id
               WHERE s.office_id = ANY(%s) AND s.resource = %s AND w.status = 'verified'
                 AND s.period_start >= %s AND s.period_end <= %s""",
            (office_ids, resource, start, end),
        ).fetchall()
        return [{**row["assessment"], "work_title": row["title"], "planned_day": row["planned_day"]} for row in rows]
