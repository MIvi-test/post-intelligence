"""Decimal calculations for annual scenarios and matched postperiod evidence."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal


ZERO = Decimal(0)
ONE = Decimal(1)
MONTHS_PER_YEAR = 12
VERSION = "savings-finance/1"


def _number(value, field: str, *, signed: bool = False) -> Decimal:
    if not (type(value) is int or isinstance(value, Decimal)):
        raise ValueError(f"{field} must be a finite Decimal or integer")
    value = Decimal(value)
    if not value.is_finite() or (not signed and value < ZERO):
        qualifier = "finite" if signed else "finite and nonnegative"
        raise ValueError(f"{field} must be {qualifier}")
    return value


def _optional_number(value, field: str, *, signed: bool = False) -> Decimal | None:
    return None if value is None else _number(value, field, signed=signed)


def annual_scenario(
    *,
    area: Decimal,
    annual_intensity: Decimal,
    rate: Decimal,
    reduction: Decimal,
    capex: Decimal | None = None,
    annual_opex_delta: Decimal | None = None,
) -> dict:
    """Evaluate explicit annual inputs at one constant variable rate.

    A positive OPEX delta is an added recurring cost. Unknown economics stay
    unknown. Payback is a simple undiscounted comparison in months.
    """
    area = _number(area, "area")
    annual_intensity = _number(annual_intensity, "annual_intensity")
    rate = _number(rate, "rate")
    reduction = _number(reduction, "reduction")
    capex = _optional_number(capex, "capex")
    annual_opex_delta = _optional_number(annual_opex_delta, "annual_opex_delta", signed=True)
    if area == ZERO:
        raise ValueError("area must be positive")
    if reduction > ONE:
        raise ValueError("reduction must be at most 1")

    baseline = area * annual_intensity
    quantity_savings = baseline * reduction
    post = baseline - quantity_savings
    gross_savings = quantity_savings * rate
    net_savings = gross_savings - annual_opex_delta if annual_opex_delta is not None else None

    missing = []
    if capex is None:
        missing.append("capex")
    if annual_opex_delta is None:
        missing.append("annual_opex_delta")

    if quantity_savings == ZERO:
        payback_reason = "zero_resource_reduction"
    elif net_savings is not None and net_savings <= ZERO:
        payback_reason = "nonpositive_net_savings"
    elif missing:
        payback_reason = "missing_cost_inputs"
    else:
        payback_reason = None
    payback = (capex * MONTHS_PER_YEAR / net_savings) if payback_reason is None else None

    return {
        "model_version": VERSION,
        "status": "scenario",
        "currency": "RUB",
        "cost_scope": "variable_component",
        "inputs": {
            "area": area,
            "annual_intensity": annual_intensity,
            "rate": rate,
            "reduction": reduction,
            "capex_rub": capex,
            "annual_opex_delta_rub": annual_opex_delta,
        },
        "baseline_annual_quantity": baseline,
        "post_annual_quantity": post,
        "annual_quantity_savings": quantity_savings,
        "baseline_annual_variable_cost_rub": baseline * rate,
        "post_annual_variable_cost_rub": post * rate,
        "gross_annual_savings_rub": gross_savings,
        "net_annual_savings_rub": net_savings,
        "payback_months": payback,
        "payback_unavailable_reason": payback_reason,
        "missing_data": missing,
    }


@dataclass(frozen=True)
class PairedDay:
    day: date
    resource: str
    unit: str
    baseline_quantity: Decimal | None
    post_quantity: Decimal | None
    current_rate: Decimal | None
    prior_rate: Decimal | None = None
    current_tax_basis: str | None = None
    prior_tax_basis: str | None = None
    current_tariff_id: str | None = None
    prior_tariff_id: str | None = None


def _normalized_basis(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty label")
    return value.strip()


def _paired_row(day: date, source: PairedDay | None) -> dict:
    if source is None:
        return {"day": day, "issues": ("missing_paired_day",)}

    baseline = _optional_number(source.baseline_quantity, "baseline_quantity")
    post = _optional_number(source.post_quantity, "post_quantity")
    rate = _optional_number(source.current_rate, "current_rate")
    prior = _optional_number(source.prior_rate, "prior_rate")
    current_tax_basis = _normalized_basis(source.current_tax_basis, "current_tax_basis")
    prior_tax_basis = _normalized_basis(source.prior_tax_basis, "prior_tax_basis")

    issues = []
    for value, code in (
        (baseline, "missing_baseline_quantity"),
        (post, "missing_post_quantity"),
        (rate, "missing_current_rate"),
        (current_tax_basis, "missing_current_tax_basis"),
        (prior, "missing_prior_rate"),
        (prior_tax_basis, "missing_prior_tax_basis"),
    ):
        if value is None:
            issues.append(code)

    quantity = baseline - post if baseline is not None and post is not None else None
    physical = quantity * rate if quantity is not None and rate is not None and current_tax_basis else None
    same_tax = current_tax_basis is not None and current_tax_basis == prior_tax_basis
    if current_tax_basis is not None and prior_tax_basis is not None and not same_tax:
        issues.append("incompatible_prior_tax_basis")
    tariff_effect = baseline * (rate - prior) if physical is not None and prior is not None and same_tax else None
    bill_change = tariff_effect - physical if tariff_effect is not None else None

    return {
        "day": day,
        "baseline_quantity": baseline,
        "post_quantity": post,
        "quantity_savings": quantity,
        "current_rate": rate,
        "prior_rate": prior,
        "current_tax_basis": current_tax_basis,
        "prior_tax_basis": prior_tax_basis,
        "current_tariff_id": source.current_tariff_id,
        "prior_tariff_id": source.prior_tariff_id,
        "variable_savings_rub": physical,
        "tariff_effect_rub": tariff_effect,
        "bill_change_rub": bill_change,
        "issues": tuple(issues),
    }


def _totals(rows: list[dict], field: str) -> tuple[Decimal | None, int]:
    amounts = [row[field] for row in rows if row.get(field) is not None]
    return (sum(amounts, ZERO) if amounts else None), len(amounts)


def paired_savings(
    rows: Iterable[PairedDay], *, start: date, end: date, resource: str, unit: str,
) -> dict:
    """Price signed paired observations for every calendar day in [start, end).

    A subtotal uses days with comparable data only. The corresponding total
    needs full coverage. Money covers variable charges within one known tax
    basis. Reported bill change is post minus baseline under their respective
    rates, with fixed charges excluded.
    """
    if type(start) is not date or type(end) is not date or end <= start:
        raise ValueError("paired period must have positive duration between dates")
    if not all(isinstance(value, str) and value.strip() for value in (resource, unit)):
        raise ValueError("paired resource and unit are required")

    selected = {}
    for row in rows:
        if type(row.day) is not date:
            raise ValueError("paired observations require calendar dates")
        if not start <= row.day < end:
            continue
        if row.resource != resource or row.unit != unit:
            raise ValueError("paired observations must match the requested resource and unit")
        if row.day in selected:
            raise ValueError(f"duplicate paired observation for {row.day.isoformat()}")
        selected[row.day] = row

    expected = (end - start).days
    daily = []
    issues = defaultdict(list)
    priced_by_tax_basis = defaultdict(list)
    for index in range(expected):
        day = start + timedelta(days=index)
        row = _paired_row(day, selected.get(day))
        daily.append(row)
        for issue in row["issues"]:
            issues[issue].append(day)
        if row.get("variable_savings_rub") is not None:
            priced_by_tax_basis[row["current_tax_basis"]].append(row)

    monetary_fields = ("variable_savings_rub", "tariff_effect_rub", "bill_change_rub")
    by_basis = {}
    for basis, priced in sorted(priced_by_tax_basis.items()):
        by_basis[basis] = {}
        for field in monetary_fields:
            amount, covered = _totals(priced, field)
            by_basis[basis][field] = {"subtotal": amount, "covered_days": covered}
    if len(by_basis) > 1:
        issues["mixed_current_tax_basis"] = [
            row["day"] for row in daily if row.get("variable_savings_rub") is not None
        ]

    paired = [row for row in daily if row.get("quantity_savings") is not None]
    subtotal_fields = ("baseline_quantity", "post_quantity", "quantity_savings")
    subtotals = {field: _totals(paired, field)[0] for field in subtotal_fields}
    totals = {field: subtotal if len(paired) == expected else None for field, subtotal in subtotals.items()}
    homogeneous = next(iter(by_basis.values())) if len(by_basis) == 1 else {}
    for field in monetary_fields:
        entry = homogeneous.get(field, {})
        subtotals[field] = entry.get("subtotal")
        totals[field] = entry.get("subtotal") if entry.get("covered_days") == expected else None

    return {
        "model_version": VERSION,
        "cost_scope": "variable_component",
        "currency": "RUB",
        "resource": resource,
        "unit": unit,
        "start": start,
        "end": end,
        **totals,
        "tax_basis": next(iter(by_basis)) if len(by_basis) == 1 else None,
        "coverage": {
            "expected_days": expected,
            "observation_days": len(selected),
            "paired_days": len(paired),
            "priced_days": sum(len(values) for values in priced_by_tax_basis.values()),
            "comparable_tariff_days": sum(data["tariff_effect_rub"]["covered_days"] for data in by_basis.values()),
        },
        "subtotals": {**subtotals, "by_tax_basis": by_basis},
        "missing_data": dict(sorted(issues.items())),
        "daily": daily,
    }
