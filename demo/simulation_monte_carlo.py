"""Bounded synthetic paired recovery comparison for the browser lab."""

from backend.simulation import monte_carlo
from demo.simulation_lab import scope_snapshot_id


def compare_recovery(payload, *, scoped=None):
    """Evaluate one synthetic repair under a shared draw for each scenario pair."""
    if not isinstance(payload, dict):
        raise ValueError("Ожидаются параметры сценария.")
    if scoped is not None:
        # These parameters describe the legacy synthetic distribution only.
        payload = {**payload, "repair_low": 0, "repair_high": 0, "loss_rate": 0}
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
        if type(value) not in (int, float) or not 0 <= value <= maximum:
            raise ValueError(f"Параметр {key} должен быть конечным числом от 0 до {maximum}.")
        values[key] = value
    if values["repair_low"] > values["repair_high"]:
        raise ValueError("Минимальное время ремонта не может превышать максимальное.")

    def evaluate(state, draws, check):
        check()
        if scoped is not None:
            sample = scoped["incidents"][min(int(draws["sample"] * len(scoped["incidents"])), len(scoped["incidents"]) - 1)]
            hours = sample["restoration_hours"] + state["delay_hours"]
            return {"restoration": hours, "loss": hours * sample["loss_per_hour"]}
        hours = draws["repair_hours"] + state["delay_hours"]
        return {"restoration": hours, "loss": hours * state["loss_per_hour"]}

    result = monte_carlo.compare(
        ({"delay_hours": 0} if scoped is not None else {"delay_hours": 0, "loss_per_hour": values["loss_rate"]}),
        ({"delay_hours": values["delay"]} if scoped is not None else {"delay_hours": values["delay"], "loss_per_hour": values["loss_rate"]}),
        evaluate,
        distributions=({"sample": {"kind": "uniform", "low": 0, "high": 1}} if scoped is not None else
                       {"repair_hours": {"kind": "uniform", "low": values["repair_low"], "high": values["repair_high"]}}),
        metrics={"restoration": {"unit": "hour", "threshold": values["sla"]},
                 "loss": {"unit": "RUB", "threshold": values["budget"]}},
        seed=seed, n=n, evaluation_version="archive-recovery/1" if scoped is not None else "synthetic-recovery/1", max_runs=1000,
    )
    result.update({
        "snapshot_id": "demo-monte-carlo", "snapshot_version": "1",
        "sources": [{"id": "synthetic-recovery/1", "origin": "synthetic"}],
        "versions": {"monte_carlo": result["model_version"],
                     "evaluation": result["evaluation_version"]},
        "assumptions": [
            "Synthetic single repair; uniform repair duration and common random numbers for A/B.",
            "Variant adds a fixed delay; loss is full restoration hours multiplied by a constant hourly rate.",
            "SLA and budget exceedance use a strict greater-than threshold; no queue or travel model.",
            "Simulation frequencies describe these assumptions, not measured real-world probabilities.",
        ],
    })
    if scoped is not None:
        result["snapshot_id"] = scope_snapshot_id(scoped["source"]["id"], "recovery", scoped["scope"], scoped["incidents"])
        result["sources"] = [scoped["source"]]
        result["scope"] = scoped["scope"]
        result["sample"] = scoped["incidents"]
        result["assumptions"] = ["Равновероятная выборка с возвращением из архивных аварий выбранных ОПС; для каждой пары используются одна и та же длительность восстановления и оценка потерь.",
                                 "Вариант добавляет заданную задержку; потери равны длительности с задержкой, умноженной на архивную оценку потерь в час.",
                                 "Частоты относятся к этой выборке и допущениям, а не являются вероятностями для будущих аварий."]
    return result
