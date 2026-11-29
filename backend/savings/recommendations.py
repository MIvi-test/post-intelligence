"""Build explainable ECO-01 cards from the energy analytics results."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


RULE_VERSION = "eco-recommendations/1"
ZERO = Decimal(0)


@dataclass(frozen=True)
class EvidenceRef:
    dataset_id: str | None
    source: str
    model_version: str | None
    episode_id: str | None
    office_id: str | None
    resource: str | None
    start: date | str | None
    end_exclusive: date | str | None
    tariff_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Action:
    hypothesis: str
    checks: tuple[str, ...]
    limitations: tuple[str, ...]


_WATER = _Action(
    "Утечка или изменение режима водопотребления",
    ("Проверить прибор, работы на водопроводе, уборку и график использования воды",
     "Снять частые показания на интервале без обычного водопотребления"),
    ("Локализовать причину до ремонта. Сохранять доступность и санитарные условия.",),
)
_ELECTRICITY = _Action(
    "Дополнительная нагрузка, изменение режима работы или неисправность оборудования",
    ("Сверить расход с графиком, посещаемостью, показаниями и перечнем оборудования",
     "Проверить почасовой профиль и измерить мощность отдельных нагрузок"),
    ("Согласовать работы с эксплуатацией. Сохранить питание критичного оборудования.",),
)
_HEATING = _Action(
    "Изменение режима отопления, состояния здания или теплового оборудования",
    ("Уточнить назначение ресурса, сверить градусо-дни, график, показания и температуру помещений",
     "Проверить настройки и состояние оборудования с ответственным специалистом"),
    ("Сохранить нормативный для объекта микроклимат и безопасную эксплуатацию.",),
)
_NIGHT = _Action(
    "Часть ночной нагрузки может относиться к оборудованию вне утверждённого графика",
    ("Сверить фактические часы открытия и закрытия и почасовые показания",
     "Измерить мощность отдельных нагрузок и согласовать режим эксплуатации"),
    ("Сохранить питание пожарных, охранных и других критичных систем и оборудования.",),
)
_GENERIC = _Action(
    "Изменение режима потребления или качества данных",
    ("Проверить единицу, версию показаний, календарь и назначение ресурса",),
    ("Согласовать действия с ответственным специалистом.",),
)


def _recommendation_action(resource: str | None, *, night: bool) -> _Action:
    if night:
        return _NIGHT
    if resource in ("water", "sewer"):
        return _WATER
    if resource == "electricity":
        return _ELECTRICITY
    if resource in ("heat", "gas"):
        return _HEATING
    return _GENERIC


def _field(record, key):
    return record[key] if isinstance(record, Mapping) else getattr(record, key)


def _decimal(value) -> Decimal | None:
    if value is None:
        return None
    if type(value) not in (str, int, Decimal):
        raise ValueError("evidence quantities and amounts must be decimal values")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("invalid decimal value in recommendation evidence") from error
    if not number.is_finite() or number < 0:
        raise ValueError("evidence quantities and amounts must be finite and nonnegative")
    return number


def _missing(code, required, blocks):
    return {"code": code, "required": required, "blocks": blocks}


def _missing_economics():
    return [
        _missing("avoidable_share", "Проверенная причина и устранимая доля расхода при безопасном режиме",
                 ("expected_savings",)),
        _missing("capex_opex_and_annual_effect", "Смета, изменение эксплуатационных расходов и годовой эффект",
                 ("payback",)),
        _missing("postperiod_measurements", "Подтверждённые показания после действия и сопоставимая замороженная база",
                 ("confirmed_savings",)),
    ]


def _economics():
    return {"capex_rub": None, "annual_opex_delta_rub": None, "payback_months": None}


def _effect(quantity=None, amount=None):
    # Scale the evaluated residual uniformly; changes to its time profile are a separate scenario.
    scenario = None if quantity is None else {
        "kind": "conditional_period_scenario",
        "assumption": ("Устранимая доля оценённого остатка от 0 до 100% при той же структуре по интервалам и ставках."),
        "quantity": {"min": ZERO, "max": quantity},
        "variable_cost_rub": None if amount is None else {"min": ZERO, "max": amount},
    }
    return {"scenario": scenario, "expected_savings": None, "confirmed_savings": None}


def _period(analysis, *, night):
    if night:
        return analysis.get("start"), analysis.get("end_exclusive")
    period = analysis.get("period", {})
    return period.get("start"), period.get("end")


def _episode_card(
    analysis, *, dataset_id, night, start, end, episode_id, episode_status, quantity, baseline,
    excess, amount, tariff_ids, quality,
):
    office_id, resource, unit = (analysis.get(key) for key in ("office_id", "resource", "unit"))
    source = "closed_hour_anomalies" if night else "daily_anomalies"
    version = analysis.get("model_version")
    action = _recommendation_action(resource, night=night)
    tariff_ids = tuple(sorted(set(tariff_ids)))
    amount = _decimal(amount) if tariff_ids else None
    quantity, baseline, excess = _decimal(quantity), _decimal(baseline), _decimal(excess)
    missing_data = _missing_economics()
    if amount is None:
        missing_data.append(_missing("variable_tariff", "Действующая переменная ставка на весь эпизод, единица и НДС",
                                     ("residual_cost", "monetary_scenario")))
    follow_up = (
        "Проверить, сохраняется ли отклонение по актуальным показаниям, и найти источник нагрузки."
        if episode_status == "active_at_window_end"
        else "Сверить журнал работ и показания после эпизода, затем проверить наличие отклонения."
    )
    calculation = ("Σ по дням max(0, Σ по закрытым часам (расход − база) × ставка)"
                   if night else "Σ по дням max(0, расход − база) × переменная ставка")
    return {
        "id": f"{source}/{episode_id}",
        "rule_version": RULE_VERSION, "status": "potential",
        "office_id": office_id, "resource": resource, "unit": unit, "asset_id": None,
        "period": {"start": start, "end_exclusive": end},
        "episode_status": episode_status, "owner_role": "operations",
        "hypothesis": action.hypothesis,
        "action": {"summary": follow_up, "checks": action.checks},
        "observation": {
            "quantity": quantity, "baseline": baseline, "excess": excess, "residual_cost_rub": amount,
            "calculation": calculation,
            "quality": tuple(sorted(set(quality))),
            "confidence": "historical_model_signal",
            "validation": dict(analysis["validation"]) if "validation" in analysis else None,
            "historical_coverage": dict(analysis["coverage"]) if night and "coverage" in analysis else None,
        },
        "effect": _effect(excess, amount), "economics": _economics(),
        "evidence": (EvidenceRef(dataset_id, source, version, episode_id, office_id, resource,
                                  start, end, tariff_ids),),
        "missing_data": missing_data,
        "limitations": action.limitations + (
            "Границы оценки относятся к историческому окну и не прогнозируют эффект на год.",
            "Суточная и почасовая оценки одного ресурса на пересекающихся интервалах могут описывать один расход.",
            "Договорные начисления и налоговый режим проверяются отдельно.",
        ),
    }


def _measurement_card(analysis, *, dataset_id, night, reason, problem_days):
    office_id, resource, unit = (analysis.get(key) for key in ("office_id", "resource", "unit"))
    source = "closed_hour_anomalies" if night else "daily_anomalies"
    start, end = _period(analysis, night=night)
    if night:
        required = "Почасовые показания, местные часы работы и сопоставимые закрытые часы до периода анализа"
        checks = ("Проверить наличие всех часовых интервалов и точные границы рабочего графика",
                  "Собрать историю закрытых интервалов до периода оценки")
    else:
        required = "Проверенные показания, сопоставимая история и факторы расхода на тех же датах"
        checks = ("Проверить пропуски, дубли, единицы и границы показаний",
                  "Сверить доступность графика, посещаемости и, где применимо, метеоданных")
    action = _recommendation_action(resource, night=night)
    return {
        "id": f"measurement/{source}/{office_id}/{resource}/{start}/{end}",
        "rule_version": RULE_VERSION, "status": "needs_measurement", "reason": reason,
        "office_id": office_id, "resource": resource, "unit": unit, "asset_id": None,
        "period": {"start": start, "end_exclusive": end},
        "owner_role": "operations",
        "hypothesis": None,
        "action": {"summary": "Восстановить входные данные и повторить оценку.", "checks": checks},
        "observation": {"problem_days": problem_days},
        "effect": _effect(), "economics": _economics(),
        "evidence": (EvidenceRef(dataset_id, source, analysis.get("model_version"), None,
                                  office_id, resource, start, end),),
        "missing_data": [_missing("comparable_observations", required,
                                  ("anomaly_assessment", "expected_savings"))] + _missing_economics(),
        "limitations": action.limitations,
    }


def recommend_daily(analysis: dict, *, dataset_id: str | None = None) -> list[dict]:
    """Interpret daily anomaly evidence and flag incomplete assessment coverage."""
    cards = []
    days = analysis.get("days", ())
    for episode in analysis.get("episodes", ()):
        start, end = episode["start"], episode["end"]
        quality = [row["quality"] for row in days if start <= row["day"] < end and row.get("quality")]
        cards.append(_episode_card(
            analysis, dataset_id=dataset_id, night=False, start=start, end=end, episode_id=episode["id"],
            episode_status="active_at_window_end" if episode["active"] else "historical",
            quantity=episode["observed"], baseline=episode["expected"], excess=episode["excess"],
            amount=episode["estimated_cost_rub"], tariff_ids=episode["tariff_ids"], quality=quality,
        ))
    status = analysis.get("status")
    warnings = analysis.get("warnings", ())
    insufficient = sum(row.get("baseline_method") == "comparable_day_median" or row.get("expected") is None
                       for row in days if row.get("observed") is not None)
    applicable = analysis.get("reason") != "resource is not applicable for this office"
    if applicable and (warnings or insufficient or status in ("unavailable", "low_confidence")):
        cards.append(_measurement_card(
            analysis, dataset_id=dataset_id, night=False,
            reason=analysis.get("reason") or "incomplete_observation_or_baseline",
            problem_days=len(warnings) + insufficient,
        ))
    return cards


def recommend_night(analysis: dict, *, dataset_id: str | None = None) -> list[dict]:
    """Interpret closed-hour anomaly evidence for the requested office."""
    cards = []
    for episode in analysis.get("episodes", ()):
        start, end = _field(episode, "start"), _field(episode, "end_exclusive")
        episode_id = f"{analysis.get('office_id')}/electricity/{start}"
        status = _field(episode, "status")
        cards.append(_episode_card(
            analysis, dataset_id=dataset_id, night=True, start=start, end=end, episode_id=episode_id,
            episode_status="active_at_window_end" if status == "active" else status,
            quantity=_field(episode, "quantity"), baseline=_field(episode, "expected_quantity"),
            excess=_field(episode, "extra_quantity"), amount=_field(episode, "extra_cost_rub"),
            tariff_ids=_field(episode, "tariff_ids"), quality=_field(episode, "quality"),
        ))
    reason = analysis.get("reason")
    if reason != "office_has_no_closed_hours" and analysis.get("status") in (
        "partial", "unavailable", "insufficient_history",
    ):
        coverage = analysis.get("coverage", {})
        days_expected, days_comparable = coverage.get("days_expected"), coverage.get("days_comparable")
        cards.append(_measurement_card(
            analysis, dataset_id=dataset_id, night=True, reason=reason,
            problem_days=None if days_expected is None or days_comparable is None else days_expected - days_comparable,
        ))
    return cards
