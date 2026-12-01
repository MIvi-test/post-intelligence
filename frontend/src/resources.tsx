import { useRegistryLabels } from "./registry-labels";
import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { init, watchChartPalette } from "./charts";
import { SearchableSelect } from "./entity-search";
import {
  calendarMonthContaining,
  displayCalendarDate,
  isCalendarDate,
  officeCalendarDate,
  periodDays,
  previousCalendarPeriod,
  previousYearPeriod,
  type CalendarPreset,
} from "./resource-periods";
import "./resources.css";

declare global {
  interface Window {
    peiSession: Promise<unknown>;
    peiCan: (action: string) => boolean;
  }
}
type Selection = {
  mode: "monthly" | "hourly";
  office_id: string;
  start: string;
  end: string;
  resource: string;
  reference_start: string;
  reference_end: string;
  normalize_daily: boolean;
};
type Period = {
  start: string;
  end_exclusive: string;
  quantity: string | null;
  variable_charge_rub: string | null;
  unit: string;
  tariff_ids?: string[];
  issues?: unknown[];
  missing_exact_boundaries?: unknown[];
};
type Recommendation = {
  id: string;
  office_id: string;
  status: string;
  unit: string;
  period: Period;
  observation: {
    excess: string;
    quantity: string;
    baseline: string;
    residual_cost_rub: string | null;
    calculation: string;
  };
  action: { summary: string; checks: string[] };
  evidence?: { tariff_ids: string[] }[];
};
type ComparisonValues = {
  current: string | null;
  reference: string | null;
  absolute: string | null;
  relative: string | null;
};
type HourlyReading = { day: string; start: string; end: string; quantity: string };
type Report = {
  mode: "monthly" | "hourly";
  resource?: string;
  unit: string;
  current?: Period;
  reference?: Period;
  period?: Period & { timezone?: string };
  accounting?: Period;
  hourly_readings?: HourlyReading[];
  archive_estimate?: Pick<Report, "current" | "reference" | "comparison"> & { source: "synthetic_monthly_charges" };
  comparison?: {
    daily_normalized: boolean;
    quantity_unit: string;
    quantity: ComparisonValues;
    variable_charge_rub: ComparisonValues;
    cost_unit: "RUB" | "RUB/day";
    tax_basis_matches: boolean | null;
  };
  analytics?: {
    reason?: string | null;
    days: {
      day: string;
      quantity: string | null;
      expected_quantity: string | null;
      status: string;
    }[];
  };
  recommendations?: Recommendation[];
  source: { readings?: string; data_origin?: string; archive_start?: string; archive_end_exclusive?: string;
    schedule_revision?: number; schedule_timezone?: string };
  reason?: string;
};
type Office = { id: string; code?: string; name: string; address_label?: string; region_id: string; timezone: string };
type Meter = { id: string; unit: string; boundaries?: string[] };
type Preview = {
  token: string;
  source: string;
  candidates: number;
  issue_count: number;
  meters: string[];
  issues: { severity: string; line: number; message: string }[];
  rows: {
    meter_id: string;
    interval_start?: string;
    measured_at: string;
    value: string;
    unit: string;
  }[];
};
type ImportEntry = {
  token: string;
  mode: string;
  resource: string;
  saved_at: string;
  applied: number;
  source: string;
};
type ManualRow = { meter_id: string; measured_at: string; value: string };
const defaultNames: Record<string, string> = {
  electricity: "Электроэнергия",
  heat: "Тепло",
  water: "Вода",
  gas: "Газ",
};
const resourceUnits: Record<string, string> = {
  electricity: "kWh",
  heat: "Gcal",
  water: "m3",
  gas: "m3",
};
const unit = (v: string | undefined) => {
  const [u, p] = (v || "kWh").split("/");
  return `${({ kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" } as Record<string, string>)[u] || u}${p ? `/${p === "day" ? "день" : p}` : ""}`;
};
const fmt = (v: string | number | null | undefined, digits = 2) =>
  v == null || v === "" || !Number.isFinite(Number(v))
    ? "—"
    : Number(v).toLocaleString("ru-RU", { maximumFractionDigits: digits });
const signedMoney = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2, signDisplay: "exceptZero" });
const displayPeriod = (start: string, end: string) =>
  `${displayCalendarDate(start)} — ${displayCalendarDate(end)}`;
const presets: { value: CalendarPreset; label: string }[] = [
  { value: "month", label: "Прошлый месяц" },
  { value: "quarter", label: "Прошлый квартал" },
  { value: "year", label: "Прошлый год" },
];

function archiveSelection(mode: Selection["mode"]): Selection {
  return {
    mode,
    office_id: "",
    start: mode === "hourly" ? "2026-07-06" : "2026-08-01",
    end: mode === "hourly" ? "2026-07-23" : "2026-09-01",
    resource: "electricity",
    reference_start: "2025-08-01",
    reference_end: "2025-09-01",
    normalize_daily: false,
  };
}

function initialSelection(): Selection {
  const filters = new URLSearchParams(location.search);
  const defaults = archiveSelection(filters.get("mode") === "hourly" ? "hourly" : "monthly");
  const resource = filters.get("resource") ?? "";
  const date = (key: string, fallback: string) => {
    const value = filters.get(key) ?? "";
    return isCalendarDate(value) ? value : fallback;
  };
  const range = { start: date("start", defaults.start), end: date("end", defaults.end) };
  const reference = previousYearPeriod(range);
  return {
    ...defaults,
    ...range,
    office_id: filters.get("office_id") ?? "",
    resource: defaults.mode === "monthly" && Object.hasOwn(defaultNames, resource) ? resource : defaults.resource,
    reference_start: date("reference_start", isCalendarDate(reference.start) ? reference.start : defaults.reference_start),
    reference_end: date("reference_end", isCalendarDate(reference.end) ? reference.end : defaults.reference_end),
    normalize_daily: filters.get("normalize_daily") === "true",
  };
}

function periodError(start: string, end: string, mode: Selection["mode"]) {
  if (!isCalendarDate(start) || !isCalendarDate(end)) return "Укажите обе даты.";
  const days = periodDays(start, end);
  if (days <= 0) return "Конец периода должен быть позже начала.";
  if (days > 366) return "Период должен быть не длиннее 366 дней.";
  if (mode === "monthly" && (!start.endsWith("-01") || !end.endsWith("-01")))
    return "Укажите первое число для начала и конца месячного периода.";
  if (mode === "monthly" && calendarMonths(start, end) > 12)
    return "Выберите не более двенадцати полных месяцев.";
  return "";
}

function calendarMonths(start: string, end: string) {
  const [startYear, startMonth] = start.split("-").map(Number);
  const [endYear, endMonth] = end.split("-").map(Number);
  return (endYear - startYear) * 12 + endMonth - startMonth;
}

