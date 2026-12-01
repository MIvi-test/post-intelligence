import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { init, watchChartPalette } from "./charts";
import { SearchableSelect } from "./entity-search";
import { fetchFinancialJob } from "./financial-jobs";
import { calendarMonthContaining, isCalendarDate, previousCalendarPeriod, previousYearPeriod } from "./resource-periods";
import { addDays } from "./operations-api";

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
type AssessmentStatus = {status: "complete" | "partial" | "unavailable" | "not_applicable"; known_subtotal_rub: Value};
type Office = {
  assessment?: AssessmentStatus;
  id: string;
  name: string;
  resource?: string;
  unit?: string;
  applicable: boolean;
  comparable_days: number;
  eligible_days: number;
  model_cost_rub: Value;
  model_cost_known_rub: Value;
  assessed_savings_rub: Value;
  assessed_savings_known_rub: Value;
  episodes: Episode[];
  assessments: Assessment[];
};
type Report = {
  assessment?: AssessmentStatus;
  unit: string | null;
  resource: string;
  period: { start: string; end_exclusive: string };
  model_version: string;
  source: { dataset_id: string };
  distribution?: { regions: Record<string, Value>; signals: Record<string, Value> };
  by_resource?: Record<string, Report["summary"]>;
  summary: {
    model_cost_rub: Value;
    expenses_rub?: Value;
    loss_share?: Value;
    known_loss_share?: Value;
    peer_comparable_days?: number;
    potential_losses_known_rub?: Value;
    chronic_losses_known_rub?: Value;
    modernization_annual_potential_rub?: Value;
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
const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 2 });
const money = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });
const display = (value: Value, formatter = number) =>
  value == null || !Number.isFinite(Number(value)) ? "Нет оценки" : formatter.format(Number(value));
const estimated = (full: Value, known: Value) => full ?? (known != null && Number(known) > 0 ? known : null);
type View = "overuse" | "savings" | "charges";
const query = new URLSearchParams(location.search);
type Scope = { regions: string[]; group: string; office: string };
type ScopeOffice = { id: string; name: string; region_id: string; region_name: string; group_id?: string | null };
const initialScope: Scope = { regions: [...new Set(query.getAll("region").filter(Boolean))], group: query.get("group") ?? "", office: query.get("office_id") ?? "" };
function scopeParams(scope: Scope) {
  const params = new URLSearchParams();
  for (const region of scope.regions) params.append("region", region);
  if (scope.group) params.set("group", scope.group);
  if (scope.office) params.set("office_id", scope.office);
  return params;
}
const calendarDate = new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC" });
function showPeriod(start: string, end: string) {
  if (!isCalendarDate(start) || !isCalendarDate(end) || start >= end) return `${start} — ${end}`;
  const formatDate = (value: string) => calendarDate.format(new Date(`${value}T12:00:00Z`));
  const last = addDays(end, -1);
  return start === last ? formatDate(start) : `${formatDate(start)} — ${formatDate(last)}`;
}

async function fetchCharges(params: URLSearchParams, signal: AbortSignal): Promise<ChargeReport> {
  const response = await fetch(`/api/home/summary?${params}`, { signal });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Не удалось загрузить начисления.");
  return data;
}

const signals: Record<string, string> = {
  spike: "Краткий выброс", sustained: "Устойчивое отклонение",
  night_load: "Ночное потребление", daily_threshold: "Суточное отклонение",
};

