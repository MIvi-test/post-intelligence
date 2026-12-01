import { useEffect, useRef, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { init, watchChartPalette } from "./charts";
import { SearchableSelect } from "./entity-search";
import { fetchFinancialJob } from "./financial-jobs";
import { officeCalendarDate, periodDays, previousCalendarPeriod, previousYearPeriod, type CalendarPreset } from "./resource-periods";
import "./home.css";

type Office = { id: string; code?: string; name: string; address_label?: string; region_id: string; group_id?: string; timezone: string; resources?: string[] };
type Consumption = {
  current?: { quantity: string | null; variable_charge_rub: string | null };
  reference?: { quantity: string | null };
  comparison?: {
    quantity_unit: string;
    quantity: { current: string | null; reference: string | null; relative: number | null };
  };
};
type Report = Consumption & {
  unit: string;
  reason?: string;
  source: { archive_start: string; archive_end_exclusive: string };
  archive_estimate?: Consumption & { source: "synthetic_monthly_charges" };
};
type Incident = { id: string; title: string; office_id: string; resource: string; work_status: string | null; safety_priority?: boolean; due_at: string | null; assignee: string | null };
type Resource = keyof typeof resources;
type ResourceFilter = Resource | "all";
type Amount = { amount_rub: string | null; known_rub: string | null; covered: number; eligible: number };
type Summary = { office_count: number; archive_office_count: number; overdue_works: number; current: Amount; reference: Amount; working_current?: (Amount & {tax_basis_conflict: boolean}) | null };
type Finance = { assessment?: { known_subtotal_rub: string | null }; summary: { model_cost_rub: string | null; model_cost_known_rub: string | null; comparable_days: number; eligible_days: number;
  assessed_savings_rub: string | null; assessed_savings_known_rub: string | null; assessed_works: number } };
type Preset = CalendarPreset | "archive";
type RequestState<T> = { key: string; data?: T; error?: string };

const resources = {
  electricity: "Электричество",
  heat: "Тепло",
  water: "Вода",
  gas: "Газ",
};
const presets = {
  archive: "Месяц из архива",
  month: "Прошлый месяц",
  quarter: "Прошлый квартал",
  year: "Прошлый год",
};
const units: Record<string, string> = { kWh: "кВт·ч", m3: "м³", Gcal: "Гкал" };
const workStatuses: Record<string, string> = { planned: "Запланирована", assigned: "Назначена", accepted: "Принята", in_progress: "В работе", completed: "Ожидает приёмки", rejected: "Отклонена" };
const regions = new Intl.DisplayNames(["ru"], { type: "region" });
const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const money = new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", minimumFractionDigits: 0, maximumFractionDigits: 2,
});
const dates = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" });
const monthsOnly = new Intl.DateTimeFormat("ru-RU", { month: "2-digit", year: "numeric", timeZone: "UTC" });
const params = new URLSearchParams(location.search);
const legacyResource = params.has("office_id") || params.has("mode") || ["#import", "#reading-import", "#recommendations"].includes(location.hash);
const initialOffice = params.get("office") || "";
const initialRegions = [...new Set(params.getAll("region").filter(Boolean))];
const initialGroup = params.get("group") ?? "";
const initialPreset = params.get("period") as Preset;
const initialResource = params.get("resource") as Resource;
const archiveRange = { start: "2026-08-01", end: "2026-09-01" };

function dateRange(start: string, end: string) {
  const last = new Date(end);
  last.setUTCDate(last.getUTCDate() - 1);
  return dates.format(new Date(start)) + " — " + dates.format(last);
}

async function fetchData<T>(path: string, options: RequestInit): Promise<T> {
  const response = await fetch(path, options);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.error || "Сервер не смог загрузить данные.");
  }
  return response.json();
}

function fetchFinancialMetrics(_path: string, options: RequestInit) {
  return fetchFinancialJob<Finance>(options.body!, options.signal!);
}

