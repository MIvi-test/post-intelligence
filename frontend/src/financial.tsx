import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type Value = string | number | null;
type Episode = { id: string; start: string; end: string; excess: Value; estimated_cost_rub: Value; tariff_ids: string[]; baseline: { start: string | null; end: string | null; basis: string }; validation: { count: number } };
type Assessment = { work_id: string; start: string; end: string; variable_savings_rub: Value; baseline: { method: string; start?: string; end?: string; comparability_note?: string }; source_detail: { import_token?: string; current_tariff_ids?: string[] } };
type Office = { id: string; name: string; applicable: boolean; comparable_days: number; eligible_days: number; model_cost_rub: Value; assessed_savings_rub: Value; excluded_overlapping_assessments: number; episodes: Episode[]; assessments: Assessment[] };
type Result = { resource: string; unit: string; period: { start: string; end_exclusive: string }; model_version: string; source: unknown; summary: { model_cost_rub: Value; model_cost_known_rub: Value; assessed_savings_rub: Value; assessed_works: number; comparable_days: number; eligible_days: number; unpriced_or_unassessed_offices: number; excluded_overlapping_assessments: number }; offices: Office[] };
const resources: Record<string, string> = { electricity: "Электричество", heat: "Тепло", water: "Вода", gas: "Газ" };
function amount(value: Value | undefined) { if (value == null) return "н/д"; const s = String(value); const [a,b] = s.split("."); return a.replace(/\B(?=(\d{3})+(?!\d))/g, " ") + (b ? `,${b}` : ""); }
function App() {
  const [resource, setResource] = useState("electricity");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ resource }); if (start) query.set("start", start); if (end) query.set("end", end);
    setError(""); setResult(undefined);
    fetch(`/api/financial?${query}`, { signal: controller.signal }).then(async response => { const data = await response.json(); if (!response.ok) throw new Error(data.error || "Ошибка загрузки"); setResult(data); }).catch(e => { if (e.name !== "AbortError") setError(e.message); });
    return () => controller.abort();
  }, [resource, start, end]);
  return <><h1>Финансовый эффект сети</h1><p>Модельный перерасход и оценки завершённых работ показаны отдельно. Это переменная часть затрат, не изменение счёта.</p>
    <div className="filters"><label>Ресурс <select value={resource} onChange={e => setResource(e.target.value)}>{Object.entries(resources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label> <label>Начало <input type="date" value={start} onChange={e => setStart(e.target.value)} /></label> <label>Конец (не включён) <input type="date" value={end} onChange={e => setEnd(e.target.value)} /></label></div>
    {error && <p role="alert">{error}</p>}{!result && !error && <p>Загрузка…</p>}
    {result && <><p>Окно: {result.period.start} — {result.period.end_exclusive} (конец не включён). Модель {result.model_version}. Источник: демонстрационный архив.</p>
      <div className="cards"><section className="card"><h2>Модельный перерасход</h2><strong>{amount(result.summary.model_cost_rub)} ₽</strong><p>Известная часть: {amount(result.summary.model_cost_known_rub)} ₽. Неполных ОПС: {result.summary.unpriced_or_unassessed_offices}. Сопоставимых дней: {result.summary.comparable_days} / {result.summary.eligible_days}.</p></section>
      <section className="card"><h2>Оценённая экономия работ</h2><strong>{amount(result.summary.assessed_savings_rub)} ₽</strong><p>Работ: {result.summary.assessed_works}. Отрицательное значение означает рост расхода. Исключено пересечений: {result.summary.excluded_overlapping_assessments}.</p></section></div>
      <p>Перерасход включает только эпизоды детектора с проверенной исторической моделью; неполная стоимость не считается нулём. Экономия включает сохранённые оценки подтверждённых работ по загруженным данным, чей постпериод целиком находится в окне. Пересекающиеся оценки одного ресурса ОПС исключены. Оценка работы не является проверкой причинности.</p>
      <h2>ОПС и эпизоды</h2>{result.offices.map(office => <details className="card" key={office.id}><summary><strong>{office.name}</strong> ({office.id}) — модель: {amount(office.model_cost_rub)} ₽; оценка работ: {amount(office.assessed_savings_rub)} ₽</summary><p>{office.applicable ? `Сопоставимых дней: ${office.comparable_days} / ${office.eligible_days}` : "Ресурс неприменим"}</p>
        <h3>Эпизоды</h3>{office.episodes.length === 0 ? <p>Нет эпизодов в окне.</p> : office.episodes.map(ep => <div key={ep.id}><p><strong>{ep.start} — {ep.end}</strong> (конец не включён): {amount(ep.excess)} {result.unit}, {amount(ep.estimated_cost_rub)} ₽. Тарифы: {ep.tariff_ids.join(", ") || "н/д"}.</p><p>База: {ep.baseline.start || "н/д"} — {ep.baseline.end || "н/д"}, {ep.baseline.basis}; проверочных дней: {ep.validation.count}.</p></div>)}
        <h3>Оценки работ</h3>{office.assessments.length === 0 ? <p>Нет подходящих сохранённых оценок.</p> : office.assessments.map(a => <div key={a.work_id}><p><a href={`/operations?work_id=${encodeURIComponent(a.work_id)}`}>{a.work_id}</a>: {amount(a.variable_savings_rub)} ₽ за {a.start} — {a.end} (конец не включён).</p><p>База: {a.baseline.start || "н/д"} — {a.baseline.end || "н/д"}; метод {a.baseline.method}; импорт {a.source_detail.import_token || "н/д"}; тарифы {(a.source_detail.current_tariff_ids || []).join(", ") || "н/д"}. {a.baseline.comparability_note}</p></div>)}
      </details>)}<details><summary>Происхождение данных модели</summary><pre>{JSON.stringify(result.source, null, 2)}</pre></details></>}
  </>;
}
createRoot(document.getElementById("root")!).render(<App />);