function comparisonRequiresNormalization(selection: Selection) {
  const days = periodDays(selection.start, selection.end);
  const referenceDays = periodDays(selection.reference_start, selection.reference_end);
  return selection.mode === "monthly" &&
    days > 0 && referenceDays > 0 && days !== referenceDays;
}

function hasHourlyReadings(report: Report) {
  return Boolean(report.hourly_readings?.length || report.analytics?.days.some((day) => day.quantity != null));
}

function archiveNotice(report: Report, selection: Selection) {
  if (report.archive_estimate && report.current?.quantity == null && report.reference?.quantity == null)
    return "Для выбранных дат показаны модельные объёмы и начисления из архива. Показания счётчиков за эти периоды недоступны.";
  const { archive_start, archive_end_exclusive } = report.source;
  const outsideArchive = (start: string, end: string) =>
    Boolean(archive_start && archive_end_exclusive &&
      (start < archive_start || end > archive_end_exclusive));
  if (report.source.data_origin === "synthetic" && outsideArchive(selection.start, selection.end))
    return "Выбранный период выходит за пределы демоархива. Выберите даты в пределах архива.";
  if (report.source.data_origin === "synthetic" && report.mode === "monthly" &&
      outsideArchive(selection.reference_start, selection.reference_end))
    return "Период сравнения выходит за пределы демоархива.";
  if (report.reason === "resource_not_applicable")
    return "Этот ресурс не учитывается для выбранного отделения.";
  if (report.reason === "no_primary_cumulative_meter")
    return "Для этого периода нет основного прибора.";
  if (report.mode === "hourly" && !hasHourlyReadings(report))
    return "За этот период нет интервальных показаний. Можно проверить месячные данные.";
  const account = report.mode === "monthly" ? report.current : report.accounting;
  if (account?.quantity == null) return "В показаниях есть пропуски. Итог за весь период неизвестен.";
  if (report.mode === "monthly" && report.reference?.quantity == null)
    return "За период сравнения недостаточно показаний.";
  return "";
}

const origin = (source: string) =>
  (
    ({ manual: "Ручной ввод", file: "Показания из файла" }) as Record<
      string,
      string
    >
  )[source] || "Синтетические данные";
