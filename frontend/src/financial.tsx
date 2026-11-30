import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";

type Value = string | number | null;
type Period = { start: string; end: string };
type Episode = Period & {
  id: string;
  observed: Value;
  expected: Value;
  excess: Value;
  estimated_cost_rub: Value;
  tariff_ids: string[];
  baseline: { start: string | null; end: string | null; basis: string };
  validation: { count: number };
};
type Assessment = Period & {
  work_id: string;
  work_title: string;
  planned_day: string;
  completed_on: string;
  actual_quantity: Value;
  baseline_quantity: Value;
  variable_savings_rub: Value;
  baseline: Period & { comparability_note?: string };
  source_detail: { import_token: string; readings: string; current_tariff_ids: string[] };
};
type Office = {
  id: string;
  name: string;
  applicable: boolean;
  comparable_days: number;
  eligible_days: number;
  model_cost_rub: Value;
  model_cost_known_rub: Value;
  assessed_savings_rub: Value;
  episodes: Episode[];
  assessments: Assessment[];
};
type Report = {
  unit: string;
  period: { start: string; end_exclusive: string };
  model_version: string;
  source: { dataset_id: string };
  summary: {
    model_cost_rub: Value;
    model_cost_known_rub: Value;
    assessed_savings_rub: Value;
    assessed_savings_known_rub: Value;
    assessed_savings_by_tax_basis: Record<string, Value>;
    unpriced_assessments: number;
    assessed_works: number;
    comparable_days: number;
    eligible_days: number;
    unpriced_or_unassessed_offices: number;
    excluded_overlapping_assessments: number;
  };
  offices: Office[];
};
const resources = { electricity: "Электричество", heat: "Тепло", water: "Вода", gas: "Газ" };
const units: Record<string, string> = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
const taxBasisLabels: Record<string, string> = {
  gross: "С НДС",
  gross_assumed: "НДС учтён по допущению",
  net: "Без НДС",
};
const sourceLabels: Record<string, string> = {
  manual_cumulative_registers: "Показания, внесённые вручную",
  uploaded_cumulative_registers: "Загруженные показания накопительных регистров",
};
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 });
const money = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });
const display = (value: Value, formatter = number) =>
  value == null || !Number.isFinite(Number(value)) ? "Нет оценки" : formatter.format(Number(value));

function ReportSummary({ report }: { report: Report }) {
  const summary = report.summary;
  return (
    <section className="card lab-card" aria-labelledby="financial-summary">
      <h2 id="financial-summary">Итог за период</h2>
      <p>{report.period.start} — {report.period.end_exclusive}, конец не включается.</p>
      <div className="lab-kpi-grid">
        <div className="lab-kpi">
          <span className="lab-kpi-label">Модельный перерасход</span>
          <strong className="lab-kpi-value">{display(summary.model_cost_rub, money)}</strong>
          <span className="lab-kpi-meta">Оценённые эпизоды · {display(summary.model_cost_known_rub, money)}</span>
          <span className="lab-kpi-meta">
            Сопоставимых дней {summary.comparable_days} из {summary.eligible_days}.
            ОПС с неполной оценкой · {summary.unpriced_or_unassessed_offices}
          </span>
        </div>
        <div className="lab-kpi">
          <span className="lab-kpi-label">Экономия по подтверждённым работам</span>
          <strong className="lab-kpi-value">{display(summary.assessed_savings_rub, money)}</strong>
          <span className="lab-kpi-meta">Оценок работ · {summary.assessed_works}</span>
          {summary.unpriced_assessments > 0 && (
            <span className="lab-kpi-meta">Без денежной оценки или налоговой базы · {summary.unpriced_assessments}</span>
          )}
          {summary.unpriced_assessments > 0 && summary.assessed_savings_known_rub != null && (
            <span className="lab-kpi-meta">Известная сумма · {display(summary.assessed_savings_known_rub, money)}</span>
          )}
          {Object.keys(summary.assessed_savings_by_tax_basis).length > 1 &&
            Object.entries(summary.assessed_savings_by_tax_basis).map(([basis, value]) => (
              <span className="lab-kpi-meta" key={basis}>{taxBasisLabels[basis] ?? basis} · {display(value, money)}</span>
            ))}
          {summary.excluded_overlapping_assessments > 0 && (
            <span className="lab-kpi-meta">
              Исключено пересекающихся оценок · {summary.excluded_overlapping_assessments}
            </span>
          )}
        </div>
      </div>
      <p className="lab-details">
        Перерасход рассчитан по синтетическому архиву {report.source.dataset_id}, модель {report.model_version}.
        Экономия включает сохранённые оценки по подтверждённым работам с полным постпериодом в выбранном окне.
        Обе суммы отражают переменную часть затрат. Отрицательная экономия означает рост расхода.
      </p>
    </section>
  );
}