function useData<T>(path: string, payload = "", load: (path: string, options: RequestInit) => Promise<T> = fetchData) {
  const key = path + payload;
  const [state, setState] = useState<RequestState<T>>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      setState({ key });
      try {
        const data = await load(path, {
          signal: controller.signal,
          ...(payload ? { method: "POST", headers: { "Content-Type": "application/json" }, body: payload } : {}),
        });
        if (!controller.signal.aborted) setState({ key, data });
      } catch (cause) {
        if (!controller.signal.aborted) {
          setState({ key, error: cause instanceof TypeError ? "Нет связи с сервером." : (cause as Error).message });
        }
      }
    }, payload ? 250 : 0);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [key, path, payload, load, attempt]);
  return {
    data: state?.key === key ? state.data : undefined,
    error: state?.key === key ? state.error : undefined,
    busy: Boolean(path && (state?.key !== key || (!state.data && !state.error))),
    retry: () => {
      setState(undefined);
      setAttempt((value) => value + 1);
    },
  };
}

function Metric({ label, value, note, href, busy, tone }: {
  label: string; value: ReactNode; note: string; href: string; busy?: boolean; tone?: "success" | "danger";
}) {
  return <a className="card metric home-metric" href={href} aria-busy={busy}>
    <span className="metric-label">{label}</span>
    <strong data-tone={tone} className={busy ? "home-skeleton home-skeleton-value" : undefined}>{busy ? "Загрузка" : value}</strong>
    <span className="metric-caption">{note}</span>
    <span aria-hidden="true" className="home-metric-arrow">↗</span>
  </a>;
}

function LoadError({ text, retry }: { text: string; retry: () => void }) {
  return <div className="home-error" role="alert">
    <p>{text}</p>
    <button type="button" className="button button-subtle" onClick={retry}>Повторить загрузку</button>
  </div>;
}

function ComparisonChart({ values, labels, unit }: { values: readonly (string | null)[]; labels: readonly string[]; unit: string }) {
  const container = useRef<HTMLDivElement>(null);
  const first = values[0], second = values[1];
  const labelA = labels[0], labelB = labels[1];
  useEffect(() => {
    if (!container.current) return;
    const chart = init(container.current);
    const unwatchTheme = watchChartPalette((theme) => {
      chart.setOption({
        grid: { left: 10, right: 68, top: 10, bottom: 8, containLabel: true },
        xAxis: { type: "value", axisLabel: { color: theme.muted, formatter: (value: number) => numbers.format(value) }, splitLine: { lineStyle: { color: theme.line } } },
        yAxis: {
          type: "category", data: ["Период сравнения", "Выбранный период"],
          axisLabel: { color: theme.ink }, axisTick: { show: false },
        },
        series: [{
          type: "bar", barMaxWidth: 44,
          label: { show: true, position: "right", color: theme.ink, formatter: (row: { value: number }) => numbers.format(row.value) },
          data: [
            { value: second == null ? null : Number(second), itemStyle: { color: theme.secondary } },
            { value: first == null ? null : Number(first), itemStyle: { color: theme.primary } },
          ],
        }],
      });
    });
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(container.current);
    return () => { resize.disconnect(); unwatchTheme(); chart.dispose(); };
  }, [first, second]);
  return <>
    <div ref={container} className="home-chart" aria-hidden="true" />
    <dl className="home-chart-values">
      {([first, second] as const).map((value, index) => <div key={index}>
        <dt>{index === 0 ? labelA : labelB}</dt>
        <dd>{value == null ? "Недостаточно данных" : numbers.format(Number(value)) + " " + unit}</dd>
      </div>)}
    </dl>
  </>;
}

type MonthCharge = { start: string; end: string; amount: Amount; working: boolean };

