"use strict";

function closureQueue(queue, metric) {
  if (queue.status === "unavailable") return "закрыто";
  const value = queue.metrics[metric].value;
  if (value === null) return "н/д (перегрузка)";
  return metric === "rho" ? labMetric(value, "ratio") :
    `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(value * queue.hours_per_workday * 60)}`;
}

function renderClosure(result) {
  const base = result.baseline;
  const variant = result.variant;
  const cascade = variant.cascade;
  const offices = base.state.data.offices;
  const fmt = (value) => new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(value);
  document.querySelector("#closure-summary").textContent = `Закрыто ОПС ${cascade.closed.join(", ")}. Потеряно или отложено по заданным долям: ${fmt(cascade.lost_or_deferred)} посещений за год.`;
  const rows = Object.entries(offices).map(([id, office]) => labRow(`ОПС ${id}`, [
    fmt(base.cascade.visits[id]), fmt(cascade.visits[id]),
    fmt(office.operators * office.service_per_hour),
    closureQueue(base.offices[id].customer_queue, "rho"),
    closureQueue(variant.offices[id].customer_queue, "rho"),
    closureQueue(base.offices[id].customer_queue, "mean_wait"),
    closureQueue(variant.offices[id].customer_queue, "mean_wait"),
  ]));
  document.querySelector("#closure-offices").replaceChildren(...rows);
  document.querySelector("#closure-transfers").textContent = cascade.transfers.length ?
    cascade.transfers.map((flow) => `${flow.from} → ${flow.to}: ${fmt(flow.visits)} посещений/год`).join("; ") : "Нет доступных переводов.";
}

bindLabScenario({
  name: "closure", endpoint: "/api/demo/simulation/closure",
  read: (form) => ({ office: form.elements.office.value }), render: renderClosure,
});