function LossBreakdown({ report }: { report: Report }) {
  const regions = Object.entries(report.distribution?.regions ?? {});
  const evidence = Object.entries(report.distribution?.signals ?? {});
  return <>
    {report.by_resource && <div className="table-wrap">
      <table>
        <caption>Перерасход по ресурсам</caption>
        <thead><tr><th>Ресурс</th><th>Эпизоды</th><th>Потенциальные потери</th><th>Хронические потери</th><th>Покрытие, ОПС-дни</th></tr></thead>
        <tbody>{Object.entries(report.by_resource).map(([resource, summary]) => <tr key={resource}>
          <th scope="row">{resources[resource as keyof typeof resources]}</th>
          <td>{display(summary.model_cost_known_rub, money)}</td>
          <td>{display(summary.potential_losses_known_rub ?? null, money)}</td>
          <td>{display(summary.chronic_losses_known_rub ?? null, money)}</td>
          <td>{summary.comparable_days}/{summary.eligible_days}</td>
        </tr>)}</tbody>
      </table>
    </div>}
    {regions.length > 0 && <details><summary>Обнаруженные потери по регионам</summary>
      <ul>{regions.map(([region, amount]) => <li key={region}>{region} · {display(amount, money)}</li>)}</ul>
    </details>}
    {evidence.length > 0 && <details><summary>Причины для проверки и сигналы обнаружения</summary>
      <ul>{evidence.map(([signal, amount]) => <li key={signal}>
        {signal.split("+").map((item) => signals[item] ?? item).join(", ")} · {display(amount, money)}
      </li>)}</ul>
    </details>}
  </>;
}

function ReportSummary({ report, view }: { report: Report; view: View }) {
  const summary = report.summary;
  const cost = report.assessment ? report.assessment.known_subtotal_rub : estimated(summary.model_cost_rub, summary.model_cost_known_rub);
  return (
    <section className="card lab-card" aria-labelledby="financial-summary">
      <h2 id="financial-summary">Итог за период</h2>
      <p>{showPeriod(report.period.start, report.period.end_exclusive)} включительно.</p>
      <div className="lab-kpi-grid">
        {view === "overuse" && <div className="lab-kpi">
          <span className="lab-kpi-label">Потери по обнаруженным эпизодам</span>
          <strong className="lab-kpi-value">{display(cost, money)}</strong>
          <span className="lab-kpi-meta">{summary.loss_share == null && summary.known_loss_share != null ? "Доля по оценённым эпизодам" : "Доля переменных расходов"} · {display(summary.loss_share ?? summary.known_loss_share ?? null, percent)}</span>
          <span className="lab-kpi-meta">Потенциальные потери · {display(summary.potential_losses_known_rub ?? null, money)}</span>
          <span className="lab-kpi-meta">Хронические потери · {display(summary.chronic_losses_known_rub ?? null, money)}</span>
          {report.assessment?.status === "partial" && <span className="lab-kpi-meta">Оценка по доступным данным</span>}
          {report.assessment?.status === "unavailable" && <span className="lab-kpi-meta">Недостаточно данных для оценки</span>}
          {report.assessment?.status === "not_applicable" && <span className="lab-kpi-meta">Ресурс неприменим в выбранной области</span>}
          <span className="lab-kpi-meta">
            Сопоставимых дней {summary.comparable_days} из {summary.eligible_days}.
            ОПС с неполной оценкой · {summary.unpriced_or_unassessed_offices}.
            Сравнение с аналогами · {summary.peer_comparable_days ?? 0} ОПС-дней.
          </span>
        </div>}
        {view === "savings" && <div className="lab-kpi">
          <span className="lab-kpi-label">Экономия по подтверждённым работам</span>
          <strong className="lab-kpi-value">{!summary.assessed_works ? "Нет подтверждённых оценок" : display(summary.assessed_savings_rub, money)}</strong>
          <span className="lab-kpi-meta">Оценок работ · {summary.assessed_works}</span>
          <span className="lab-kpi-meta">Годовой потенциал модернизации · {display(summary.modernization_annual_potential_rub ?? null, money)}</span>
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
        </div>}
      </div>
      {view === "overuse" && <LossBreakdown report={report} />}
      <p className="lab-details">
        Перерасход рассчитан по синтетическому архиву {report.source.dataset_id}, модель {report.model_version}.
        Экономия включает сохранённые оценки по подтверждённым работам с полным постпериодом в выбранном окне.
        Обе суммы отражают переменную часть затрат. Отрицательная экономия означает рост расхода.
      </p>
    </section>
  );
}