function MonthlyTrend({ scope, end, enabled }: { scope: string; end: string; enabled: boolean }) {
  const [months, setMonths] = useState<3 | 6 | 12>(3);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ key: string; rows?: MonthCharge[]; error?: string; progress?: number }>();
  const key = `${scope}|${end}|${months}|${attempt}`;
  const data = state?.key === key ? state : undefined;
  const chartNode = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const boundary = new Date(`${end}T00:00:00Z`);
    if (!Number.isFinite(boundary.getTime()) || boundary.getUTCDate() !== 1) return;
    const monthStart = (offset: number) => new Date(Date.UTC(boundary.getUTCFullYear(), boundary.getUTCMonth() + offset, 1)).toISOString().slice(0, 10);
    async function load() {
      setState({ key, progress: 0 });
      const rows: MonthCharge[] = [];
      try {
        for (let offset = -months; offset < 0; offset += 1) {
          const start = monthStart(offset), finish = monthStart(offset + 1);
          const query = new URLSearchParams(scope);
          query.set("start", start); query.set("end", finish);
          query.set("reference_start", start); query.set("reference_end", finish);
          const summary = await fetchData<Summary>(`/api/home/summary?${query}`, { signal: controller.signal });
          rows.push({ start, end: finish, amount: summary.current, working: Boolean(summary.working_current?.eligible) });
          if (!controller.signal.aborted) setState({ key, progress: rows.length });
        }
        if (!controller.signal.aborted) setState({ key, rows });
      } catch (error) {
        if (!controller.signal.aborted) setState({ key, error: error instanceof TypeError ? "Нет связи с сервером." : (error as Error).message });
      }
    }
    void load();
    return () => controller.abort();
  }, [scope, end, months, enabled, key]);

  useEffect(() => {
    if (!chartNode.current || !data?.rows) return;
    const rows = data.rows;
    const chart = init(chartNode.current);
    const unwatchTheme = watchChartPalette((theme) => chart.setOption({
      grid: { left: 12, right: 12, top: 24, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis", valueFormatter: (value: number | null) => value == null ? "Нет полной оценки" : `${numbers.format(value)} ₽` },
      xAxis: { type: "category", data: rows.map((row) => monthsOnly.format(new Date(row.start))), axisLabel: { color: theme.muted } },
      yAxis: { type: "value", axisLabel: { color: theme.muted, formatter: (value: number) => numbers.format(value) }, splitLine: { lineStyle: { color: theme.line } } },
      series: [{ type: "bar", name: "Начисления", barMaxWidth: 48, itemStyle: { color: theme.primary },
        data: rows.map((row) => row.amount.amount_rub == null ? null : Number(row.amount.amount_rub)) }],
    }));
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(chartNode.current);
    return () => { resize.disconnect(); unwatchTheme(); chart.dispose(); };
  }, [data?.rows]);

  return <section className="card home-chart-card" aria-labelledby="home-trend-title" aria-busy={enabled && !data?.rows && !data?.error}>
    <div className="home-section-heading"><div><h2 id="home-trend-title">Динамика начислений</h2>
      <p>Помесячная переменная часть по архиву; выбранная область и ресурс.</p></div>
      <div className="home-trend-period" role="group" aria-label="Число месяцев">{([3, 6, 12] as const).map((count) =>
        <button key={count} type="button" className="button button-subtle" aria-pressed={months === count} onClick={() => setMonths(count)}>{count} мес.</button>)}</div>
    </div>
    {!enabled || (!data?.rows && !data?.error) ? <p role="status">Загрузка помесячных данных{data?.progress ? `: ${data.progress} из ${months}` : ""}…</p>
      : data.error ? <LoadError text={`Не удалось загрузить динамику. ${data.error}`} retry={() => setAttempt((value) => value + 1)} />
      : <><div ref={chartNode} className="home-chart" aria-hidden="true" />
        <div className="table-wrap"><table><thead><tr><th scope="col">Месяц</th><th scope="col">Начисления, ₽</th><th scope="col">Покрытие</th></tr></thead>
          <tbody>{data.rows?.map(({ start, end: finish, amount }) => <tr key={start}><th scope="row">{dateRange(start, finish)}</th>
            <td>{amount.amount_rub != null ? money.format(Number(amount.amount_rub)) : amount.known_rub != null ? `Частично: ${money.format(Number(amount.known_rub))}` : "Нет данных"}</td>
            <td>{amount.covered} из {amount.eligible}</td></tr>)}</tbody></table></div>
        {data.rows?.some((row) => row.working) && <p className="home-source">Рабочие ОПС без архивных начислений в график не включены; данные их учёта показаны отдельно в показателях главной.</p>}
        <p className="home-source">На графике показаны только месяцы с полным покрытием. Частичные суммы и пропуски приведены в таблице; это начисления, не подтверждённая экономия. Базовая линия, перерасход и экономия в эту динамику пока не включены.</p></>}
  </section>;
}

