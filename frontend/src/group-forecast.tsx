import { useState } from "react";
import { displayCalendarDate } from "./resource-periods";

type Office = {id: string; name: string; region_id: string; group_id?: string};
type Row = {office: Office; result?: {baseline: {analytical: {expected_failures: number}}}; error?: string};

export function GroupForecast({offices, date}: {offices: Office[]; date: string}) {
  const [region, setRegion] = useState("");
  const [group, setGroup] = useState("");
  const [ids, setIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<Row[]>([]);
  const regional = offices.filter(o => !region || o.region_id === region);
  const available = regional.filter(o => !group || o.group_id === group);
  async function run() {
    setBusy(true);
    setRows([]);
    const collected: Row[] = [];
    for (const office of available.filter(o => ids.includes(o.id))) {
      try {
        const response = await fetch("/api/demo/simulation/office", {method:"POST",
          headers:{"Content-Type":"application/json"}, body:JSON.stringify({office_id:office.id, as_of:date})});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Расчёт недоступен");
        collected.push({office, result:data});
      } catch (error) {
        collected.push({office, error:error instanceof Error ? error.message : "Ошибка запроса"});
      }
    }
    setRows(collected);
    setBusy(false);
  }
  return <section className="card lab-card"><h2>Прогноз отказов по области или группе ОПС</h2>
    <p>Дата среза {displayCalendarDate(date)}. Горизонт — 365 дней, без замены оборудования.</p>
    <fieldset disabled={busy}><label className="field">Область<select value={region} onChange={e => {
      const value = e.target.value; setRegion(value); setGroup(""); setIds(offices.filter(o => o.region_id === value).map(o => o.id)); setRows([]);
    }}><option value="">Все области</option>{[...new Set(offices.map(o => o.region_id))].map(id => <option key={id}>{id}</option>)}</select></label>
    <label className="field">Группа из реестра<select value={group} onChange={e => {
      const value = e.target.value; setGroup(value); setIds(regional.filter(o => !value || o.group_id === value).map(o => o.id)); setRows([]);
    }}><option value="">Все группы</option>{[...new Set(regional.map(o => o.group_id).filter(Boolean))].map(id => <option key={id}>{id}</option>)}</select></label>
    <label className="field">Отделения группы<select multiple value={ids} onChange={e => {
      setIds(Array.from(e.target.selectedOptions, o => o.value)); setRows([]);
    }}>{available.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
    <button className="button button-primary" disabled={!ids.length} onClick={() => void run()}>{busy ? "Выполняется расчёт…" : "Рассчитать группу"}</button></fieldset>
    {!!rows.length && <><p>Рассчитано {rows.filter(r => r.result).length} из {rows.length} ОПС. Ожидаемые первые отказы по рассчитанным ОПС: {rows.reduce((n,r) => n + (r.result?.baseline.analytical.expected_failures ?? 0),0).toFixed(2)}.</p>
    <ul>{rows.map(r => <li key={r.office.id}>{r.office.name} — {r.error ?? r.result?.baseline.analytical.expected_failures.toFixed(2)}</li>)}</ul>
    <button className="button button-subtle" onClick={() => {
      const url = URL.createObjectURL(new Blob([JSON.stringify({as_of:date, region, rows}, null, 2)], {type:"application/json"}));
      const link = document.createElement("a"); link.href=url; link.download="group-forecast.json"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    }}>Выгрузить снимки расчёта</button></>}
  </section>;
}