async function request<T>(path: string, payload?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(
    path,
    payload === undefined
      ? { signal }
      : {
          signal,
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
  );
  const data = await response.json().catch(() => null);
  if (!response.ok || data == null)
    throw new Error(data?.error || "Сервис не вернул данные. Попробуйте ещё раз.");
  return data as T;
}
function encodeFile(
  file: File,
): Promise<{ name: string; content_base64: string }> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () =>
      resolve({
        name: file.name,
        content_base64: String(reader.result).split(",", 2)[1],
      });
    reader.onerror = () => reject(new Error("Файл не удалось прочитать."));
    reader.readAsDataURL(file);
  });
}
function ReportTable({ report, selection }: { report: Report; selection: Selection }) {
  const monthly = report.mode === "monthly";
  const normalized = monthly && report.comparison?.daily_normalized;
  const quantityUnit = unit(report.comparison?.quantity_unit || report.unit || "kWh");
  const cost = report.comparison?.variable_charge_rub;
  const rows = [
    { label: "Выбранный период", row: report.current, compared: report.comparison?.quantity.current, dailyCost: cost?.current },
    { label: "Период сравнения", row: report.reference, compared: report.comparison?.quantity.reference, dailyCost: cost?.reference },
  ];
  return (
    <details className="resources-chart-data">
      <summary>{monthly ? "Показания и переменные начисления по периодам" : "Суточные значения в таблице"}</summary>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">{monthly ? "Период (конец не включён)" : "Дата"}</th>
              <th scope="col" className="numeric">Расход, {quantityUnit}</th>
              <th scope="col" className="numeric">{monthly ? "Переменная часть, ₽" : `База, ${quantityUnit}`}</th>
              {normalized && <th scope="col" className="numeric">Переменная часть, ₽/день</th>}
              {monthly && <th scope="col">Тарифы</th>}
            </tr>
          </thead>
          <tbody>
            {monthly ? rows.map(({ label, row, compared, dailyCost }, index) => {
              const fallbackStart = index === 0 ? selection.start : selection.reference_start;
              const fallbackEnd = index === 0 ? selection.end : selection.reference_end;
              return (
                <tr key={label}>
                  <th scope="row">{label}<br />{displayPeriod(row?.start ?? fallbackStart, row?.end_exclusive ?? fallbackEnd)}</th>
                  <td className="numeric">{fmt(report.comparison?.daily_normalized ? compared : row?.quantity)}</td>
                  <td className="numeric">{fmt(row?.variable_charge_rub)}</td>
                  {normalized && <td className="numeric">{fmt(dailyCost)}</td>}
                  <td>{row?.tariff_ids?.join(", ") || "—"}</td>
                </tr>
              );
            }) : report.analytics?.days.map((day) => (
              <tr key={day.day}>
                <th scope="row">{displayCalendarDate(day.day)}</th>
                <td className="numeric">{fmt(day.quantity)}</td>
                <td className="numeric">{fmt(day.expected_quantity)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function Chart({ report, hourlyPoints }: {
  report: Report;
  hourlyPoints?: { label: string; quantity: string }[];
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = init(ref.current);
    const quantityUnit = unit(report.comparison?.quantity_unit || report.unit);
    const unwatchTheme = watchChartPalette((theme) => {
      const tooltip = {
        backgroundColor: theme.surface,
        borderColor: theme.line,
        textStyle: { color: theme.ink },
        trigger: "axis" as const,
        renderMode: "richText" as const,
        valueFormatter: (value: unknown) => typeof value === "number" ? `${fmt(value)} ${quantityUnit}` : "Нет показаний",
      };
      if (hourlyPoints) {
        chart.setOption({
          tooltip,
          grid: { left: 60, right: 20, top: 20, bottom: 70 },
          xAxis: {
            type: "category",
            data: hourlyPoints.map(({ label }) => label),
            axisLabel: { color: theme.muted, rotate: 45 },
          },
          yAxis: {
            type: "value",
            axisLabel: { color: theme.muted, formatter: (value: number) => fmt(value) },
            splitLine: { lineStyle: { color: theme.line } },
          },
          series: [{
            name: "Потребление",
            type: "bar",
            data: hourlyPoints.map(({ quantity }) => Number(quantity)),
            itemStyle: { color: theme.primary },
          }],
        });
      } else if (report.mode === "monthly") {
        const points = [report.reference, report.current];
        const values = points.map((p, i) => {
          const value = report.comparison?.daily_normalized
            ? i
              ? report.comparison.quantity.current
              : report.comparison.quantity.reference
            : p?.quantity;
          return value == null ? null : Number(value);
        });
        chart.setOption({
          tooltip,
          grid: { left: 130, right: 25, top: 20, bottom: 35 },
          xAxis: {
            type: "value",
            axisLabel: { color: theme.muted, formatter: (value: number) => fmt(value) },
            splitLine: { lineStyle: { color: theme.line } },
          },
          yAxis: {
            type: "category",
            data: ["Период сравнения", "Выбранный период"],
            axisLabel: { color: theme.ink },
          },
          series: [
            {
              name: "Расход",
              type: "bar",
              data: values.map((value, index) => ({
                value, itemStyle: { color: index ? theme.primary : theme.secondary },
              })),
              barMaxWidth: 35,
            },
          ],
        });
      } else {
        const days = report.analytics?.days || [];
        chart.setOption({
          tooltip,
          grid: { left: 60, right: 20, top: 20, bottom: 70 },
          xAxis: {
            type: "category",
            data: days.map((d) => displayCalendarDate(d.day)),
            axisLabel: { color: theme.muted, rotate: 45 },
          },
          yAxis: {
            type: "value",
            axisLabel: { color: theme.muted, formatter: (value: number) => fmt(value) },
            splitLine: { lineStyle: { color: theme.line } },
          },
          series: [
            {
              name: "Ожидаемый расход",
              type: "bar",
              data: days.map((d) =>
                d.expected_quantity == null ? null : Number(d.expected_quantity),
              ),
              itemStyle: { color: theme.secondary },
            },
            {
              name: "Фактический расход",
              type: "bar",
              itemStyle: { color: theme.primary },
              data: days.map((d) => ({
                value: d.quantity == null ? null : Number(d.quantity),
                itemStyle: {
                  color: d.status === "elevated" ? theme.warning : theme.primary,
                },
              })),
            },
          ],
        });
      }
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      unwatchTheme();
      chart.dispose();
    };
  }, [report, hourlyPoints]);
  return <>
    {report.mode === "hourly" && !hourlyPoints && <ul className="resources-chart-legend">
      <li><span className="resources-chart-key expected" aria-hidden="true" />Ожидаемый расход</li>
      <li><span className="resources-chart-key" aria-hidden="true" />Фактический расход</li>
      <li><span className="resources-chart-key elevated" aria-hidden="true" />Повышенный расход</li>
    </ul>}
    <div
      ref={ref}
      role="img"
      aria-label={hourlyPoints ? "Потребление по часовым интервалам" : report.mode === "monthly"
        ? "Сравнение потребления по периодам"
        : "Суточное потребление и ожидаемый расход в закрытые часы"}
      className="resources-chart"
    />
  </>;
}

function HourlyProfile({ report, timeZone }: { report: Report; timeZone: string }) {
  const [selectedDay, setSelectedDay] = useState("");
  const readings = report.hourly_readings ?? [];
  const days = [...new Set(readings.map(({ day }) => day))].sort();
  const day = days.includes(selectedDay) ? selectedDay : days[0];
  if (!day) return null;
  const clock = new Intl.DateTimeFormat("ru-RU", { timeZone, hour: "2-digit", minute: "2-digit" });
  const rows = readings.filter((reading) => reading.day === day).map((reading) => ({
    ...reading,
    label: `${clock.format(new Date(reading.start))}–${clock.format(new Date(reading.end))}`,
  }));
  const quantityUnit = unit(report.accounting?.unit);
  return <section className="card chart-card" aria-labelledby="hourly-profile-heading">
    <div className="section-heading">
      <div>
        <h2 id="hourly-profile-heading">Потребление по часам</h2>
        <p>{quantityUnit} · {timeZone}</p>
      </div>
      <label className="field">
        День
        <select value={day} onChange={(event) => setSelectedDay(event.target.value)}>
          {days.map((value) => <option value={value} key={value}>{displayCalendarDate(value)}</option>)}
        </select>
      </label>
    </div>
    <Chart report={report} hourlyPoints={rows} />
    <details className="resources-chart-data">
      <summary>Почасовые значения в таблице</summary>
      <div className="table-wrap">
        <table>
          <thead><tr><th scope="col">Время</th><th scope="col" className="numeric">Расход, {quantityUnit}</th></tr></thead>
          <tbody>{rows.map((row) => <tr key={row.start}>
            <th scope="row">{row.label}</th><td className="numeric">{fmt(row.quantity)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details>
  </section>;
}

function App() {
  const names = useRegistryLabels("resource_names", defaultNames);
  const [selection, setSelection] = useState(initialSelection);
  const [catalogRetry, retryCatalog] = useState(0);
  const [reportRetry, retryReport] = useState(0);
  const [catalogError, setCatalogError] = useState("");
  const [reportError, setReportError] = useState("");
  const [linkNotice, setLinkNotice] = useState("");
  const savedSelection = useRef<Selection | null>(null);
  const requestController = useRef<AbortController | null>(null);
  const currentError = periodError(selection.start, selection.end, selection.mode);
  const referenceError = selection.mode === "monthly"
    ? periodError(selection.reference_start, selection.reference_end, selection.mode)
    : "";
  const valid = Boolean(selection.office_id && !currentError && !referenceError);
  const requiresNormalization = comparisonRequiresNormalization(selection);
  const multiMonthImport = selection.mode === "monthly" &&
    (calendarMonths(selection.start, selection.end) > 1 ||
      calendarMonths(selection.reference_start, selection.reference_end) > 1);
  const [offices, setOffices] = useState<Office[]>([]),
    [dataset, setDataset] = useState(""),
    [ready, setReady] = useState(false),
    [report, setReport] = useState<Report | null>(null),
    [reportSource, setReportSource] = useState<Record<string, unknown>>({}),
    [notice, setNotice] = useState(""),
    [busy, setBusy] = useState(false),
    [preview, setPreview] = useState<Preview | null>(null),
    [importStatus, setImportStatus] = useState(""),
    [importBusy, setImportBusy] = useState(false),
    [partial, setPartial] = useState(false),
    [meters, setMeters] = useState<Meter[]>([]),
    [manual, setManual] = useState<ManualRow[]>([]),
    [history, setHistory] = useState<ImportEntry[]>([]),
    [historyStatus, setHistoryStatus] = useState(""),
    [permissions, setPermissions] = useState({
      import: false,
      approve: false,
      operations: false,
    });
  const importAvailable = permissions.import && ready && valid && !multiMonthImport;
  const filterForm = useRef<HTMLFormElement>(null);
  const reportVersion = useRef(0),
    savedVersion = useRef(0),
    importVersion = useRef(0),
    historyVersion = useRef(0),
    selectionRef = useRef(selection);
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        await window.peiSession;
        if (!active) return;
        setPermissions({
          import: window.peiCan("energy.import"),
          approve: window.peiCan("energy.approve"),
          operations: window.peiCan("operations.create"),
        });
        const c = await request<{ offices: Office[]; dataset_id: string }>(
          "/api/offices",
        );
        if (!active) return;
        setOffices(c.offices);
        setDataset(c.dataset_id);
        const office =
          c.offices.find((o) => o.id === selectionRef.current.office_id) ||
          c.offices.find((o) => o.id === "DEMO-OPS-0012") ||
          c.offices[0];
        if (selectionRef.current.office_id && selectionRef.current.office_id !== office?.id)
          setLinkNotice("Отделение из ссылки недоступно. Проверьте выбранное отделение.");
        if (office) {
          const next = { ...selectionRef.current, office_id: office.id };
          selectionRef.current = next;
          setSelection(next);
          setBusy(!periodError(next.start, next.end, next.mode) &&
            (next.mode === "hourly" || !periodError(next.reference_start, next.reference_end, next.mode)));
          void loadHistory(office.id);
        }
        if (!office) setSelection({ ...selectionRef.current, office_id: "" });
        setReady(true);
      } catch (e) {
        if (active) setCatalogError((e as Error).message);
      }
    })();
    return () => {
      active = false;
    };
  }, [catalogRetry]);

  useEffect(() => {
    if (!ready) return;
    const importView = new URLSearchParams(location.search).get("view") === "import";
    const id = location.hash === "#import" || (!location.hash && importView)
      ? "reading-import"
      : location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView();
  }, [ready]);

  useEffect(() => {
    if (!ready || !valid) return;
    const url = new URL(location.href);
    const filters = {
      ...selection,
      resource: selection.mode === "hourly" ? "electricity" : selection.resource,
    };
    Object.entries(filters).forEach(([key, value]) => url.searchParams.set(key, String(value)));
    window.history.replaceState(window.history.state, "", url);
    if (savedSelection.current === selection) return;
    const version = reportVersion.current;
    const timer = window.setTimeout(() => {
      if (version === reportVersion.current) void calculate(selection);
    }, 300);
    return () => {
      window.clearTimeout(timer);
      requestController.current?.abort();
    };
  }, [ready, valid, selection, reportRetry]);

  function update(next: Selection) {
    reportVersion.current++;
    requestController.current?.abort();
    importVersion.current++;
    setBusy(Boolean(next.office_id && !periodError(next.start, next.end, next.mode) &&
      (next.mode === "hourly" || !periodError(next.reference_start, next.reference_end, next.mode))));
    setReportError("");
    setLinkNotice("");
    setImportBusy(false);
    selectionRef.current = next;
    setSelection(next);
    setPreview(null);
    setManual([]);
    setPartial(false);
    setImportStatus("");
    setReport(null);
    setNotice("");
    if (next.office_id !== selection.office_id)
      void loadHistory(next.office_id);
  }
  function changeMode(mode: Selection["mode"]) {
    if (selection.mode === mode) return;
    if (mode === "hourly") {
      update({ ...selection, mode });
      return;
    }
    let { start, end, reference_start, reference_end } = selection;
    const invalidCurrent = periodError(start, end, mode);
    if (invalidCurrent) {
      const defaults = archiveSelection(mode);
      const month = isCalendarDate(start) ? calendarMonthContaining(start) : defaults;
      ({ start, end } = periodError(month.start, month.end, mode) ? defaults : month);
    }
    if (invalidCurrent || periodError(reference_start, reference_end, mode)) {
      const previous = previousYearPeriod({ start, end });
      if (periodError(previous.start, previous.end, mode)) {
        ({ reference_start, reference_end } = archiveSelection(mode));
      } else {
        reference_start = previous.start;
        reference_end = previous.end;
      }
    }
    update({ ...selection, mode, start, end, reference_start, reference_end });
  }

  function usePreset(preset: CalendarPreset) {
    const range = previousCalendarPeriod(officeCalendarDate(office?.timezone), preset);
    const reference = previousYearPeriod(range);
    update({
      ...selection,
      ...range,
      reference_start: reference.start,
      reference_end: reference.end,
    });
  }

  async function calculate(source: Selection) {
    const stamp = ++reportVersion.current;
    const controller = new AbortController();
    requestController.current = controller;
    setBusy(true);
    setNotice("");
    setReportError("");
    setReport(null);
    const payload = {
      ...source,
      normalize_daily: source.normalize_daily || comparisonRequiresNormalization(source),
      resource: source.mode === "monthly" ? source.resource : "electricity",
      include_archive_estimate: source.mode === "monthly",
    };
    try {
      const result = await request<Report>("/api/demo", payload, controller.signal);
      if (stamp === reportVersion.current) {
        const estimate = result.archive_estimate;
        const useEstimate = estimate && result.current?.quantity == null && result.reference?.quantity == null;
        setReport(useEstimate ? { ...result, current: estimate.current, reference: estimate.reference,
          comparison: estimate.comparison } : { ...result, archive_estimate: undefined });
        setReportSource(payload);
        setNotice(archiveNotice(result, source));
      }
    } catch (e) {
      if (stamp === reportVersion.current && !controller.signal.aborted)
        setReportError(e instanceof TypeError ? "Нет связи с сервером. Проверьте подключение и повторите запрос." : (e as Error).message);
    } finally {
      if (stamp === reportVersion.current && !controller.signal.aborted) setBusy(false);
    }
  }

  async function loadHistory(office: string) {
    const stamp = ++historyVersion.current;
    setHistory([]);
    setHistoryStatus("Загружаем журнал…");
    try {
      const d = await request<{ imports: ImportEntry[] }>(
        `/api/imports?${new URLSearchParams({ office_id: office })}`,
      );
      if (stamp === historyVersion.current) {
        setHistory(d.imports);
        setHistoryStatus(
          d.imports.length ? "" : "Подтверждённых партий пока нет.",
        );
      }
    } catch (e) {
      if (stamp === historyVersion.current)
        setHistoryStatus((e as Error).message);
    }
  }
  async function previewImport(file?: File, readings?: unknown[]) {
    if (!importAvailable || !filterForm.current?.reportValidity()) return;
    const stamp = ++importVersion.current;
    setPreview(null);
    setPartial(false);
    if (file && (!file.size || file.size > 6 * 1024 * 1024)) {
      setImportStatus("Выберите непустой файл размером до 6 МБ.");
      return;
    }
    setImportBusy(true);
    setImportStatus("Проверяем строки…");
    try {
      const payload: Record<string, unknown> = {
        ...selection,
        normalize_daily: selection.normalize_daily || requiresNormalization,
        resource:
          selection.mode === "monthly" ? selection.resource : "electricity",
      };
      if (file) payload.file = await encodeFile(file);
      if (readings) payload.readings = readings;
      const result = await request<Preview>("/api/preview", payload);
      if (stamp !== importVersion.current) return;
      setPreview(result);
      if (readings && !result.issues.some((i) => i.severity === "error"))
        setManual([]);
      setImportStatus(
        !result.candidates
          ? "Строк для подтверждения нет."
          : permissions.approve
            ? "Проверьте строки перед подтверждением."
            : "Подтверждение доступно руководителю отделения.",
      );
    } catch (e) {
      if (stamp === importVersion.current)
        setImportStatus((e as Error).message);
    } finally {
      if (stamp === importVersion.current) setImportBusy(false);
    }
  }
  async function openManual() {
    if (manual.length) {
      setManual([]);
      return;
    }
    if (!importAvailable || !filterForm.current?.reportValidity()) return;
    const stamp = ++importVersion.current;
    setPreview(null);
    setImportBusy(true);
    setImportStatus("Загружаем приборы…");
    try {
      const params = new URLSearchParams(
        Object.entries({ ...selection, normalize_daily: selection.normalize_daily || requiresNormalization })
          .map(([k, v]) => [k, String(v)]),
      );
      const d = await request<{ meters: Meter[] }>(
        `/api/reading-options?${params}`,
      );
      if (stamp !== importVersion.current) return;
      setMeters(d.meters);
      if (!d.meters.length) {
        setImportStatus(
          "Для выбранного ресурса и периода нет накопительных приборов.",
        );
        return;
      }
      const rows = d.meters.flatMap((meter) => (meter.boundaries ?? []).map((measured_at) => ({
        meter_id: meter.id, measured_at, value: "",
      })));
      setManual(rows.length ? rows.slice(0, 48) : [{
        meter_id: d.meters.length === 1 ? d.meters[0].id : "",
        measured_at: `${selection.start}T00:00`,
        value: "",
      }]);
      setImportStatus("");
    } catch (e) {
      if (stamp === importVersion.current)
        setImportStatus((e as Error).message);
    } finally {
      if (stamp === importVersion.current) setImportBusy(false);
    }
  }
  async function confirm() {
    if (!preview) return;
    const stamp = importVersion.current;
    setImportBusy(true);
    setImportStatus("Подтверждаем импорт…");
    try {
      const result = await request<{
        report?: Report;
        receipt: { applied: number };
      }>("/api/confirm", { token: preview.token, partial });
      if (stamp !== importVersion.current) return;
      if (result.report) {
        savedVersion.current++;
        reportVersion.current++;
        requestController.current?.abort();
        setBusy(false);
        setReportError("");
        setNotice(archiveNotice(result.report, selection));
        setReport(result.report);
        setReportSource({ import_token: preview.token });
        setManual([]);
        setImportStatus(
          `Импорт подтверждён. Сохранено строк: ${result.receipt.applied}.`,
        );
        void loadHistory(selection.office_id);
      } else
        setImportStatus(
          "Импорт не подтверждён. Проверьте ошибки или выберите частичную загрузку.",
        );
    } catch (e) {
      if (stamp === importVersion.current)
        setImportStatus((e as Error).message);
    } finally {
      if (stamp === importVersion.current) setImportBusy(false);
    }
  }
  async function openSaved(token: string) {
    const requestedSelection = selectionRef.current;
    const stamp = ++savedVersion.current;
    try {
      const result = await request<{ office_id: string; report: Report }>(
        `/api/imports/${encodeURIComponent(token)}`,
      );
      if (stamp !== savedVersion.current || selectionRef.current !== requestedSelection ||
          result.office_id !== requestedSelection.office_id) return;
      const r = result.report,
        p = r.mode === "monthly" ? r.current : r.period;
      const next: Selection = {
        ...selectionRef.current,
        mode: r.mode,
        resource: r.resource || "electricity",
        start: p?.start || selection.start,
        end: p?.end_exclusive || selection.end,
        reference_start: r.reference?.start || "2025-08-01",
        reference_end: r.reference?.end_exclusive || "2025-09-01",
        normalize_daily: r.comparison?.daily_normalized === true,
      };
      savedSelection.current = next;
      update(next);
      setBusy(false);
      setReport(r);
      setReportSource({ import_token: token });
      setNotice("Открыт сохранённый расчёт из журнала импорта.");
      document.getElementById("overview")?.scrollIntoView();
    } catch (e) {
      if (stamp === savedVersion.current && selectionRef.current === requestedSelection)
        setNotice((e as Error).message);
    }
  }
  const account =
      report?.mode === "monthly" ? report.current : report?.accounting,
    resource = selection.mode === "hourly" ? "electricity" : selection.resource,
    comparisonUnavailable = report?.mode === "monthly" && report.reference?.quantity == null,
    status = catalogError || reportError ||
      (!ready ? "Загружаем отделения…" : !offices.length ? "Нет доступных отделений."
        : !valid ? "Проверьте даты для расчёта."
        : busy ? "Обновляем отчёт…"
        : notice),
    signal = report?.recommendations?.find((c) => c.status === "potential"),
    errors = preview?.issues.some((i) => i.severity === "error"),
    office = offices.find((o) => o.id === selection.office_id);
  const costDelta = report?.comparison?.variable_charge_rub?.absolute;
  const costUnit = report?.comparison?.cost_unit === "RUB/day" ? "₽/день" : "₽";
  return (
    <>
      <section className="page-header" id="overview">
        <div>
          <h1>Потребление и расходы</h1>
          <p>Расход, начисления и отклонения по отделению связи.</p>
        </div>
        <div className="mode-switch" role="group" aria-label="Детализация">
          <button
            type="button"
            aria-pressed={selection.mode === "monthly"}
            onClick={() => changeMode("monthly")}
          >
            По месяцам
          </button>
          <button
            type="button"
            aria-pressed={selection.mode === "hourly"}
            onClick={() => changeMode("hourly")}
          >
            По часам
          </button>
        </div>
      </section>
      <form
        className="card filter-card resources-filter"
        ref={filterForm}
        onSubmit={(e) => e.preventDefault()}
      >
        <div className="filter-grid">
          <SearchableSelect
            id="resources-office"
            label="Отделение"
            value={selection.office_id}
            disabled={!ready || !offices.length}
            placeholder="Поиск по коду или адресу"
            onChange={(office_id) => update({ ...selection, office_id })}
            options={offices.map((office) => ({
              value: office.id,
              label: [office.code, office.name, office.address_label].filter(Boolean).join(" · "),
              search: office.region_id,
            }))}
          />
          {selection.mode === "monthly" && (
            <label className="field resource-field">
              Ресурс
              <select
                value={selection.resource}
                onChange={(e) =>
                  update({ ...selection, resource: e.target.value })
                }
              >
                {Object.entries(names).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          )}
          <fieldset className="date-group">
            <legend>Выбранный период</legend>
            <div className="date-pair date-field">
              <input
                aria-label="Начало периода"
                aria-invalid={Boolean(currentError)}
                aria-describedby={currentError ? "current-period-error" : undefined}
                type="date"
                required
                value={selection.start}
                onChange={(e) =>
                  update({ ...selection, start: e.target.value })
                }
              />
              <span>—</span>
              <input
                aria-label="Конец периода"
                aria-invalid={Boolean(currentError)}
                aria-describedby={currentError ? "current-period-error" : undefined}
                type="date"
                required
                value={selection.end}
                onChange={(e) => update({ ...selection, end: e.target.value })}
              />
            </div>
            {currentError && <p className="empty-message" id="current-period-error">{currentError}</p>}
          </fieldset>
          {selection.mode === "monthly" && (
            <fieldset className="date-group">
              <legend>Период сравнения</legend>
              <div className="date-pair date-field">
                <input
                  aria-label="Начало периода сравнения"
                  aria-invalid={Boolean(referenceError)}
                  aria-describedby={referenceError ? "reference-period-error" : undefined}
                  type="date"
                  required
                  value={selection.reference_start}
                  onChange={(e) =>
                    update({ ...selection, reference_start: e.target.value })
                  }
                />
                <span>—</span>
                <input
                  aria-label="Конец периода сравнения"
                  aria-invalid={Boolean(referenceError)}
                  aria-describedby={referenceError ? "reference-period-error" : undefined}
                  type="date"
                  required
                  value={selection.reference_end}
                  onChange={(e) =>
                    update({ ...selection, reference_end: e.target.value })
                  }
                />
              </div>
              {referenceError && <p className="empty-message" id="reference-period-error">{referenceError}</p>}
            </fieldset>
          )}
        </div>
        <div className="resources-presets" role="group" aria-label="Быстрый выбор периода">
          {presets.map((preset) => {
            const range = previousCalendarPeriod(officeCalendarDate(office?.timezone), preset.value);
            return (
              <button
                key={preset.value}
                type="button"
                className="button button-subtle"
                aria-pressed={range.start === selection.start && range.end === selection.end}
                onClick={() => usePreset(preset.value)}
              >
                {preset.label}
              </button>
            );
          })}
          <button
            type="button"
            className="button button-subtle"
            onClick={() => update({ ...archiveSelection(selection.mode), office_id: selection.office_id })}
          >
            Сбросить фильтры
          </button>
        </div>
        <div className="filter-meta">
          {office && <span>Местное время ОПС · {office.timezone}</span>}
          <span>Конечная дата не включается</span>
          <span>
            {report?.source.archive_start && report.source.archive_end_exclusive
              ? `Демоархив · ${displayPeriod(report.source.archive_start, report.source.archive_end_exclusive)}`
              : "Демоархив покрывает ограниченный диапазон дат"}
          </span>
          <span>
            {dataset}
            {report &&
              ` · ${origin(report.source.readings === "manual_cumulative_registers" ? "manual" : report.source.data_origin === "uploaded_unverified" ? "file" : "archive")}`}
          </span>
        </div>
        {selection.mode === "monthly" && (
          <details className="resources-filter-options">
            <summary>Параметры сравнения</summary>
            <label className="check-label">
              <input
                type="checkbox"
                checked={selection.normalize_daily || requiresNormalization}
                disabled={requiresNormalization}
                onChange={(e) => update({ ...selection, normalize_daily: e.target.checked })}
              />
              Сравнивать среднее за день
            </label>
            {requiresNormalization && <p className="empty-message">Для периодов разной длины сравниваются средние расход и переменное начисление за день.</p>}
          </details>
        )}
      </form>
      {linkNotice && <p className="notice" role="status">{linkNotice}</p>}
      {status && (
        <div className="notice resources-report-status" data-tone={catalogError || reportError ? "error" : undefined}>
          <span role="status">{status}</span>
          {(catalogError || reportError) && (
            <button type="button" className="button button-subtle" onClick={() => {
              if (catalogError) {
                setCatalogError("");
                retryCatalog((attempt) => attempt + 1);
              } else {
                setReportError("");
                setBusy(true);
                retryReport((attempt) => attempt + 1);
              }
            }}>
              Повторить
            </button>
          )}
          {report?.mode === "hourly" && !hasHourlyReadings(report) && (
            <button type="button" className="button button-subtle" onClick={() => changeMode("monthly")}>
              Проверить месячные данные
            </button>
          )}
        </div>
      )}
      <section className="metrics resources-metrics" aria-label="Показатели">
        <article className="card metric">
          <div className="metric-label">Потребление</div>
          <div className="metric-number">
            <strong>{fmt(account?.quantity)}</strong>
            <span>
              {unit(report?.unit || resourceUnits[resource])}
            </span>
          </div>
          <p className="metric-caption">
            {account?.quantity == null
              ? "Расход за весь период неизвестен"
              : "Расход за выбранный период"}
          </p>
        </article>
        <article className="card metric">
          <div className="metric-label">Начисление</div>
          <div className="metric-number">
            <strong>{fmt(account?.variable_charge_rub)}</strong>
            <span>₽</span>
          </div>
          <p className="metric-caption">
            {account?.variable_charge_rub == null
              ? "Переменная часть неизвестна"
              : report?.reference?.variable_charge_rub != null
                ? `Переменная часть · в периоде сравнения ${fmt(report.reference.variable_charge_rub)} ₽`
                : "Переменная часть"}
          </p>
          {costDelta != null && (
            <p className="metric-caption">
              Изменение к периоду сравнения · {signedMoney.format(Number(costDelta))} {costUnit}
            </p>
          )}
          {report?.comparison?.tax_basis_matches === false && (
            <p className="metric-caption">Для сравнения начислений нужна единая база НДС.</p>
          )}
        </article>
        <article className="card metric">
          <div className="metric-label">
            {selection.mode === "monthly"
              ? "Изменение расхода"
              : "Ночной перерасход"}
          </div>
          <div className="metric-number">
            <strong>
              {selection.mode === "monthly"
                ? report?.comparison?.quantity.relative == null
                  ? "—"
                  : `${fmt(Number(report.comparison.quantity.relative) * 100, 1)}%`
                : fmt(signal?.observation.excess)}
            </strong>
            <span>
              {selection.mode === "hourly" && signal ? unit(signal.unit) : ""}
            </span>
          </div>
          <p className="metric-caption">
            {selection.mode === "monthly"
              ? selection.normalize_daily || requiresNormalization
                ? "По среднему расходу за день"
                : "Относительно периода сравнения"
              : "Сумма по выявленному эпизоду"}
          </p>
        </article>
        <article className="card metric resources-completeness">
          <div className="metric-label">Полнота показаний</div>
          <div className="metric-number">
            <strong>{!report ? "—" : report.archive_estimate ? "Модельные данные" : account?.quantity == null || comparisonUnavailable ? "Есть пропуски" : "Достаточно"}</strong>
          </div>
          <p className="metric-caption">
            {selection.mode === "monthly" ? "Для сравнения двух периодов" : "Для итога за выбранный период"}
          </p>
        </article>
      </section>
      <div className="analysis-grid resources-analysis">
        {report?.mode === "hourly" && (
          <HourlyProfile report={report} timeZone={report.period?.timezone || office?.timezone || "UTC"} />
        )}
        <section className="card chart-card">
          <div className="section-heading">
            <div>
              <h2>
                {selection.mode === "monthly"
                  ? "Сравнение периодов"
                  : "Расход в закрытые часы"}
              </h2>
              <p>
                {selection.mode === "monthly"
                  ? `${selection.normalize_daily || requiresNormalization ? "Средний расход за день" : names[resource]}, ${unit(report?.comparison?.quantity_unit ?? resourceUnits[resource])}`
                  : `Суточные суммы из почасовых показаний, кВт·ч${office ? ` · ${office.timezone}` : ""}`}
              </p>
              <p>
                {office?.name}{valid && ` · ${displayPeriod(selection.start, selection.end)}`}
              </p>
            </div>
          </div>
          {report && (report.mode === "monthly" && (report.current?.quantity != null || report.reference?.quantity != null) ||
            report.mode === "hourly" && report.analytics?.days.some((day) => day.quantity != null)) ? (
            <>
              {report.mode === "hourly" && (
                <p className="legend" aria-label="Легенда графика">
                  <span>Серый · база</span>
                  <span>Фиолетовый · расход</span>
                  <span>Оранжевый · расход выше базы</span>
                </p>
              )}
              <Chart report={report} />
              <ReportTable report={report} selection={selection} />
            </>
          ) : (
            <p className="empty-message">
              {busy ? "Выполняется расчёт…"
                : report?.mode === "hourly" && report.hourly_readings?.length
                  ? "Для оценки расхода в закрытые часы нужны полные суточные профили."
                  : "Нет данных для отображения."}
            </p>
          )}
        </section>
        <section className="card diagnosis-card" id="recommendations">
          <div className="section-heading">
            <div>
              <h2>Рекомендации</h2>
              <p>Диагностика потребления</p>
            </div>
          </div>
          {report?.mode === "hourly" && report.source.schedule_revision != null && (
            <p>График из паспорта ОПС · версия {report.source.schedule_revision} · {report.source.schedule_timezone}</p>
          )}
          {report?.mode === "hourly" ? (
            report.recommendations?.length ? (
              report.recommendations.map((c) => (
                <article
                  className="diagnosis-note"
                  data-kind={c.status}
                  key={c.id}
                >
                  <p className="diagnosis-kicker">
                    {c.status === "potential"
                      ? "Сигнал к проверке"
                      : "Нужны измерения"}
                  </p>
                  <h3>
                    {c.status === "potential"
                      ? "Ночная нагрузка выше базы"
                      : "Проверьте профиль и график"}
                  </h3>
                  <p>{c.action.summary}</p>
                  {c.status === "potential" && (
                    <p className="calc-detail">
                      {fmt(c.observation.excess)} {unit(c.unit)} ·{" "}
                      {c.observation.residual_cost_rub == null
                        ? "оценка в рублях недоступна"
                        : `${fmt(c.observation.residual_cost_rub)} ₽`}
                    </p>
                  )}
                  <details>
                    <summary>Расчёт и что проверить</summary>
                    <p>
                      {displayPeriod(c.period.start, c.period.end_exclusive)} · расход{" "}
                      {fmt(c.observation.quantity)} · база{" "}
                      {fmt(c.observation.baseline)}
                    </p>
                    <p>{c.observation.calculation}</p>
                    <p>
                      Оценка модельного остатка. Подтверждённая экономия пока
                      неизвестна.
                    </p>
                    <ul>
                      {c.action.checks?.map((check, i) => (
                        <li key={i}>{check}</li>
                      ))}
                    </ul>
                  </details>
                  {c.status === "potential" && permissions.operations && (
                    <button
                      className="button button-subtle"
                      onClick={async () => {
                        try {
                          const r = await request<{ incident: { id: string } }>(
                            "/api/incidents/register",
                            {
                              ...reportSource,
                              office_id: c.office_id,
                              recommendation_id: c.id,
                            },
                          );
                          location.assign(
                            `/incidents?${new URLSearchParams({ id: r.incident.id })}`,
                          );
                        } catch (e) {
                          setNotice((e as Error).message);
                        }
                      }}
                    >
                      Зарегистрировать инцидент
                    </button>
                  )}
                </article>
              ))
            ) : (
              <p className="empty-message">
                {report.analytics?.reason === "office_has_no_closed_hours"
                  ? "По графику ОПС за выбранный период не было часов закрытия."
                  : "Устойчивого ночного перерасхода за период не обнаружено."}
              </p>
            )
          ) : (
            <p className="empty-message">
              {report?.resource === "electricity"
                ? "Для проверки ночной нагрузки нужен почасовой профиль."
                : "Месячные показания позволяют сравнить расход. Почасовая диагностика доступна для электроэнергии."}
            </p>
          )}
          {report?.mode === "monthly" && report.resource === "electricity" && (
            <button
              className="button button-subtle"
              onClick={() => changeMode("hourly")}
            >
              Перейти к почасовым данным
            </button>
          )}
        </section>
      </div>
      <section className="card import-card resources-import-anchor" id="reading-import">
        <div id="import" />
        <div className="section-heading import-heading">
          <div>
            <h2>Импорт показаний</h2>
            <p>{ready && !permissions.import
              ? "Для загрузки показаний требуется право на импорт."
              : selection.mode === "hourly"
              ? "Почасовые данные можно загрузить файлом. Для ручного ввода выберите месячный режим."
              : multiMonthImport
              ? "Для импорта выберите по одному полному месяцу в каждом периоде."
              : "Проверьте строки перед подтверждением расчёта."}</p>
          </div>
          <div className="actions">
            {selection.office_id && permissions.import && <a className="button button-subtle"
              href={`/office-energy?${new URLSearchParams({ office_id: selection.office_id, resource, start: selection.start, end: selection.end, from: "resources" })}#receipt-comparison`}>
              Загрузить фото квитанции
            </a>}
            {selection.mode === "monthly" ? (
              <button
                type="button"
                className="button button-subtle"
                disabled={!importAvailable || importBusy}
                onClick={openManual}
              >
                Ввести вручную
              </button>
            ) : <button type="button" className="button button-subtle" onClick={() => changeMode("monthly")}>
              Перейти к месячному вводу
            </button>}
            <button
              type="button"
              className="button button-subtle"
              disabled={!importAvailable || importBusy}
              onClick={() => previewImport()}
            >
              Подставить пример
            </button>
            <label className="button button-primary upload-control">
              <span>Загрузить CSV или XLSX</span>
              <input
                type="file"
                accept=".csv,.xlsx"
                disabled={!importAvailable || importBusy}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void previewImport(f);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
        </div>
        {selection.office_id === "DEMO-OPS-0012" && selection.mode === "monthly" && resource === "electricity" && (
          <p>Пример за август 2026 и август 2025 для ОПС 0012 · <a href="/examples/import/readings.example.csv" download>CSV</a>{" · "}
            <a href="/examples/import/readings.example.xlsx" download>XLSX</a></p>
        )}
        {selection.office_id === "V2-OPS-0010" && selection.mode === "monthly" && resource === "electricity" && (
          <p>Пример за август 2026 и август 2025 для V2-OPS-0010 · <a href="/examples/import/readings.v2.example.csv" download>CSV</a>{" · "}
            <a href="/examples/import/readings.v2.example.xlsx" download>XLSX</a></p>
        )}
        {manual.length > 0 && (
          <form
            className="manual-form"
            onSubmit={(e) => {
              e.preventDefault();
              void previewImport(
                undefined,
                manual.map((row) => ({
                  ...row,
                  value: row.value.replace(",", "."),
                  unit: meters.find((m) => m.id === row.meter_id)?.unit,
                })),
              );
            }}
          >
            <h3>Показания прибора</h3>
            <p className="small-note">
              Введите накопительные показания с прибора или из журнала учёта.
              Для расчёта нужны значения на начало и конец каждого периода.
              Даты указаны по местному времени отделения ({office?.timezone}).
            </p>
            <div className="manual-rows">
              {manual.map((row, i) => (
                <fieldset className="manual-row" key={i}>
                  <legend className="visually-hidden">Показание {i + 1}</legend>
                  <label className="field">
                    Прибор
                    <select
                      required
                      value={row.meter_id}
                      onChange={(e) =>
                        setManual(
                          manual.map((r, j) =>
                            j === i ? { ...r, meter_id: e.target.value } : r,
                          ),
                        )
                      }
                    >
                      {meters.length > 1 && (
                        <option value="">Выберите прибор</option>
                      )}
                      {meters.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.id} · {unit(m.unit)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    Местное время
                    <input
                      type="datetime-local"
                      step="1"
                      required
                      value={row.measured_at}
                      onChange={(e) =>
                        setManual(
                          manual.map((r, j) =>
                            j === i ? { ...r, measured_at: e.target.value } : r,
                          ),
                        )
                      }
                    />
                  </label>
                  <label className="field">
                    Значение
                    <input
                      required
                      inputMode="decimal"
                      pattern="[0-9]+([.,][0-9]+)?"
                      value={row.value}
                      onChange={(e) =>
                        setManual(
                          manual.map((r, j) =>
                            j === i ? { ...r, value: e.target.value } : r,
                          ),
                        )
                      }
                    />
                  </label>
                  <button
                    type="button"
                    className="button button-subtle"
                    disabled={manual.length <= 1}
                    onClick={() => setManual(manual.filter((_, j) => j !== i))}
                  >
                    Убрать
                  </button>
                </fieldset>
              ))}
            </div>
            <div className="manual-actions">
              <button
                type="button"
                className="button button-subtle"
                disabled={manual.length >= 48}
                onClick={() => {
                  setManual([
                    ...manual,
                    {
                      meter_id: meters.length === 1 ? meters[0].id : "",
                      measured_at: "",
                      value: "",
                    },
                  ]);
                }}
              >
                Добавить показание
              </button>
              <button className="button button-primary" disabled={importBusy}>
                Проверить показания
              </button>
            </div>
          </form>
        )}
        <p className="import-status" role="status">
          {importStatus}
        </p>
        {preview && (
          <>
            <div className="preview-heading">
              <h3>Предпросмотр</h3>
              {preview.source === "archive" && preview.candidates > 0 && (
                <a
                  className="text-button"
                  href={`/api/sample/${encodeURIComponent(preview.token)}`}
                  download="example-readings.csv"
                >
                  Скачать CSV из примера
                </a>
              )}
            </div>
            <p className="small-note">
              К подтверждению: {preview.candidates} · показано:{" "}
              {preview.rows.length} · замечаний: {preview.issue_count}
            </p>
            {preview.issues.length > 0 && (
              <ul className="issue-list" data-errors={errors}>
                {preview.issues.map((issue, i) => (
                  <li key={i}>
                    Строка {issue.line} · {issue.message}
                  </li>
                ))}
              </ul>
            )}
            {preview.rows.length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Прибор</th>
                      <th>
                        {selection.mode === "hourly"
                          ? "Интервал (UTC)"
                          : "Момент (UTC)"}
                      </th>
                      <th>Показание</th>
                      <th>Единица</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.rows.map((r, i) => (
                      <tr key={i}>
                        <td>{r.meter_id}</td>
                        <td>
                          {[r.interval_start, r.measured_at]
                            .filter(Boolean)
                            .map((v) => displayCalendarDate(v!.slice(0, 16)))
                            .join(" — ")}
                        </td>
                        <td>{r.value}</td>
                        <td>{unit(r.unit)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="import-footer">
              {errors && (
                <label className="check-label">
                  <input
                    type="checkbox"
                    checked={partial}
                    onChange={(e) => setPartial(e.target.checked)}
                  />{" "}
                  Подтвердить строки без ошибок
                </label>
              )}
              <button
                className="button button-primary"
                disabled={
                  !permissions.approve ||
                  !preview.candidates ||
                  (errors && !partial) ||
                  importBusy
                }
                onClick={confirm}
              >
                Подтвердить импорт
              </button>
            </div>
          </>
        )}
        <details className="file-spec">
          <summary>Формат файла</summary>
          <p>
            Столбцы <code>meter_id</code>, <code>measured_at</code>,{" "}
            <code>value</code> и <code>unit</code>. Для почасовых показаний
            добавьте <code>interval_start</code>. Время — ISO 8601 со смещением,
            значение — с точкой.
          </p>
          {preview && (
            <p>Приборы для выбранного периода: {preview.meters.join(", ")}</p>
          )}
        </details>
      </section>
      <section className="card import-card import-history" id="saved-imports">
        <div className="section-heading">
          <div>
            <h2>Журнал импорта</h2>
            <p>Подтверждённые партии выбранного ОПС.</p>
          </div>
        </div>
        <div className="history-results" aria-live="polite">
          {historyStatus && <p className="empty-message">{historyStatus}</p>}
          {history.map((entry) => (
            <article className="history-item" key={entry.token}>
              <div>
                <strong>
                  {entry.mode === "hourly"
                    ? "Почасовые показания"
                    : "Месячные показания"}{" "}
                  · {names[entry.resource]}
                </strong>
                <p>
                  {new Date(entry.saved_at).toLocaleString("ru-RU")} · строк:{" "}
                  {entry.applied} ·{" "}
                  {origin(entry.source).toLocaleLowerCase("ru-RU")}
                </p>
              </div>
              <div className="history-actions">
                <button
                  className="button button-subtle"
                  onClick={() => openSaved(entry.token)}
                >
                  Открыть расчёт
                </button>
                {["csv", "xlsx"].map((ext) => (
                  <a
                    key={ext}
                    className="button button-subtle"
                    href={`/api/imports/${encodeURIComponent(entry.token)}/export.${ext}`}
                    download={`energy-report.${ext}`}
                  >
                    {ext.toUpperCase()}
                  </a>
                ))}
              </div>
            </article>
          ))}
        </div>
      </section>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
