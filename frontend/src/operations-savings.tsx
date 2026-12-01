import { type FormEvent, useEffect, useState } from "react";
import { displayCalendarDate } from "./resource-periods";
import { type HistoryEvent, type Work, formFields, localTime, messageOf, request } from "./operations-api";

type Period = { start: string; end_exclusive: string };
type Import = { token: string; resource: string; saved_at: string; mode: string; source: string; applied: number };
type Savings = {
  status: string;
  start: string;
  end: string;
  baseline_quantity: string | number | null;
  actual_quantity: string | number | null;
  unit: string;
  quantity_savings: string | number | null;
  variable_savings_rub: string | number | null;
  tariff_effect_rub: string | number | null;
  bill_change_rub: string | number | null;
  intervention_date: string;
} & (
  {
    source: "synthetic";
    baseline: { model_version: string; validation: { mae: number | null }; training: { start: string; end: string; count: number } };
    coverage: { paired_days: number; expected_days: number };
    source_detail: { dataset_id: string };
  } | {
    source: "approved_import";
    baseline: { start: string; end: string; comparability_note: string; calculation_id: string };
    actual_calculation_id: string;
    source_detail: { import_token: string };
  }
);
export type WorkDetail = { history: HistoryEvent[]; savings?: Savings };

const resources = { electricity: "Электричество", heat: "Тепло", water: "Вода", gas: "Газ" };
const numberFormatter = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 });
const formatNumber = (value: number | string | null) => value == null ? "нет данных" : numberFormatter.format(Number(value));
const periodLabel = (start?: string, end?: string) => start && end ? `${displayCalendarDate(start)} — ${displayCalendarDate(end)} (конец не включён)` : "нет данных";

