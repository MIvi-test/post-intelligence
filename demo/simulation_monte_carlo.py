"""Bounded synthetic paired recovery comparison for the browser lab."""

import math

from backend.simulation import monte_carlo


def compare_recovery(payload):
    """Evaluate one synthetic repair under a shared draw for each scenario pair."""
    if not isinstance(payload, dict):
        raise ValueError("Ожидаются параметры сценария.")
    seed, n = payload.get("seed"), payload.get("n")
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError("Seed должен быть целым числом от 0 до 2147483647.")
    if type(n) is not int or not 1 <= n <= 1000:
        raise ValueError("Число пар должно быть целым от 1 до 1000.")
    values = {}
    for key, maximum in (("repair_low", 168), ("repair_high", 168),
                         ("delay", 168), ("sla", 336), ("loss_rate", 1000000),
                         ("budget", 336000000)):
        value = payload.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= maximum:
            raise ValueError(f"Параметр {key} должен быть конечным числом от 0 до {maximum}.")
        values[key] = value
    if values["repair_low"] > values["repair_high"]:
        raise ValueError("Минимальное время ремонта не может превышать максимальное.")

    def evaluate(state, draws, check):
        check()
        hours = draws["repair_hours"] + state["delay_hours"]
        return {"restoration": hours, "loss": hours * state["loss_per_hour"]}

    result = monte_carlo.compare(
        {"delay_hours": 0, "loss_per_hour": values["loss_rate"]},
        {"delay_hours": values["delay"], "loss_per_hour": values["loss_rate"]},
        evaluate,
        distributions={"repair_hours": {"kind": "uniform", "low": values["repair_low"],
                                         "high": values["repair_high"]}},
        metrics={"restoration": {"unit": "hour", "threshold": values["sla"]},
                 "loss": {"unit": "RUB", "threshold": values["budget"]}},
        seed=seed, n=n, evaluation_version="synthetic-recovery/1", max_runs=1000,
    )
    # Runtime is intentionally omitted so identical inputs produce identical exports.
    result.pop("elapsed_seconds")
    result.update({
        "snapshot_id": "demo-monte-carlo", "snapshot_version": "1",
        "versions": {"monte_carlo": result["model_version"],
                     "evaluation": result["evaluation_version"]},
        "assumptions": [
            "Synthetic single repair; uniform repair duration and common random numbers for A/B.",
            "Variant adds a fixed delay; loss is full restoration hours multiplied by a constant hourly rate.",
            "SLA and budget exceedance use a strict greater-than threshold; no queue or travel model.",
            "Simulation frequencies describe these assumptions, not measured real-world probabilities.",
        ],
    })
    return result
