"""Exact selection of a small savings portfolio on one planning horizon."""

from decimal import Decimal, InvalidOperation

from ortools.sat.python import cp_model


MODEL_VERSION = "savings-portfolio/1"
MAX_ITEMS = 12
CENT = Decimal("0.01")


def validate_amount(value):
    if type(value) not in (int, float, str, Decimal):
        raise ValueError("Введите бюджет от 0 до 1 млрд ₽.")
    try:
        budget = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Введите бюджет от 0 до 1 млрд ₽.") from None
    if not budget.is_finite() or not 0 <= budget <= 1_000_000_000:
        raise ValueError("Введите бюджет от 0 до 1 млрд ₽.")
    if budget != budget.quantize(CENT):
        raise ValueError("Бюджет должен быть указан с точностью до копеек.")
    return budget


def _ids(values, label, available):
    if not isinstance(values, list) or len(values) > MAX_ITEMS:
        raise ValueError(f"{label}: передайте список не более чем из {MAX_ITEMS} позиций.")
    if any(not isinstance(value, str) or value not in available for value in values):
        raise ValueError(f"{label}: в списке есть недоступное мероприятие.")
    ids = set(values)
    if len(ids) != len(values):
        raise ValueError(f"{label}: каждое мероприятие можно указать один раз.")
    return ids


def _totals(items):
    return (sum((item["capex_rub"] for item in items), Decimal(0)),
            sum((item["annual_net_savings_rub"] for item in items), Decimal(0)))


def _conflicts(items):
    return len({item["overlap_key"] for item in items}) != len(items)


def plan_portfolio(candidates, payload):
    """Compare independent measures with savings net of CAPEX over the horizon."""
    budget = validate_amount(payload.get("budget_rub"))
    months = payload.get("horizon_months")
    if type(months) is not int or not 1 <= months <= 60:
        raise ValueError("Укажите целое число месяцев от 1 до 60.")
    mode = payload.get("mode")
    if mode not in ("manual", "optimize"):
        raise ValueError("Выберите ручной план или подбор по бюджету.")
    records = {item["id"]: item for item in candidates}
    if len(records) != len(candidates):
        raise ValueError("В каталоге повторяется идентификатор мероприятия.")
    considered = _ids(payload.get("candidate_ids"), "Допущенные мероприятия", records)
    required = _ids(payload.get("required_ids"), "Обязательные мероприятия", considered)
    fixed_ids = considered if mode == "manual" else required
    fixed = tuple(records[item_id] for item_id in sorted(fixed_ids))
    fixed_cost, _ = _totals(fixed)
    warnings = []
    if fixed_cost > budget:
        warnings.append("Выбранные позиции превышают бюджет." if mode == "manual"
                        else "Обязательные мероприятия превышают бюджет.")
    if _conflicts(fixed):
        warnings.append("Выбранные меры пересекаются по ОПС и ресурсу. Учитывайте их совместным расчётом.")

    checked = 0
    selected = ()
    if not warnings:
        optional = tuple(records[item_id] for item_id in sorted(considered - fixed_ids))
        model = cp_model.CpModel()
        choices = [model.new_bool_var(f"measure_{index}") for index in range(len(optional))]
        fixed_keys = {item["overlap_key"] for item in fixed}
        groups = {}
        for index, item in enumerate(optional):
            key = item["overlap_key"]
            if key in fixed_keys:
                model.add(choices[index] == 0)
            groups.setdefault(key, []).append(choices[index])
        for variables in groups.values():
            if len(variables) > 1:
                model.add_at_most_one(variables)

        class Selection(cp_model.CpSolverSolutionCallback):
            def __init__(self):
                super().__init__()
                self.best = None
                self.tie_break = None
                self.items = ()

            def on_solution_callback(self):
                indexes = tuple(index for index, choice in enumerate(choices) if self.value(choice))
                items = fixed + tuple(optional[index] for index in indexes)
                cost, annual = _totals(items)
                if cost > budget:
                    return
                # Keep money and recurring fractions in Decimal; CP-SAT only enumerates
                # compatible sets. The final key reproduces combinations() order exactly.
                score = (annual * months - cost * 12, -cost)
                tie_break = (len(indexes), indexes)
                if self.best is None or score > self.best or (score == self.best and tie_break < self.tie_break):
                    self.best, self.tie_break, self.items = score, tie_break, items

        solver = cp_model.CpSolver()
        solver.parameters.enumerate_all_solutions = True
        solver.parameters.num_search_workers = 1
        solutions = Selection()
        status = solver.solve(model, solutions)
        if status != cp_model.OPTIMAL:
            raise RuntimeError("Не удалось полностью рассмотреть варианты портфеля.")
        selected = solutions.items
        # The public counter historically includes even overlapping and over-budget sets.
        checked = 1 << len(optional)

    selected_ids = {item["id"] for item in selected}
    selected_keys = {item["overlap_key"] for item in selected}
    capex, annual = _totals(selected)
    remaining = budget - capex
    excluded = []
    for item_id, item in records.items():
        if item_id in selected_ids:
            continue
        if item_id not in considered:
            reason = "Исключено пользователем."
        elif warnings:
            reason = "План недопустим при заданных ограничениях."
        elif item["overlap_key"] in selected_keys:
            reason = "Пересекается с выбранной мерой по ОПС и ресурсу."
        elif item["capex_rub"] > remaining:
            reason = "Не помещается в остаток бюджета выбранного плана."
        else:
            reason = "Не улучшает чистый эффект выбранного плана."
        excluded.append({"id": item_id, "office_id": item["office_id"], "title": item["title"], "reason": reason})

    return {
        "status": "infeasible" if warnings else "succeeded", "mode": mode, "model_version": MODEL_VERSION,
        "budget_rub": budget, "horizon_months": months, "capex_rub": capex if not warnings else None,
        "remaining_budget_rub": remaining if not warnings else None,
        "annual_net_savings_rub": annual if not warnings else None,
        "horizon_net_effect_rub": annual * months / 12 - capex if not warnings else None,
        "payback_months": capex * 12 / annual if annual > 0 else None,
        "selected": [{**item, "required": item["id"] in required} for item in selected],
        "excluded": excluded, "warnings": warnings, "checked_combinations": checked,
        "inputs": {"candidates": candidates, "candidate_ids": sorted(considered), "required_ids": sorted(required)},
    }