function SavingsResult({ result }: { result: Savings }) {
  const synthetic = result.source === "synthetic";
  const rows = [
    ["Постпериод", periodLabel(result.start, result.end)],
    ["Период базовой линии", synthetic
      ? periodLabel(result.baseline.training.start, result.baseline.training.end)
      : periodLabel(result.baseline.start, result.baseline.end)],
    ["База / факт", `${formatNumber(result.baseline_quantity)} / ${formatNumber(result.actual_quantity)} ${result.unit}`],
    ["Изменение расхода относительно базы", `${formatNumber(result.quantity_savings)} ${result.unit} (база − факт)`],
    ["Эффект объёма по тарифу постпериода", `${formatNumber(result.variable_savings_rub)} ₽`],
    ["Эффект изменения ставки", `${formatNumber(result.tariff_effect_rub)} ₽`],
    ["Изменение переменной части счёта", `${formatNumber(result.bill_change_rub)} ₽ (факт − база)`],
  ];
  if (synthetic) {
    rows.push(
      ["История модели", `${result.baseline.model_version} · ${result.baseline.training.count} дней`],
      ["Средняя ошибка на исторической проверке", `${formatNumber(result.baseline.validation.mae)} ${result.unit}/сутки`],
      ["Покрытие постпериода", `${result.coverage.paired_days} из ${result.coverage.expected_days} дней`],
      ["Источник", result.source_detail.dataset_id],
    );
  } else {
    rows.push(
      ["Описание сопоставимости", result.baseline.comparability_note],
      ["Подтверждённая партия импорта", result.source_detail.import_token],
      ["Расчёты учёта", `${result.baseline.calculation_id} / ${result.actual_calculation_id}`],
    );
  }
  rows.push(["Дата вмешательства", result.intervention_date]);
  const status = result.status === "insufficient_data" ? "Недостаточно данных, оценка не сохранена."
    : synthetic ? "Демонстрация по синтетическим данным" : "Оценка по подтверждённому импорту показаний";
  return <>
    <strong>{status}</strong>
    <dl className="operations-history">{rows.map(([label, value]) =>
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <p className="operations-hint">Оценка в рублях использует модельные переменные ставки. Сравнение не устанавливает причинность.</p>
  </>;
}

export function WorkSavings({ work, detail, zone }: { work: Work; detail: WorkDetail; zone: string }) {
  const [result, setResult] = useState(detail.savings);
  const [source, setSource] = useState("approved_import");
  const [resource, setResource] = useState("electricity");
  const [token, setToken] = useState("");
  const [imports, setImports] = useState<Import[]>([]);
  const [importDescription, setImportDescription] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const canVerify = window.peiCan("operations.verify");
  const saved = result?.status === "assessed";
  const synthetic = source === "synthetic";
  const completed = detail.history.filter((event) => event.status === "completed").at(-1);
  const completedDay = completed && new Intl.DateTimeFormat("sv-SE", { timeZone: zone, dateStyle: "short" })
    .format(new Date(completed.recorded_at));

  useEffect(() => {
    if (!canVerify || saved) return;
    let active = true;
    request<{ imports: Import[] }>(`/api/imports?office_id=${encodeURIComponent(work.office_id)}`)
      .then(({ imports }) => {
        if (active) setImports(imports.filter((item) => item.mode === "monthly" && item.source !== "archive" && item.applied > 0));
      }).catch((failure: unknown) => { if (active) setError(messageOf(failure)); });
    return () => { active = false; };
  }, [canVerify, saved, work.office_id]);

  useEffect(() => {
    if (synthetic || !token) return;
    let active = true;
    request<{ report: { reference?: Period; current?: Period } }>(`/api/imports/${encodeURIComponent(token)}`)
      .then(({ report }) => {
        if (active) setImportDescription(`База ${periodLabel(report.reference?.start, report.reference?.end_exclusive)}. Постпериод ${periodLabel(report.current?.start, report.current?.end_exclusive)}.`);
      }).catch((failure: unknown) => { if (active) setError(messageOf(failure)); });
    return () => { active = false; };
  }, [synthetic, token]);

  function resetImport() {
    setToken("");
    setImportDescription("");
    setError("");
  }

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const fields = formFields(event.currentTarget);
      const { savings } = await request<{ savings: Savings }>("/api/operations/savings", { id: work.id, ...fields });
      setResult(savings);
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  }

  return <>
    {!result && !canVerify && <p className="operations-hint">Оценка пока не сохранена.</p>}
    {!detail.savings && !saved && canVerify && <form onSubmit={(event) => void calculate(event)}>
      <div className="operations-form-grid">
        <label className="field">Источник<select name="source" value={source} onChange={(event) => { setSource(event.target.value); resetImport(); }}>
          <option value="approved_import">Подтверждённый импорт показаний</option><option value="synthetic">Синтетический архив</option>
        </select></label>
        <label className="field">Ресурс<select name="resource" value={resource} onChange={(event) => { setResource(event.target.value); resetImport(); }}>
          {Object.entries(resources).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label className="field">Дата вмешательства<input name="intervention_date" type="date" max={completedDay} defaultValue={completedDay} required /></label>
        <label className="field" hidden={synthetic}>Партия импорта<select name="import_token" value={token} disabled={synthetic} required onChange={(event) => {
          resetImport();
          setToken(event.target.value);
        }}>
          <option value="">Выберите партию</option>
          {imports.filter((item) => item.resource === resource).map((item) =>
            <option key={item.token} value={item.token}>{localTime(item.saved_at, zone, true)} · {item.token.slice(0, 8)}</option>)}
        </select></label>
        <label className="field" hidden={synthetic}>Погода, режим, посещаемость и другие изменения<textarea name="comparability_note" maxLength={600} rows={3} disabled={synthetic} required /></label>
        <label className="field" hidden={!synthetic}>Начало постпериода<input name="start" type="date" disabled={!synthetic} required /></label>
        <label className="field" hidden={!synthetic}>Конец постпериода без этого дня<input name="end" type="date" disabled={!synthetic} required /></label>
      </div>
      <p className="operations-hint" role="status">{error || (synthetic
        ? "Суточная база обучается на истории до вмешательства с учётом режима и доступных погодных факторов."
        : importDescription || "Выберите загруженную вручную или из файла партию с полным сравнением одного календарного месяца в обоих годах.")}</p>
      <button className="button button-primary" disabled={busy}>{synthetic ? "Рассчитать демонстрацию" : "Рассчитать и сохранить"}</button>
    </form>}
    {result && <SavingsResult result={result} />}
  </>;
}