type BreakdownRow = { id: string; name: string; amount: number; partial: boolean };
function FinancialBreakdown({ offices, view }: { offices: Office[]; view: "overuse" | "savings" }) {
  const container = useRef<HTMLDivElement>(null);
  const rows: BreakdownRow[] = offices.flatMap((office) => {
    const full = view === "savings" ? office.assessed_savings_rub : office.model_cost_rub;
    const known = view === "savings" ? office.assessed_savings_known_rub :
      (office.assessment ? office.assessment.known_subtotal_rub : estimated(full, office.model_cost_known_rub));
    const value = full ?? known;
    if ((view === "overuse" && !office.applicable) || value == null || !Number.isFinite(Number(value))) return [];
    return [{ id: office.id, name: office.resource ? `${office.name} · ${resources[office.resource as keyof typeof resources]}` : office.name, amount: Number(value), partial: full == null }];
  }).slice(0, 10);
  const chartKey = JSON.stringify(rows);

  useEffect(() => {
    if (!container.current || !rows.length) return;
    const chart = init(container.current);
    const unwatchTheme = watchChartPalette((theme) => chart.setOption({
      grid: { left: 12, right: 22, top: 16, bottom: 10, containLabel: true },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, renderMode: "richText",
        formatter: (items: { dataIndex: number }[]) => {
          const row = rows[items[0]?.dataIndex];
          return row ? `${row.name} · ${row.id}\n${row.partial ? "Частичная сумма" : "Полная оценка"}: ${money.format(row.amount)}` : "";
        } },
      xAxis: { type: "value", axisLabel: { color: theme.muted, formatter: (value: number) => number.format(value) }, splitLine: { lineStyle: { color: theme.line } } },
      yAxis: { type: "category", inverse: true, data: rows.map((row) => `${row.name} · ${row.id}`),
        axisLabel: { color: theme.ink, formatter: (name: string) => name.length > 30 ? `${name.slice(0, 27)}…` : name } },
      series: [{ name: view === "savings" ? "Экономия" : "Перерасход", type: "bar", barMaxWidth: 32,
        data: rows.map((row) => ({ value: row.amount, itemStyle: { color: row.partial ? theme.secondary : row.amount < 0 && view === "savings" ? theme.warning : theme.primary } })) }],
    }));
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(container.current);
    return () => { resize.disconnect(); unwatchTheme(); chart.dispose(); };
  }, [chartKey, view]);

  return <section className="card lab-card" aria-labelledby="financial-breakdown-title">
    <h2 id="financial-breakdown-title">Состав по отделениям</h2>
    {rows.length ? <><p className="lab-details">Показано отделений с доступной суммой: {rows.length} (не более 10), в выбранной сортировке, ₽. Более светлым цветом показаны частичные суммы; отрицательная экономия отражает рост затрат. Точные значения и покрытие приведены в таблице ниже.</p>
      <div ref={container} className="financial-breakdown-chart" style={{ height: Math.max(220, rows.length * 38 + 60) }} aria-hidden="true" /></>
      : <p>Для выбранных условий нет денежных оценок.</p>}
  </section>;
}

function OfficeFinances({ office, unit, view, resource }: { office: Office; unit: string; view: View; resource: string }) {
  const cost = office.assessment ? office.assessment.known_subtotal_rub : estimated(office.model_cost_rub, office.model_cost_known_rub);
  const savings = office.assessed_savings_rub ?? office.assessed_savings_known_rub;
  const amount = view === "savings" ? savings : cost;
  const partial = view === "savings" ? office.assessed_savings_rub == null && savings != null : office.assessment?.status === "partial";
  return (
    <tr>
      <th scope="row">{office.name}<br /><small>{office.id}{office.resource && ` · ${resources[office.resource as keyof typeof resources]}`}</small></th>
      <td>{view !== "savings" && !office.applicable ? "Ресурс неприменим" : display(amount, money)}{partial && " · частично"}</td>
      <td>{view === "savings" ? `Оценок: ${office.assessments.length}` : office.applicable ? `${office.comparable_days} из ${office.eligible_days} дней` : "Не применим"}</td>
      <td className="financial-details"><details>
      <summary>Детали <span className="visually-hidden">{office.name}</span></summary>
      {view === "overuse" && <><p className="lab-details">
        {office.applicable
          ? `Сопоставимых дней ${office.comparable_days} из ${office.eligible_days}. Оценённые эпизоды ${display(cost, money)}.`
          : "Ресурс неприменим."}
      </p>
      <h4>Эпизоды перерасхода</h4>
      {office.episodes.length ? (
        <ul>
          {office.episodes.map((episode) => (
            <li key={episode.id}>
              <p><strong>{showPeriod(episode.start, episode.end)}</strong> · {display(episode.estimated_cost_rub, money)}</p>
              <p>
                Расход {display(episode.observed)} {unit}, база {display(episode.expected)} {unit},
                превышение {display(episode.excess)} {unit}.
              </p>
              <p>
                Обучение {episode.baseline.start && episode.baseline.end ? showPeriod(episode.baseline.start, episode.baseline.end) : "н/д"}.
                Проверочных дней · {episode.validation.count}. Тарифы · {episode.tariff_ids.join(", ") || "н/д"}.
              </p>
              <a href={`/anomalies?${new URLSearchParams({ office_id: office.id, resource, start: episode.start, end: episode.end })}`}>Открыть диагностику эпизода</a>
            </li>
          ))}
        </ul>
      ) : <p>Эпизодов за период нет.</p>}</>}
      {view === "savings" && <><h4>Оценки работ</h4>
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
                  Постпериод {showPeriod(assessment.start, assessment.end)}, расход {display(assessment.actual_quantity)} {unit}.
                  База {showPeriod(assessment.baseline.start, assessment.baseline.end)}, расход {display(assessment.baseline_quantity)} {unit}.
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
      ) : <p>Подходящих сохранённых оценок нет.</p>}</>}
    </details></td></tr>
  );
}

