import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { init } from "./charts";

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
type Report = {
  mode: "monthly" | "hourly";
  resource: string;
  unit: string;
  current?: Period;
  reference?: Period;
  period?: Period;
  accounting?: Period;
  comparison?: {
    daily_normalized: boolean;
    quantity_unit: string;
    quantity: { current: string; reference: string; relative: number | null };
  };
  analytics?: {
    days: {
      day: string;
      quantity: string | null;
      expected_quantity: string | null;
      status: string;
    }[];
  };
  recommendations?: Recommendation[];
  source: { readings?: string; data_origin?: string };
  reason?: string;
};
type Office = { id: string; name: string; region_id: string; timezone: string };
type Meter = { id: string; unit: string };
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
const names: Record<string, string> = {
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
const origin = (source: string) =>
  (
    ({ manual: "Ручной ввод", file: "Показания из файла" }) as Record<
      string,
      string
    >
  )[source] || "Синтетические данные";
async function request<T>(path: string, payload?: unknown): Promise<T> {
  const response = await fetch(
    path,
    payload === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
  );
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || "Не удалось выполнить запрос.");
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
function Chart({ report }: { report: Report }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = init(ref.current);
    if (report.mode === "monthly") {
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
        tooltip: { trigger: "axis", renderMode: "richText" },
        grid: { left: 130, right: 25, top: 20, bottom: 35 },
        xAxis: { type: "value" },
        yAxis: {
          type: "category",
          data: ["Период сравнения", "Выбранный период"],
        },
        series: [
          {
            type: "bar",
            data: values,
            itemStyle: { color: "#8060bc" },
            barMaxWidth: 35,
          },
        ],
      });
    } else {
      const days = report.analytics?.days || [];
      chart.setOption({
        tooltip: { trigger: "axis", renderMode: "richText" },
        grid: { left: 50, right: 20, top: 20, bottom: 55 },
        xAxis: {
          type: "category",
          data: days.map((d) => d.day),
          axisLabel: { rotate: 45 },
        },
        yAxis: { type: "value" },
        series: [
          {
            name: "База",
            type: "bar",
            data: days.map((d) =>
              d.expected_quantity == null ? null : Number(d.expected_quantity),
            ),
            itemStyle: { color: "#a4a7b4" },
          },
          {
            name: "Расход",
            type: "bar",
            data: days.map((d) => ({
              value: d.quantity == null ? null : Number(d.quantity),
              itemStyle: {
                color: d.status === "elevated" ? "#df7540" : "#8060bc",
              },
            })),
          },
        ],
      });
    }
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [report]);
  return (
    <div
      ref={ref}
      role="img"
      aria-label={
        report.mode === "monthly"
          ? "Сравнение потребления по периодам"
          : "Суточное потребление и база в закрытые часы"
      }
      style={{ height: 280, width: "100%" }}
    />
  );
}
function App() {
  const [selection, setSelection] = useState<Selection>({
    mode: "monthly",
    office_id: "",
    start: "2026-08-01",
    end: "2026-09-01",
    resource: "electricity",
    reference_start: "2025-08-01",
    reference_end: "2025-09-01",
    normalize_daily: false,
  });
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
  const filterForm = useRef<HTMLFormElement>(null);
  const reportVersion = useRef(0),
    importVersion = useRef(0),
    historyVersion = useRef(0),
    selectionRef = useRef(selection);
  useEffect(() => {
    selectionRef.current = selection;
  }, [selection]);
  useEffect(() => {
    let active = true;
    (async () => {
      await window.peiSession;
      if (!active) return;
      setPermissions({
        import: window.peiCan("energy.import"),
        approve: window.peiCan("energy.approve"),
        operations: window.peiCan("operations.create"),
      });
      try {
        const c = await request<{ offices: Office[]; dataset_id: string }>(
          "/api/offices",
        );
        if (!active) return;
        setOffices(c.offices);
        setDataset(c.dataset_id);
        const office =
          c.offices.find((o) => o.id === "DEMO-OPS-0012") || c.offices[0];
        if (office) {
          const next = { ...selectionRef.current, office_id: office.id };
          selectionRef.current = next;
          setSelection(next);
          void calculate(next);
          void loadHistory(office.id);
        }
        setReady(true);
      } catch (e) {
        setNotice((e as Error).message);
      }
    })();
    return () => {
      active = false;
    };
  }, []);
  function update(next: Selection) {
    reportVersion.current++;
    importVersion.current++;
    setBusy(false);
    setImportBusy(false);
    selectionRef.current = next;
    setSelection(next);
    setPreview(null);
    setManual([]);
    setPartial(false);
    setImportStatus("");
    setReport(null);
    setNotice("Нажмите «Рассчитать», чтобы обновить отчёт.");
    if (next.office_id !== selection.office_id)
      void loadHistory(next.office_id);
  }
  function changeMode(mode: Selection["mode"]) {
    const next = {
      ...selection,
      mode,
      start: mode === "monthly" ? "2026-08-01" : "2026-07-06",
      end: mode === "monthly" ? "2026-09-01" : "2026-07-23",
      reference_start: "2025-08-01",
      reference_end: "2025-09-01",
    };
    update(next);
    void calculate(next);
  }
  async function calculate(source: Selection) {
    const stamp = ++reportVersion.current;
    setBusy(true);
    setNotice("");
    setReport(null);
    try {
      const r = await request<Report>("/api/demo", {
        ...source,
        resource: source.mode === "monthly" ? source.resource : "electricity",
      });
      if (stamp === reportVersion.current) {
        setReport(r);
        setReportSource({
          ...source,
          resource: source.mode === "monthly" ? source.resource : "electricity",
        });
        setNotice(
          r.reason === "resource_not_applicable"
            ? "Выбранный ресурс не учитывается для этого отделения."
            : r.reason === "no_primary_cumulative_meter"
              ? "Для этого периода нет основного прибора."
              : (r.mode === "monthly"
                    ? r.current?.missing_exact_boundaries
                    : r.accounting?.issues
                  )?.length &&
                  (r.mode === "monthly"
                    ? r.current?.quantity
                    : r.accounting?.quantity) == null
                ? "В показаниях есть пропуски. Итог за весь период неизвестен."
                : "",
        );
      }
    } catch (e) {
      if (stamp === reportVersion.current) setNotice((e as Error).message);
    } finally {
      if (stamp === reportVersion.current) setBusy(false);
    }
  }
  async function loadHistory(office: string) {
    const stamp = ++historyVersion.current;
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
    if (!filterForm.current?.reportValidity()) return;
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
    if (!filterForm.current?.reportValidity()) return;
    const stamp = ++importVersion.current;
    setPreview(null);
    setImportBusy(true);
    setImportStatus("Загружаем приборы…");
    try {
      const params = new URLSearchParams(
        Object.entries(selection).map(([k, v]) => [k, String(v)]),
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
      setManual([
        {
          meter_id: d.meters.length === 1 ? d.meters[0].id : "",
          measured_at: `${selection.start}T00:00`,
          value: "",
        },
      ]);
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
        reportVersion.current++;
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
    try {
      const result = await request<{ office_id: string; report: Report }>(
        `/api/imports/${encodeURIComponent(token)}`,
      );
      if (result.office_id !== selectionRef.current.office_id) return;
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
      update(next);
      reportVersion.current++;
      setReport(r);
      setReportSource({ import_token: token });
      setNotice("Открыт сохранённый расчёт из журнала импорта.");
      document.getElementById("overview")?.scrollIntoView();
    } catch (e) {
      setNotice((e as Error).message);
    }
  }
  const account =
      report?.mode === "monthly" ? report.current : report?.accounting,
    signal = report?.recommendations?.find((c) => c.status === "potential"),
    errors = preview?.issues.some((i) => i.severity === "error"),
    office = offices.find((o) => o.id === selection.office_id);
  return (
    <>
      <section className="page-header" id="overview">
        <div>
          <h1>Энергопотребление</h1>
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
        className="card filter-card"
        ref={filterForm}
        onSubmit={(e) => {
          e.preventDefault();
          void calculate(selection);
        }}
      >
        <div className="filter-grid">
          <label className="field office-field">
            Отделение
            <select
              required
              value={selection.office_id}
              disabled={!ready}
              onChange={(e) =>
                update({ ...selection, office_id: e.target.value })
              }
            >
              {offices.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name} · {o.region_id}
                </option>
              ))}
            </select>
          </label>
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
            <div className="date-pair">
              <input
                aria-label="Начало периода"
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
                type="date"
                required
                value={selection.end}
                onChange={(e) => update({ ...selection, end: e.target.value })}
              />
            </div>
          </fieldset>
          {selection.mode === "monthly" && (
            <fieldset className="date-group">
              <legend>Период сравнения</legend>
              <div className="date-pair">
                <input
                  aria-label="Начало периода сравнения"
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
                  type="date"
                  required
                  value={selection.reference_end}
                  onChange={(e) =>
                    update({ ...selection, reference_end: e.target.value })
                  }
                />
              </div>
            </fieldset>
          )}
          <button
            className="button button-primary calculate"
            disabled={busy || !ready}
          >
            Рассчитать
          </button>
        </div>
        <div className="filter-meta">
          <span>{office?.timezone}</span>
          <span>Конечная дата не включается</span>
          {selection.mode === "monthly" && (
            <label className="check-label">
              <input
                type="checkbox"
                checked={selection.normalize_daily}
                onChange={(e) =>
                  update({ ...selection, normalize_daily: e.target.checked })
                }
              />{" "}
              Сравнивать среднее за день
            </label>
          )}
          <span>
            {dataset}
            {report &&
              ` · ${origin(report.source.readings === "manual_cumulative_registers" ? "manual" : report.source.data_origin === "uploaded_unverified" ? "file" : "archive")}`}
          </span>
        </div>
      </form>
      {notice && (
        <div className="notice" role="status">
          {notice}
        </div>
      )}
      <section className="metrics" aria-label="Показатели">
        <article className="card metric">
          <div className="metric-label">Потребление</div>
          <div className="metric-number">
            <strong>{fmt(account?.quantity)}</strong>
            <span>
              {unit(report?.unit || resourceUnits[selection.resource])}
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
              ? "Переменное начисление неизвестно"
              : report?.reference?.variable_charge_rub != null
                ? `Период сравнения: ${fmt(report.reference.variable_charge_rub)} ₽`
                : "Переменная часть"}
          </p>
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
                  : `${fmt(report.comparison.quantity.relative * 100, 1)}%`
                : fmt(signal?.observation.excess)}
            </strong>
            <span>
              {selection.mode === "hourly" && signal ? unit(signal.unit) : ""}
            </span>
          </div>
          <p className="metric-caption">
            {selection.mode === "monthly"
              ? "Относительно периода сравнения"
              : "Сумма по выявленному эпизоду"}
          </p>
        </article>
      </section>
      <div className="analysis-grid">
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
                  ? `${report?.comparison?.daily_normalized ? "Средний расход за день" : "Потребление"}, ${unit(report?.comparison?.quantity_unit || report?.unit)}`
                  : "Суточные суммы из почасовых показаний, кВт·ч"}
              </p>
            </div>
          </div>
          {report ? (
            <Chart report={report} />
          ) : (
            <p className="empty-message">
              {busy ? "Выполняется расчёт…" : "Нет данных для отображения."}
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
                      {c.period.start} — {c.period.end_exclusive} · расход{" "}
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
                Устойчивого ночного перерасхода за период не обнаружено.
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
      <section className="card import-card" id="import">
        <div className="section-heading import-heading">
          <div>
            <h2>Импорт показаний</h2>
            <p>Проверьте строки перед подтверждением расчёта.</p>
          </div>
          <div className="actions">
            {selection.mode === "monthly" && (
              <button
                type="button"
                className="button button-subtle"
                disabled={!permissions.import || importBusy}
                onClick={openManual}
              >
                Ввести вручную
              </button>
            )}
            <button
              type="button"
              className="button button-subtle"
              disabled={!permissions.import || importBusy}
              onClick={() => previewImport()}
            >
              Подставить пример
            </button>
            <label className="button button-primary upload-control">
              <span>Загрузить CSV или XLSX</span>
              <input
                type="file"
                accept=".csv,.xlsx"
                disabled={!permissions.import || importBusy}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void previewImport(f);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
        </div>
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
              Время отделения · {office?.timezone}. Для сравнения добавьте
              показания на границах обоих периодов.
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
                  const dates = [
                    selection.start,
                    selection.end,
                    selection.reference_start,
                    selection.reference_end,
                  ];
                  setManual([
                    ...manual,
                    {
                      meter_id: meters.length === 1 ? meters[0].id : "",
                      measured_at: dates[manual.length]
                        ? `${dates[manual.length]}T00:00`
                        : "",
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
                            .map((v) => v!.replace("T", " ").slice(0, 16))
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