function Home() {
  const [role, setRole] = useState("");
  const [regionIds, setRegionIds] = useState(initialRegions);
  const [group, setGroup] = useState(initialGroup);
  const [officeId, setOfficeId] = useState(initialOffice);
  const [resource, setResource] = useState<ResourceFilter>(Object.hasOwn(resources, initialResource) ? initialResource : "all");
  const [preset, setPreset] = useState<Preset>(Object.hasOwn(presets, initialPreset) ? initialPreset : "archive");
  const officeQuery = useData<{ offices: Office[]; dataset_id: string; archive_end_exclusive: string }>("/api/offices");
  const incidents = useData<{ incidents: Incident[]; offices: Office[] }>("/api/incidents");
  const offices = officeQuery.data?.offices ?? [];
  const accessibleOffices = incidents.data?.offices ?? offices;
  const regionOptions = [...new Set([...accessibleOffices, ...offices].map((office) => office.region_id))]
    .sort((a, b) => regionName(a).localeCompare(regionName(b), "ru"));
  const officeRole = role === "employee" || role === "office_manager";
  const inRegion = (item: Office) => !regionIds.length || regionIds.includes(item.region_id);
  const officeGroups = [...new Set(offices.filter(inRegion).flatMap((item) => item.group_id ? [item.group_id] : []))].sort();
  const filtered = offices.filter((item) => inRegion(item) && (!group || item.group_id === group));
  const office = filtered.find((item) => item.id === officeId) ?? (officeRole ? filtered[0] : undefined);
  const firstApplicableOffice = filtered.find((item) => item.resources?.includes(resource));
  const scopeOffice = office ?? (officeRole ? accessibleOffices.find(inRegion) : undefined);
  const lastArchive = officeQuery.data?.archive_end_exclusive;
  const archiveMonth = lastArchive ? previousCalendarPeriod(new Date(`${lastArchive}T12:00:00`), "month") : archiveRange;
  const range = preset === "archive" ? archiveMonth : previousCalendarPeriod(officeCalendarDate(scopeOffice?.timezone), preset);
  const reference = previousYearPeriod(range);
  const resourceParams = new URLSearchParams({
    resource: resource === "all" ? "electricity" : resource, start: range.start, end: range.end, reference_start: reference.start, reference_end: reference.end,
    ...(office ? { office_id: office.id } : {}),
  });
  const report = useData<Report>(office && resource !== "all" ? "/api/demo" : "", JSON.stringify({
    mode: "monthly", office_id: office?.id, resource, ...range,
    reference_start: reference.start, reference_end: reference.end,
    normalize_daily: periodDays(range.start, range.end) !== periodDays(reference.start, reference.end),
    include_archive_estimate: true,
  }));
  const scopedQuery = new URLSearchParams({start: range.start, end: range.end});
  for (const id of regionIds) scopedQuery.append("region", id);
  if (group) scopedQuery.set("group", group);
  if (scopeOffice) scopedQuery.set("office_id", scopeOffice.id);
  const summaryQuery = new URLSearchParams(scopedQuery);
  summaryQuery.set("resource", resource);
  summaryQuery.set("reference_start", reference.start);
  summaryQuery.set("reference_end", reference.end);
  const financeQuery = new URLSearchParams(scopedQuery);
  financeQuery.set("resource", resource === "all" ? "electricity" : resource);
  const financeUrl = "/financial?" + financeQuery;
  const chargesUrl = "/financial?" + summaryQuery + "&view=charges";
  const rangeCovered = lastArchive && range.end <= lastArchive;
  const summary = useData<Summary>(officeQuery.data && role ? "/api/home/summary?" + summaryQuery : "");
  const financial = useData<Finance>(
    rangeCovered && role ? "/api/financial/jobs" : "",
    JSON.stringify({ query: financeQuery.toString() }), fetchFinancialMetrics,
  );
  const regionOfficeIds = scopeOffice ? new Set([scopeOffice.id])
    : group || regionIds.length ? new Set(accessibleOffices.filter(item => inRegion(item) && (!group || item.group_id === group)).map(item => item.id))
    : null;
  const active = incidents.data?.incidents.filter((item) =>
    item.work_status !== "verified" && item.work_status !== "cancelled" &&
    (resource === "all" || resource === item.resource) &&
    (!regionOfficeIds || regionOfficeIds.has(item.office_id))).sort((a, b) => {
      const deadline = (item: Incident) => item.due_at && Number.isFinite(Date.parse(item.due_at)) ? Date.parse(item.due_at) : Infinity;
      return Number(Boolean(b.safety_priority)) - Number(Boolean(a.safety_priority)) || deadline(a) - deadline(b) || a.id.localeCompare(b.id);
    });
  const incidentScope = new URLSearchParams();
  for (const id of regionIds) incidentScope.append("region", id);
  if (group) incidentScope.set("group", group);
  if (scopeOffice) incidentScope.set("office_id", scopeOffice.id);
  if (resource !== "all") incidentScope.set("resource", resource);
  const incidentUrl = "/incidents?" + incidentScope;
  const critical = active?.filter(item => item.safety_priority === true);
  const attentionOffices = new Map(incidents.data?.offices.map((item) => [item.id, item]) ?? []);
  const resourceUrl = office && resource !== "all" ? "/resources?" + resourceParams : chargesUrl;
  const officeParams = scopeOffice ? "?" + new URLSearchParams({ office_id: scopeOffice.id }) : "";
  const portfolioScope = new URLSearchParams();
  for (const id of regionIds) portfolioScope.append("region", id);
  if (group) portfolioScope.set("group", group);
  if (scopeOffice) portfolioScope.set("office_id", scopeOffice.id);
  if (resource !== "all") portfolioScope.set("resource", resource);
  const portfolioUrl = "/savings-portfolio" + (portfolioScope.size ? `?${portfolioScope}` : "");
  const readingsUrl = office ? "/resources?" + resourceParams + "&view=import#reading-import" : scopeOffice ? "/office-energy" + officeParams : "";
  const estimate = report.data?.current?.quantity == null && report.data?.reference?.quantity == null
    ? report.data?.archive_estimate : undefined;
  const consumption = estimate ?? report.data;
  const chart = consumption?.comparison?.quantity;
  const aggregated = !office || resource === "all";
  const first = aggregated ? summary.data?.current.amount_rub ?? null : chart?.current ?? null;
  const second = aggregated ? summary.data?.reference.amount_rub ?? null : chart?.reference ?? null;
  const chartUnit = aggregated ? "₽" : consumption?.comparison?.quantity_unit ?? report.data?.unit ?? "";
  const localizedUnit = chartUnit.split("/").map((part) => units[part] ?? (part === "day" ? "день" : part)).join("/");

  useEffect(() => {
    void window.peiSession.then((state) => setRole((state as { role?: string } | undefined)?.role ?? "guest"));
  }, []);
  useEffect(() => {
    const query = new URLSearchParams({ resource, period: preset });
    for (const id of regionIds) query.append("region", id);
    if (group) query.set("group", group);
    if (officeId) query.set("office", officeId);
    history.replaceState(history.state, "", "/?" + query);
  }, [regionIds, group, officeId, resource, preset]);

  const resourceTitle = resource === "all" ? "Все ресурсы" : resources[resource];
  const unavailable = !office ? "Для доступных отделений нет данных в архиве потребления."
    : report.data?.reason === "resource_not_applicable" ? "Этот ресурс не учитывается для выбранного отделения."
    : report.data?.source && (range.start < report.data.source.archive_start || range.end > report.data.source.archive_end_exclusive)
      ? "Выбранный период выходит за пределы демонстрационного архива."
    : report.data?.reason === "no_primary_cumulative_meter" ? "Для выбранного ресурса нет основного прибора и полной месячной оценки в архиве."
    : "За эти даты нет достаточных показаний для сравнения.";
  const charge = aggregated ? summary.data?.current.known_rub : consumption?.current?.variable_charge_rub;
  const relative = aggregated ? null : chart?.relative ?? null;
  const scopeName = scopeOffice?.name ?? (group || (regionIds.length ? "Выбранные регионы" : "Вся доступная сеть"));
  const spendNote = aggregated ? `Модельная переменная часть · ${summary.data?.current.covered ?? 0}/${summary.data?.current.eligible ?? 0} начислений`
    : (estimate ? "Модельное начисление · " : "Переменная часть · ") + scopeName;
  const financialSummary = financial.data?.summary;
  const episodeCost = financial.data?.assessment ? financial.data.assessment.known_subtotal_rub : financialSummary?.model_cost_rub ?? (Number(financialSummary?.model_cost_known_rub) > 0 ? financialSummary?.model_cost_known_rub : null);

  return <>
    <section className="page-header">
      <div>
        <h1>{officeRole ? "Моё отделение" : "Главная"}</h1>
        <p>{scopeName} · {dateRange(range.start, range.end)}</p>
      </div>
    </section>
    <section className="card home-filters" aria-label="Область обзора">
      {!officeRole && <SearchableSelect label="Регионы" multiple value={regionIds} onChange={(ids) => {
        setRegionIds(ids);
        if (group && !offices.some(item => item.group_id === group && (!ids.length || ids.includes(item.region_id)))) setGroup("");
        if (ids.length && office && !ids.includes(office.region_id)) setOfficeId("");
      }}
        options={[{ value: "", label: "Все доступные регионы" }, ...regionOptions.map((id) => ({ value: id, label: regionName(id) }))]}
        disabled={!regionOptions.length} />}
      {!officeRole && <SearchableSelect label="Группа" value={group} onChange={(value) => {
        setGroup(value);
        if (value && office?.group_id !== value) setOfficeId("");
      }} options={[{ value: "", label: "Все группы" }, ...officeGroups.map(value => ({ value, label: value }))]} />}
      <SearchableSelect label="Отделение для расчёта" value={office?.id ?? ""} onChange={setOfficeId}
        options={[...(!officeRole ? [{ value: "", label: "Все отделения" }] : []), ...filtered.map((item) => ({ value: item.id, label: resource !== "all" && item.resources && !item.resources.includes(resource)
          ? `${item.name} · ресурс не учитывается` : item.name,
          search: [item.code, item.address_label, item.region_id].filter(Boolean).join(" ") }))]}
        disabled={officeQuery.busy || !filtered.length} />
      <label className="field">Ресурс
        <select value={resource} onChange={(event) => setResource(event.target.value as ResourceFilter)}>
          <option value="all">Все ресурсы (₽)</option>
          {Object.entries(resources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <label className="field">Период
        <select value={preset} onChange={(event) => setPreset(event.target.value as Preset)}>
          {Object.entries(presets).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      {role && readingsUrl && (window.peiCan("energy.import") || (!office && window.peiCan("energy.ledger.write"))) && <a className="button button-primary" href={readingsUrl}>Внести показания</a>}
      {resource !== "all" && office?.resources && !office.resources.includes(resource) && firstApplicableOffice && (
        <button type="button" className="button" onClick={() => setOfficeId(firstApplicableOffice.id)}>Выбрать ОПС с учётом ресурса</button>
      )}
    </section>
    {officeQuery.error && <LoadError text={"Не удалось загрузить отделения. " + officeQuery.error} retry={officeQuery.retry} />}
    <section className="home-metrics" aria-label="Показатели">
      <Metric label="Расходы на ресурсы" value={charge == null ? "Нет расчёта" : money.format(Number(charge))}
        note={spendNote} href={resourceUrl} busy={officeQuery.busy || (aggregated ? summary.busy : report.busy)} />
      {!aggregated && <Metric label="Изменение расхода" value={relative == null ? "Нет сравнения" : `${Number(relative) > 0 ? "+" : ""}${numbers.format(Number(relative) * 100)} %`}
        note={relative == null ? "К тому же периоду прошлого года" : `${Number(relative) > 0 ? "Рост расхода" : Number(relative) < 0 ? "Снижение расхода" : "Без изменения"}${estimate ? " · модельные данные" : ""}`}
        tone={!estimate && relative ? Number(relative) > 0 ? "danger" : "success" : undefined} href={resourceUrl} busy={report.busy} />}
      {summary.data?.working_current && <Metric label="Начисления рабочих ОПС"
        value={summary.data.working_current.known_rub == null ? "Нет оценки" : money.format(Number(summary.data.working_current.known_rub))}
        note={summary.data.working_current.tax_basis_conflict ? "Разная основа НДС" :
          `${summary.data.working_current.amount_rub == null ? "Известная сумма · " : ""}${summary.data.working_current.covered}/${summary.data.working_current.eligible} пар ОПС и ресурс · переменная часть`}
        href={scopeOffice && !office ? "/office-energy" + officeParams : "/registry"} busy={summary.busy} />}
      <Metric label="Избыточные расходы" value={episodeCost == null ? "Нет оценки" : money.format(Number(episodeCost))}
        note={`${resource === "all" ? "Электричество · " : ""}${financialSummary ? `${financialSummary.model_cost_rub == null ? "Частичная оценка · " : ""}${financialSummary.comparable_days}/${financialSummary.eligible_days} дней` : financial.error || "По эпизодам архива"}`}
        href={financeUrl} busy={financial.busy} />
      <Metric label="Подтверждённая экономия" value={financialSummary?.assessed_works === 0 ? "Нет подтверждённых оценок" : financialSummary?.assessed_savings_rub == null ? "Нет полного итога" : money.format(Number(financialSummary.assessed_savings_rub))}
        note={`${resource === "all" ? "Электричество · " : ""}${financialSummary ? `${financialSummary.assessed_works} подтверждённых оценок` : "По проверенным работам"}`}
        tone={Number(financialSummary?.assessed_savings_rub) > 0 ? "success" : Number(financialSummary?.assessed_savings_rub) < 0 ? "danger" : undefined}
        href={financeUrl + "&view=savings"} busy={financial.busy} />
      <Metric label="Доступные отделения" value={summary.data?.office_count ?? "—"} note={scopeName} href="/registry" busy={summary.busy} />
      <Metric label="Полнота начислений" value={summary.data?.current.eligible ? `${summary.data.current.covered}/${summary.data.current.eligible}` : "Нет данных"}
        note="Строки по ОПС, ресурсам и полным месяцам" href={chargesUrl} busy={summary.busy} />
      <Metric label="Потенциал экономии" value="Рассчитать" note="Выберите бюджет и горизонт в портфеле" href={portfolioUrl} />
      <Metric label="Открытые инциденты" value={active?.length ?? "—"} note="Состояние сейчас" href={incidentUrl} busy={incidents.busy} />
      <Metric label="Критические инциденты" value={critical?.length ?? "—"} note="С приоритетом безопасности" href={incidentUrl + (incidentScope.size ? "&" : "") + "priority=urgent"} busy={incidents.busy} />
      <Metric label="Просроченные работы" value={summary.data?.overdue_works ?? "—"} note="По текущим срокам" href={"/operations" + officeParams} busy={summary.busy}
        tone={summary.data?.overdue_works ? "danger" : undefined} />
    </section>
    {summary.error && <LoadError text={"Не удалось загрузить обзор. " + summary.error} retry={summary.retry} />}
    <section className="card home-attention" aria-labelledby="home-attention-title">
      <div className="home-section-heading">
        <h2 id="home-attention-title">Требует внимания</h2>
        <a className="button button-subtle" href={incidentUrl}>Все инциденты</a>
      </div>
      {incidents.error ? <LoadError text={"Не удалось загрузить инциденты. " + incidents.error} retry={incidents.retry} />
        : incidents.busy ? <p role="status">Загружаем открытые инциденты…</p>
        : active?.length ? <ul className="home-attention-list">{active.slice(0, 5).map((incident) => {
          const point = attentionOffices.get(incident.office_id);
          const due = incident.due_at && Number.isFinite(Date.parse(incident.due_at))
            ? new Date(incident.due_at).toLocaleString("ru-RU", { timeZone: point?.timezone || "UTC", dateStyle: "short", timeStyle: "short" }) : "не указан";
          return <li className="home-signal" key={incident.id}>
            <div><strong>{incident.title}</strong><p>{point?.name ?? incident.office_id} · {incident.safety_priority ? "Аварийный приоритет · " : ""}{workStatuses[incident.work_status ?? ""] ?? "Выезд не создан"}</p>
              <p>Срок: {due} · Исполнитель: {incident.assignee || "не назначен"}</p></div>
            <a className="button button-subtle" href={"/incidents?" + new URLSearchParams({ id: incident.id, office_id: incident.office_id })}>Открыть инцидент</a>
          </li>;
        })}</ul> : <p>Открытых инцидентов в выбранной области нет.</p>}
      {(active?.length ?? 0) > 5 && <p className="home-source">Показано 5 из {active?.length} открытых инцидентов.</p>}
      {!incidents.error && !incidents.busy && <p className="home-source">Новые сигналы отдельно рассчитываются в разделе инцидентов; отсутствие открытых инцидентов не означает отсутствие сигналов.</p>}
    </section>
    <MonthlyTrend scope={summaryQuery.toString()} end={range.end} enabled={Boolean(officeQuery.data && role)} />
    {!aggregated && <section className="card home-chart-card" aria-labelledby="home-chart-title" aria-busy={report.busy || summary.busy || officeQuery.busy}>
      <div className="home-section-heading">
        <div>
          <h2 id="home-chart-title">{aggregated ? "Переменные начисления по периодам" : "Как изменилось потребление"}</h2>
          <p>{resourceTitle}{localizedUnit && " · " + localizedUnit} · {dateRange(range.start, range.end)}</p>
        </div>
        <a className="button button-subtle" href={resourceUrl}>Потребление и расходы</a>
      </div>
      {report.error ? <LoadError text={"Не удалось рассчитать потребление. " + report.error} retry={report.retry} />
        : report.busy || summary.busy || officeQuery.busy ? <div className="home-skeleton home-chart" role="status">Загружаем данные…</div>
        : first != null || second != null ? <ComparisonChart values={[first, second]}
          labels={[dateRange(range.start, range.end), dateRange(reference.start, reference.end)]} unit={localizedUnit} />
        : <div className="home-blank">
          <p>{aggregated ? "Полных модельных начислений за выбранные периоды нет." : unavailable}</p>
          {preset !== "archive" && report.data?.reason !== "resource_not_applicable" && <button type="button" className="button button-subtle" onClick={() => setPreset("archive")}>Открыть месяц из архива</button>}
        </div>}
      <p className="home-source">
        {officeQuery.data?.dataset_id ? "Демонстрационный архив " + officeQuery.data.dataset_id : "Аналитика по показаниям из демонстрационного архива"}
        {office ? " · " + office.name : ""}
        {estimate && " · Модельные месячные объёмы и начисления из архива"}
      </p>
    </section>}
    <section className="home-links" aria-label="Следующие действия">
      <a className="card home-link" href={scopeOffice ? "/registry?" + new URLSearchParams({ id: scopeOffice.id }) : "/registry"}>
        <strong>Карточка отделения</strong><span>Паспорт, приборы и связанные работы</span>
      </a>
      <a className="card home-link" href={portfolioUrl}>
        <strong>Портфель экономии</strong><span>Оценка мероприятий и распределение бюджета</span>
      </a>
    </section>
  </>;
}

const regionNames: Record<string, string> = {
  R01: "Московская область", R02: "Ленинградская область", R03: "Ярославская область",
  R04: "Архангельская область", R05: "Свердловская область", R06: "Новосибирская область",
  R07: "Ростовская область", R08: "Республика Татарстан", R09: "Удмуртская Республика",
  R10: "Краснодарский край",
};
function regionName(code: string) {
  return regionNames[code] ?? (/^[A-Z]{2}$/.test(code) ? regions.of(code) ?? code : code);
}

if (legacyResource) location.replace("/resources" + location.search + location.hash);
else createRoot(document.getElementById("root")!).render(<Home />);
