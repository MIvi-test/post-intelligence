"use strict";

function crisisTimeline(job) {
  const hour = (value) => `${labMetric(value, "hour")} ч`;
  const parts = [`поступление ${hour(job.arrival)}`];
  if (job.dispatched != null) parts.push(`${job.crew_id}: выезд ${hour(job.dispatched)}`, `прибытие ${hour(job.onsite)}`);
  if (job.completed != null) parts.push(`завершение ${hour(job.completed)}`);
  else parts.push(job.dispatched == null ? "ожидает на горизонте" : "не завершена на горизонте");
  return parts.join("; ");
}

function renderCrisis(result) {
  const base = result.baseline.events;
  const variant = result.variant.events;
  const rows = labComparisonRows([
    ["events_loss_rub", "Потери открытых заявок, ₽"],
    ["events_mean_queue_jobs", "Средняя очередь, заявок"],
    ["events_mean_wait_hours", "Среднее ожидание назначенных, ч"],
    ["events_mean_restoration_hours", "Среднее восстановление завершённых, ч"],
  ], result.comparison);
  const range = (event) => `${labMetric(event.sla.breach_fraction_lower, "probability")} – ${labMetric(event.sla.breach_fraction_upper, "probability")}`;
  rows.push(labRow("Доля нарушений SLA, диапазон", [range(base), range(variant), "—"]));
  rows.push(labRow("Незавершённые заявки", [String(base.unfinished.length), String(variant.unfinished.length), labMetric(variant.unfinished.length - base.unfinished.length, "jobs", true)]));
  document.querySelector("#crisis-metrics").replaceChildren(...rows);
  const byId = new Map(variant.jobs.map((job) => [job.id, job]));
  document.querySelector("#crisis-jobs").replaceChildren(...base.jobs.map((job) =>
    labRow(`${job.id} · ${job.office_id}`, [crisisTimeline(job), crisisTimeline(byId.get(job.id))])));
}

bindLabScenario({
  name: "crisis",
  endpoint: "/api/demo/simulation/crisis",
  read: (form) => ({ delivery_hour: form.elements.delivery_hour.valueAsNumber }),
  render: renderCrisis,
});
