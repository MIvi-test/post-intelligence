import { useEffect, useRef, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { init, watchChartPalette } from "./charts";
import { SearchableSelect } from "./entity-search";
import { officeCalendarDate, periodDays, previousCalendarPeriod, previousYearPeriod, type CalendarPreset } from "./resource-periods";
import "./home.css";

type Office = { id: string; code?: string; name: string; address_label?: string; region_id: string; timezone: string; resources?: string[] };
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
type Incident = { id: string; title: string; office_id: string; work_status: string | null };
type Resource = keyof typeof resources;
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
const regions = new Intl.DisplayNames(["ru"], { type: "region" });
const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const money = new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", minimumFractionDigits: 0, maximumFractionDigits: 2,
});
const dates = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" });
const params = new URLSearchParams(location.search);
const legacyResource = params.has("office_id") || params.has("mode") || ["#import", "#reading-import", "#recommendations"].includes(location.hash);
const initialOffice = params.get("office") || "";
const initialRegions = [...new Set(params.getAll("region").filter(Boolean))];
const initialPreset = params.get("period") as Preset;
const initialResource = params.get("resource") as Resource;
const archiveRange = { start: "2026-08-01", end: "2026-09-01" };
const archivedOffice = "DEMO-OPS-0012";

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

async function fetchOfficeCount(path: string, options: RequestInit) {
  const url = new URL(path, location.origin);
  const regions = url.searchParams.getAll("region_id");
  if (regions.length <= 1) return fetchData<{ total: number }>(path, options);
  const counts = await Promise.all(regions.map((region_id) =>
    fetchData<{ total: number }>("/api/registry?" + new URLSearchParams({ region_id, limit: "1" }), options),
  ));
  return { total: counts.reduce((total, count) => total + count.total, 0) };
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

function Metric({ label, value, note, href, busy }: {
  label: string; value: ReactNode; note: string; href: string; busy?: boolean;
}) {
  return <a className="card metric home-metric" href={href} aria-busy={busy}>
    <span className="metric-label">{label}</span>
    <strong className={busy ? "home-skeleton home-skeleton-value" : undefined}>{busy ? "Загрузка" : value}</strong>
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

function Home() {
  const [role, setRole] = useState("");
  const [regionIds, setRegionIds] = useState(initialRegions);
  const [officeId, setOfficeId] = useState(initialOffice);
  const [resource, setResource] = useState<Resource>(Object.hasOwn(resources, initialResource) ? initialResource : "electricity");
  const [preset, setPreset] = useState<Preset>(Object.hasOwn(presets, initialPreset) ? initialPreset : "archive");
  const officeQuery = useData<{ offices: Office[]; dataset_id: string }>("/api/offices");
  const registryQuery = new URLSearchParams([["limit", "1"], ...regionIds.map((id) => ["region_id", id])]);
  const officeCount = useData("/api/registry?" + registryQuery, "", fetchOfficeCount);
  const incidents = useData<{ incidents: Incident[]; offices: Office[] }>("/api/incidents");
  const offices = officeQuery.data?.offices ?? [];
  const accessibleOffices = incidents.data?.offices ?? offices;
  const regionOptions = [...new Set([...accessibleOffices, ...offices].map((office) => office.region_id))]
    .sort((a, b) => regionName(a).localeCompare(regionName(b), "ru"));
  const inRegion = (item: Office) => !regionIds.length || regionIds.includes(item.region_id);
  const filtered = offices.filter(inRegion);
  const office = filtered.find((item) => item.id === officeId) ?? filtered.find((item) => item.id === archivedOffice) ?? filtered[0];
  const firstApplicableOffice = filtered.find((item) => item.resources?.includes(resource));
  const scopeOffice = office ?? accessibleOffices.find(inRegion);
  const range = preset === "archive" ? archiveRange : previousCalendarPeriod(officeCalendarDate(scopeOffice?.timezone), preset);
  const reference = previousYearPeriod(range);
  const resourceParams = new URLSearchParams({
    resource, start: range.start, end: range.end, reference_start: reference.start, reference_end: reference.end,
    ...(office ? { office_id: office.id } : {}),
  });
  const report = useData<Report>(office ? "/api/demo" : "", JSON.stringify({
    mode: "monthly", office_id: office?.id, resource, ...range,
    reference_start: reference.start, reference_end: reference.end,
    normalize_daily: periodDays(range.start, range.end) !== periodDays(reference.start, reference.end),
    include_archive_estimate: true,
  }));
  const regionOfficeIds = regionIds.length ? new Set(accessibleOffices.filter(inRegion).map((item) => item.id)) : null;
  const active = incidents.data?.incidents.filter((item) =>
    item.work_status !== "verified" && item.work_status !== "cancelled" &&
    (!regionOfficeIds || regionOfficeIds.has(item.office_id)));
  const selected = active?.[0];
  const issue = selected && incidents.data?.offices.find((item) => item.id === selected.office_id);
  const resourceUrl = "/resources?" + resourceParams;
  const officeParams = scopeOffice ? "?" + new URLSearchParams({ office_id: scopeOffice.id }) : "";
  const readingsUrl = office ? resourceUrl + "&view=import#reading-import" : scopeOffice ? "/office-energy" + officeParams : "";
  const estimate = report.data?.current?.quantity == null && report.data?.reference?.quantity == null
    ? report.data?.archive_estimate : undefined;
  const consumption = estimate ?? report.data;
  const chart = consumption?.comparison?.quantity;
  const first = chart?.current ?? null;
  const second = chart?.reference ?? null;
  const chartUnit = consumption?.comparison?.quantity_unit ?? report.data?.unit ?? "";
  const localizedUnit = chartUnit.split("/").map((part) => units[part] ?? (part === "day" ? "день" : part)).join("/");

  useEffect(() => {
    void window.peiSession.then((state) => setRole((state as { role?: string } | undefined)?.role ?? "guest"));
  }, []);
  useEffect(() => {
    const query = new URLSearchParams({ resource, period: preset });
    for (const id of regionIds) query.append("region", id);
    if (officeId) query.set("office", officeId);
    history.replaceState(history.state, "", "/?" + query);
  }, [regionIds, officeId, resource, preset]);

  const officeRole = role === "employee" || role === "office_manager";
  const resourceTitle = resources[resource];
  const unavailable = !office ? "Для доступных отделений нет данных в архиве потребления."
    : report.data?.reason === "resource_not_applicable" ? "Этот ресурс не учитывается для выбранного отделения."
    : report.data?.source && (range.start < report.data.source.archive_start || range.end > report.data.source.archive_end_exclusive)
      ? "Выбранный период выходит за пределы демонстрационного архива."
    : report.data?.reason === "no_primary_cumulative_meter" ? "Для выбранного ресурса нет основного прибора и полной месячной оценки в архиве."
    : "За эти даты нет достаточных показаний для сравнения.";
  const charge = consumption?.current?.variable_charge_rub;

  return <>
    <section className="page-header">
      <div>
        <h1>{officeRole ? "Моё отделение" : "Главная"}</h1>
        <p>{officeRole ? "Потребление, показания и открытые работы" : "Состояние отделений, потребление и задачи, требующие внимания"}</p>
      </div>
    </section>
    <section className="card home-filters" aria-label="Область обзора">
      {!officeRole && <SearchableSelect label="Регионы" multiple value={regionIds} onChange={(ids) => {
        setRegionIds(ids);
        if (ids.length && office && !ids.includes(office.region_id)) setOfficeId("");
      }}
        options={[{ value: "", label: "Все доступные регионы" }, ...regionOptions.map((id) => ({ value: id, label: regionName(id) }))]}
        disabled={!regionOptions.length} />}
      <SearchableSelect label="Отделение для расчёта" value={office?.id ?? ""} onChange={setOfficeId}
        options={filtered.map((item) => ({ value: item.id, label: item.resources && !item.resources.includes(resource)
          ? `${item.name} · ресурс не учитывается` : item.name,
          search: [item.code, item.address_label, item.region_id].filter(Boolean).join(" ") }))}
        disabled={officeQuery.busy || !filtered.length} />
      <label className="field">Ресурс
        <select value={resource} onChange={(event) => setResource(event.target.value as Resource)}>
          {Object.entries(resources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <label className="field">Период
        <select value={preset} onChange={(event) => setPreset(event.target.value as Preset)}>
          {Object.entries(presets).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      {role && readingsUrl && (window.peiCan("energy.import") || (!office && window.peiCan("energy.ledger.write"))) && <a className="button button-primary" href={readingsUrl}>Внести показания</a>}
      {office?.resources && !office.resources.includes(resource) && firstApplicableOffice && (
        <button type="button" className="button" onClick={() => setOfficeId(firstApplicableOffice.id)}>Выбрать ОПС с учётом ресурса</button>
      )}
    </section>
    {officeQuery.error && <LoadError text={"Не удалось загрузить отделения. " + officeQuery.error} retry={officeQuery.retry} />}
    <section className="home-metrics" aria-label="Показатели">
      <Metric label="Начисления по ОПС" value={charge == null ? "Нет расчёта" : money.format(Number(charge))}
        note={office ? (estimate ? "Модельное начисление · " : "Переменная часть · ") + office.name : "Выберите отделение"} href={resourceUrl} busy={officeQuery.busy || report.busy} />
      <Metric label="Изменение расхода" value={chart?.relative == null ? "Нет сравнения" : numbers.format(Number(chart.relative) * 100) + " %"}
        note={estimate ? "К прошлому году · модельные данные" : "К тому же периоду прошлого года"} href={resourceUrl} busy={officeQuery.busy || report.busy} />
      <Metric label={officeRole ? "Открытые инциденты" : "Доступные отделения"} value={officeRole ? active?.length ?? "—" : officeCount.data?.total ?? "—"}
        note={officeRole ? "Сигналы по вашему отделению" : "В выбранной области"} href={officeRole ? "/incidents" : regionIds.length === 1 ? "/registry?" + new URLSearchParams({ region_id: regionIds[0] }) : "/registry"}
        busy={officeRole ? incidents.busy : officeCount.busy} />
      <Metric label={officeRole ? "Мои работы" : "Открытые инциденты"} value={officeRole ? "Календарь" : active?.length ?? "—"}
        note={officeRole ? "Сроки и выполнение" : regionIds.length ? "В выбранных регионах" : "В доступных отделениях"}
        href={officeRole ? "/operations" + officeParams : "/incidents"} busy={!officeRole && incidents.busy} />
    </section>
    {!officeRole && officeCount.error && <LoadError text={"Не удалось загрузить число отделений. " + officeCount.error} retry={officeCount.retry} />}
    <section className="card home-attention" aria-labelledby="home-attention-title">
      <div className="home-section-heading">
        <h2 id="home-attention-title">Требует внимания</h2>
        <a className="button button-subtle" href="/incidents">Все инциденты</a>
      </div>
      {incidents.error ? <LoadError text={"Не удалось загрузить инциденты. " + incidents.error} retry={incidents.retry} />
        : incidents.busy ? <p role="status">Загружаем открытые инциденты…</p>
        : selected ? <div className="home-signal">
          <div><strong>{selected.title}</strong>{issue && <p>{issue.name}</p>}</div>
          <a className="button button-subtle" href={"/incidents?" + new URLSearchParams({ id: selected.id, office_id: selected.office_id })}>Открыть инцидент</a>
        </div> : <p>Открытых инцидентов в выбранной области нет.</p>}
    </section>
    <section className="card home-chart-card" aria-labelledby="home-chart-title" aria-busy={report.busy || officeQuery.busy}>
      <div className="home-section-heading">
        <div>
          <h2 id="home-chart-title">Как изменилось потребление</h2>
          <p>{resourceTitle}{localizedUnit && " · " + localizedUnit} · {dateRange(range.start, range.end)}</p>
        </div>
        <a className="button button-subtle" href={resourceUrl}>Потребление и расходы</a>
      </div>
      {report.error ? <LoadError text={"Не удалось рассчитать потребление. " + report.error} retry={report.retry} />
        : report.busy || officeQuery.busy ? <div className="home-skeleton home-chart" role="status">Загружаем потребление…</div>
        : first != null || second != null ? <ComparisonChart values={[first, second]}
          labels={[dateRange(range.start, range.end), dateRange(reference.start, reference.end)]} unit={localizedUnit} />
        : <div className="home-blank">
          <p>{unavailable}</p>
          {preset !== "archive" && report.data?.reason !== "resource_not_applicable" && <button type="button" className="button button-subtle" onClick={() => setPreset("archive")}>Открыть месяц из архива</button>}
        </div>}
      <p className="home-source">
        {officeQuery.data?.dataset_id ? "Демонстрационный архив " + officeQuery.data.dataset_id : "Аналитика по показаниям из демонстрационного архива"}
        {office ? " · " + office.name : ""}
        {estimate && " · Модельные месячные объёмы и начисления из архива"}
      </p>
    </section>
    <section className="home-links" aria-label="Следующие действия">
      <a className="card home-link" href={scopeOffice ? "/registry?" + new URLSearchParams({ id: scopeOffice.id }) : "/registry"}>
        <strong>Карточка отделения</strong><span>Паспорт, приборы и связанные работы</span>
      </a>
      <a className="card home-link" href="/savings-portfolio">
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