function OfficeFinances({ office, unit }: { office: Office; unit: string }) {
  return (
    <details className="card lab-card">
      <summary>
        <strong>{office.name}</strong> · {office.id} · Перерасход {display(office.model_cost_rub, money)}
        {" · "}Экономия {display(office.assessed_savings_rub, money)}
      </summary>
      <p className="lab-details">
        {office.applicable
          ? `Сопоставимых дней ${office.comparable_days} из ${office.eligible_days}. Оценённые эпизоды ${display(office.model_cost_known_rub, money)}.`
          : "Ресурс неприменим."}
      </p>
      <h4>Эпизоды перерасхода</h4>
      {office.episodes.length ? (
        <ul>
          {office.episodes.map((episode) => (
            <li key={episode.id}>
              <p><strong>{episode.start} — {episode.end}</strong> · {display(episode.estimated_cost_rub, money)}</p>
              <p>
                Расход {display(episode.observed)} {unit}, база {display(episode.expected)} {unit},
                превышение {display(episode.excess)} {unit}.
              </p>
              <p>
                Обучение {episode.baseline.start ?? "н/д"} — {episode.baseline.end ?? "н/д"}.
                Проверочных дней · {episode.validation.count}. Тарифы · {episode.tariff_ids.join(", ") || "н/д"}.
              </p>
            </li>
          ))}
        </ul>
      ) : <p>Эпизодов за период нет.</p>}
      <h4>Оценки работ</h4>
      {office.assessments.length ? (
        <ul>
          {office.assessments.map((assessment) => {
            const params = new URLSearchParams({
              office_id: office.id, work_id: assessment.work_id, planned_day: assessment.planned_day,
            });
            return (
              <li key={assessment.work_id}>
                <p>
                  <strong><a href={`/operations?${params}`}>{assessment.work_title}</a></strong>
                  {" · "}{display(assessment.variable_savings_rub, money)}
                </p>
                <p>
                  Постпериод {assessment.start} — {assessment.end}, расход {display(assessment.actual_quantity)} {unit}.
                  База {assessment.baseline.start} — {assessment.baseline.end}, расход {display(assessment.baseline_quantity)} {unit}.
                </p>
                <p>
                  {sourceLabels[assessment.source_detail.readings] ?? assessment.source_detail.readings}.
                  {" "}<a href={`/api/imports/${encodeURIComponent(assessment.source_detail.import_token)}`}>Отчёт импорта</a>.
                  Тарифы · {assessment.source_detail.current_tariff_ids.join(", ") || "н/д"}.
                </p>
                {assessment.baseline.comparability_note && <p>{assessment.baseline.comparability_note}</p>}
              </li>
            );
          })}
        </ul>
      ) : <p>Подходящих сохранённых оценок нет.</p>}
    </details>
  );
}

type Filters = { resource: keyof typeof resources; start: string; end: string };
const defaults: Filters = { resource: "electricity", start: "", end: "" };

function App() {
  const [filters, setFilters] = useState(defaults);
  const [applied, setApplied] = useState(defaults);
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [search, setSearch] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ resource: applied.resource });
    if (applied.start) params.set("start", applied.start);
    if (applied.end) params.set("end", applied.end);
    setError("");
    setBusy(true);
    async function load() {
      try {
        const response = await fetch(`/api/financial?${params}`, { signal: controller.signal });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Не удалось загрузить финансовый отчёт.");
        if (controller.signal.aborted) return;
        setReport(data);
        setFilters({
          resource: applied.resource,
          start: data.period.start,
          end: data.period.end_exclusive,
        });
      } catch (error) {
        if (!controller.signal.aborted) {
          setReport(undefined);
          setError(error instanceof Error ? error.message : "Не удалось загрузить финансовый отчёт.");
        }
      } finally {
        if (!controller.signal.aborted) setBusy(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [applied]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setApplied({ ...filters });
  }

  const text = search.trim().toLocaleLowerCase("ru");
  const offices = report?.offices.filter((office) =>
    `${office.name} ${office.id}`.toLocaleLowerCase("ru").includes(text),
  );
  return (
    <>
      <section className="page-header"><h1>Финансы сети</h1></section>
      <section className="card lab-card" aria-label="Параметры отчёта">
        <form className="lab-form" onSubmit={submit}>
          <label className="field">Ресурс
            <select value={filters.resource} disabled={busy}
              onChange={(event) => setFilters({ ...filters, resource: event.target.value as Filters["resource"] })}>
              {Object.entries(resources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label className="field">Начало периода
            <input type="date" value={filters.start} disabled={busy}
              onChange={(event) => setFilters({ ...filters, start: event.target.value })} />
          </label>
          <label className="field">Конец периода (не включается)
            <input type="date" value={filters.end} disabled={busy}
              onChange={(event) => setFilters({ ...filters, end: event.target.value })} />
          </label>
          <button className="button button-primary" type="submit" disabled={busy}>Показать отчёт</button>
        </form>
        {busy && <p className="lab-details" role="status">Рассчитываем финансовые показатели…</p>}
        {error && <p role="alert">{error}</p>}
      </section>
      {!busy && report && (
        <>
          <ReportSummary report={report} />
          <section className="card lab-card" aria-labelledby="financial-offices">
            <h2 id="financial-offices">Отделения, эпизоды и работы</h2>
            <label className="field">Найти ОПС
              <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} />
            </label>
          </section>
          {offices?.length ? offices.map((office) => (
            <OfficeFinances key={office.id} office={office} unit={units[report.unit] ?? report.unit} />
          )) : <p>Подходящих отделений нет.</p>}
        </>
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