function exportOffices(offices: Office[], view: View) {
  const textCell = (value: string) => {
    const safe = /^[\s]*[=+\-@]/.test(value) ? `'${value}` : value;
    return `"${safe.replaceAll('"', '""')}"`;
  };
  const amountCell = (value: Value) => value != null && Number.isFinite(Number(value)) ? String(value) : "";
  const rows = offices.map((office) => {
    const amount = view === "savings" ? office.assessed_savings_rub : office.model_cost_rub;
    const known = view === "savings" ? (amount ?? office.assessed_savings_known_rub) :
      (office.assessment ? office.assessment.known_subtotal_rub : estimated(amount, office.model_cost_known_rub));
    return [textCell(office.id), textCell(office.name), textCell(office.resource ?? ""), amountCell(amount), amountCell(known), office.comparable_days, office.eligible_days].join(",");
  });
  const blob = new Blob(["\ufeffoffice_id,name,resource,full_rub,known_rub,comparable_days,eligible_days\r\n", rows.join("\r\n")], {type: "text/csv;charset=utf-8"});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `financial-${view}.csv`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type Filters = { resource: keyof typeof resources | "all"; start: string; end: string };
const initialResource = query.get("resource") ?? "electricity";
const defaults: Filters = { resource: initialResource === "all" || Object.hasOwn(resources, initialResource) ? initialResource as Filters["resource"] : "electricity",
  start: query.get("start") ?? "", end: query.get("end") ?? "" };
type Charge = { amount_rub: Value; known_rub: Value; covered: number; eligible: number };
type LedgerCharge = Charge & { tax_basis_conflict: boolean };
type ChargeReport = { working_current?: (LedgerCharge & {by_resource: Record<string, LedgerCharge>}) | null; current: Charge & { by_resource: Record<string, Charge> }; office_count: number };

function App() {
  const [filters, setFilters] = useState(defaults);
  const [applied, setApplied] = useState(defaults);
  const [scope, setScope] = useState(initialScope);
  const [appliedScope, setAppliedScope] = useState(initialScope);
  const [scopeOffices, setScopeOffices] = useState<ScopeOffice[]>();
  const [scopeError, setScopeError] = useState("");
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [progress, setProgress] = useState("");
  const [search, setSearch] = useState("");
  const [view, setView] = useState<View>(query.get("view") === "savings" ? "savings" : query.get("view") === "charges" ? "charges" : "overuse");
  const [chargeReport, setChargeReport] = useState<ChargeReport>();
  const [chargeResource, setChargeResource] = useState(initialResource === "all" || Object.hasOwn(resources, initialResource) ? initialResource : "all");
  const [appliedChargeResource, setAppliedChargeResource] = useState(chargeResource);
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const [savingsOrder, setSavingsOrder] = useState<"descending" | "negative_first">("descending");
  const scopeKey = scopeParams(appliedScope).toString();
  const regionOptions = [...new Map((scopeOffices ?? []).map((office) => [office.region_id, office.region_name || office.region_id]))]
    .sort((a, b) => a[1].localeCompare(b[1], "ru"));
  const regionalOffices = (scopeOffices ?? []).filter((office) => !scope.regions.length || scope.regions.includes(office.region_id));
  const groups = [...new Set(regionalOffices.flatMap((office) => office.group_id ? [office.group_id] : []))].sort();
  const availableOffices = regionalOffices.filter((office) => !scope.group || office.group_id === scope.group);

  useEffect(() => {
    const controller = new AbortController();
    async function loadScope() {
      try {
        await window.peiSession;
        const response = await fetch("/api/operations/offices", { signal: controller.signal });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Не удалось загрузить доступную область.");
        if (!controller.signal.aborted) setScopeOffices(data.offices);
      } catch (error) {
        if (!controller.signal.aborted) setScopeError(error instanceof Error ? error.message : "Не удалось загрузить доступную область.");
      }
    }
    void loadScope();
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams(scopeKey);
    params.set("resource", view === "charges" ? appliedChargeResource : applied.resource);
    if (applied.start) params.set("start", applied.start);
    if (applied.end) params.set("end", applied.end);
    setError("");
    setProgress("");
    setBusy(true);
    async function load() {
      try {
        if (view === "charges") {
          const end = applied.end || (applied.start ? calendarMonthContaining(applied.start).end : "2026-10-01");
          const start = applied.start || previousCalendarPeriod(new Date(`${end}T12:00:00`), "month").start;
          const prior = previousYearPeriod({ start, end });
          params.set("start", start); params.set("end", end);
          params.set("reference_start", prior.start); params.set("reference_end", prior.end);
          const data = await fetchCharges(params, controller.signal);
          if (controller.signal.aborted) return;
          setChargeReport(data);
          setFilters({ ...applied, start: params.get("start")!, end: params.get("end")! });
          return;
        }
        const data = await fetchFinancialJob<Report>(
          JSON.stringify({ query: params.toString() }), controller.signal, setProgress,
        );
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
          setChargeReport(undefined);
          setError(error instanceof Error ? error.message : "Не удалось загрузить финансовый отчёт.");
        }
      } finally {
        if (!controller.signal.aborted) setBusy(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [applied, view, appliedChargeResource, scopeKey]);

  useEffect(() => {
    const url = new URLSearchParams(scopeKey);
    url.set("view", view);
    url.set("resource", view === "charges" ? appliedChargeResource : applied.resource);
    if (applied.start) url.set("start", applied.start);
    if (applied.end) url.set("end", applied.end);
    history.replaceState(history.state, "", `/financial?${url}`);
  }, [applied, view, appliedChargeResource, scopeKey]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPage(0);
    setApplied({ ...filters });
    setAppliedScope({ ...scope, regions: [...scope.regions] });
    setAppliedChargeResource(chargeResource);
  }

  function changeView(next: View) {
    if (next === view) return;
    if (next === "charges") {
      setChargeResource(applied.resource);
      setAppliedChargeResource(applied.resource);
    } else if (view === "charges") {
      const resource = appliedChargeResource as Filters["resource"];
      setFilters((current) => ({ ...current, resource }));
      setApplied((current) => ({ ...current, resource }));
    }
    setStatus(""); setPage(0); setView(next);
  }

  const text = search.trim().toLocaleLowerCase("ru");
  const offices = report?.offices.filter((office) => {
    if (!`${office.name} ${office.id}`.toLocaleLowerCase("ru").includes(text)) return false;
    const amount = view === "savings" ? office.assessed_savings_rub : office.model_cost_rub;
    if (status === "positive") return view === "savings" ? Number(amount) > 0 : Number(estimated(amount, office.model_cost_known_rub)) > 0;
    if (status === "negative") return Number(amount) < 0;
    if (status === "zero") return amount != null && Number(amount) === 0;
    if (status === "partial") return office.assessment?.status === "partial";
    if (status === "not_applicable") return !office.applicable;
    if (status === "unknown") return view === "savings" ? amount == null :
      office.assessment?.status === "unavailable" || (!office.assessment && office.applicable && amount == null);
    return view !== "savings" || office.assessments.length > 0;
  }) ?? [];
  if (view === "savings") offices.sort((a, b) => Number(a.assessed_savings_rub == null) - Number(b.assessed_savings_rub == null)
    || (savingsOrder === "negative_first" ? Number(a.assessed_savings_rub) - Number(b.assessed_savings_rub) : Number(b.assessed_savings_rub) - Number(a.assessed_savings_rub)) || a.id.localeCompare(b.id));
  const views: [View, string][] = [["overuse", "Избыточные расходы"], ["savings", "Подтверждённая экономия"], ["charges", "Начисления"]];
  return (
    <>
      <section className="page-header"><h1>Финансы сети</h1></section>
      <div className="mode-switch" role="group" aria-label="Раздел финансов">
        {views.map(([key, title]) => <button key={key} type="button" className="button" aria-pressed={key === view}
          onClick={() => changeView(key)}>{title}</button>)}
      </div>
      <section className="card lab-card" aria-label="Параметры отчёта">
        <form className="lab-form" onSubmit={submit}>
          <SearchableSelect label="Регионы" multiple value={scope.regions} disabled={busy || !scopeOffices}
            options={[{ value: "", label: "Все доступные регионы" }, ...regionOptions.map(([value, label]) => ({ value, label }))]}
            onChange={(regions) => setScope({ regions, group: "", office: "" })} />
          <label className="field">Группа
            <select value={scope.group} disabled={busy || !scopeOffices} onChange={(event) => setScope({ ...scope, group: event.target.value, office: "" })}>
              <option value="">Все группы</option>{groups.map((group) => <option key={group} value={group}>{group}</option>)}
            </select>
          </label>
          <SearchableSelect label="Отделение" value={scope.office} disabled={busy || !scopeOffices}
            options={[{ value: "", label: "Все доступные отделения" }, ...availableOffices.map((office) => ({ value: office.id, label: office.name, search: office.region_name }))]}
            onChange={(office) => setScope({ ...scope, office })} />
          <label className="field">Ресурс
            <select aria-label="Ресурс" value={view === "charges" ? chargeResource : filters.resource} disabled={busy}
              onChange={(event) => view === "charges" ? setChargeResource(event.target.value) : setFilters({ ...filters, resource: event.target.value as Filters["resource"] })}>
              <option value="all">Все ресурсы</option>
              {Object.entries(resources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label className="field">Начало периода
            <input type="date" value={filters.start} disabled={busy}
              onChange={(event) => setFilters({ ...filters, start: event.target.value })} />
          </label>
          <label className="field">По дату включительно
            <input type="date" value={isCalendarDate(filters.end) ? addDays(filters.end, -1) : ""} disabled={busy}
              onChange={(event) => setFilters({ ...filters, end: isCalendarDate(event.target.value) ? addDays(event.target.value, 1) : "" })} />
          </label>
          <button className="button button-primary" type="submit" disabled={busy}>Показать отчёт</button>
          <button className="button button-subtle" type="button" onClick={() => location.assign(`/financial?${new URLSearchParams({ view })}`)}>Сбросить все фильтры</button>
        </form>
        {scopeError && <p role="alert">{scopeError} Обновите страницу для повторной загрузки списка.</p>}
        {busy && <p className="lab-details" role="status">{progress || "Загружаем отчёт…"}</p>}
        {error && <p role="alert">{error}</p>}
      </section>
      {!busy && view === "charges" && chargeReport && <section className="card lab-card">
        <h2>Переменные начисления по архиву</h2>
        <p>{display(chargeReport.current.known_rub, money)} · {chargeReport.current.covered}/{chargeReport.current.eligible} начислений · {chargeReport.office_count} ОПС</p>
        {chargeReport.current.amount_rub == null && <p>Полный итог недоступен. Показаны доступные начисления.</p>}
        <div className="table-wrap"><table><thead><tr><th>Ресурс</th><th>Сумма по доступным данным</th><th>Покрытие</th></tr></thead>
          <tbody>{Object.entries(chargeReport.current.by_resource).map(([name, amount]) => <tr key={name}><th scope="row">{resources[name as keyof typeof resources]}</th><td>{display(amount.known_rub, money)}</td><td>{amount.covered}/{amount.eligible}</td></tr>)}</tbody>
        </table></div>
      </section>}
      {!busy && view === "charges" && chargeReport?.working_current && <section className="card lab-card">
        <h2>Начисления рабочих ОПС</h2>
        <p>Переменная часть по подтверждённым показаниям и тарифам.</p>
        <p>{display(chargeReport.working_current.known_rub, money)} · {chargeReport.working_current.covered}/{chargeReport.working_current.eligible} пар ОПС и ресурс</p>
        {chargeReport.working_current.tax_basis_conflict && <p>Итог недоступен из-за разной основы НДС.</p>}
        <div className="table-wrap"><table>
          <thead><tr><th scope="col">Ресурс</th><th scope="col">Известная сумма</th><th scope="col">Покрытие</th></tr></thead>
          <tbody>{Object.entries(chargeReport.working_current.by_resource).map(([name, amount]) => <tr key={name}>
            <th scope="row">{resources[name as keyof typeof resources]}</th>
            <td>{amount.tax_basis_conflict ? "Разная основа НДС" : display(amount.known_rub, money)}</td>
            <td>{amount.covered}/{amount.eligible}</td>
          </tr>)}</tbody>
        </table></div>
      </section>}
      {!busy && view !== "charges" && report && (
        <>
          <ReportSummary report={report} view={view} />
          <section className="card lab-card" aria-labelledby="financial-offices">
            <h2 id="financial-offices">Отделения, эпизоды и работы</h2>
            <label className="field">Найти ОПС
              <input type="search" value={search} onChange={(event) => { setSearch(event.target.value); setPage(0); }} />
            </label>
            <label className="field">Результат
              <select value={status} onChange={(event) => { setStatus(event.target.value); setPage(0); }}>
                <option value="">Все</option><option value="positive">{view === "savings" ? "Положительный эффект" : "Есть перерасход"}</option>
                {view === "savings" ? <option value="negative">Отрицательный эффект</option> : <option value="partial">Частичные данные</option>}
                <option value="zero">Ноль</option><option value="unknown">Нет оценки</option>
                {view !== "savings" && <option value="not_applicable">Ресурс неприменим</option>}
              </select>
            </label>
            {view === "savings" && <label className="field">Сортировка экономии
              <select value={savingsOrder} onChange={(event) => { setSavingsOrder(event.target.value as typeof savingsOrder); setPage(0); }}>
                <option value="descending">Сначала большая экономия</option>
                <option value="negative_first">Сначала отрицательный эффект</option>
              </select>
            </label>}
            <p>Найдено отделений · {offices.length}</p>
            <button type="button" className="button button-subtle" disabled={!offices.length} onClick={() => exportOffices(offices, view)}>Выгрузить найденные ОПС</button>
            <button type="button" className="button button-subtle" onClick={() => { setSearch(""); setStatus(""); setSavingsOrder("descending"); setPage(0); }}>Сбросить фильтры списка</button>
          </section>
          <FinancialBreakdown offices={offices} view={view} />
          {offices.length ? <div className="card lab-card table-wrap"><table>
            <thead><tr><th scope="col">Отделение</th><th scope="col">{view === "savings" ? "Экономия" : "Перерасход"}, ₽</th><th scope="col">{view === "savings" ? "Подтверждённые работы" : "Покрытие"}</th><th scope="col">Расшифровка</th></tr></thead>
            <tbody>{offices.slice(page * 20, page * 20 + 20).map((office) => (
              <OfficeFinances key={`${office.id}/${office.resource ?? ""}`} office={office} unit={units[office.unit ?? report.unit ?? ""] ?? office.unit ?? report.unit ?? ""} view={view} resource={office.resource ?? applied.resource} />
            ))}</tbody></table></div> : <p>Подходящих отделений нет.</p>}
          {offices.length > 20 && <div className="lab-actions">
            <button type="button" className="button" disabled={!page} onClick={() => setPage(page - 1)}>Назад</button>
            <span>Страница {page + 1} из {Math.ceil(offices.length / 20)}</span>
            <button type="button" className="button" disabled={(page + 1) * 20 >= offices.length} onClick={() => setPage(page + 1)}>Дальше</button>
          </div>}
        </>
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
