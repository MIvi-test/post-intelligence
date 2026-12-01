import React, { useState } from "react";

const fields: Record<string, string> = {external_id: "Внешний ID", office_code: "Код ОПС", title: "Название", resource: "Ресурс", capex_rub: "Вложения, ₽", annual_net_savings_rub: "Чистая экономия, ₽/год"};
const optionalFields = {
  annual_gross_savings_rub: "Валовая экономия, ₽/год",
  annual_incremental_opex_rub: "Изменение операционных затрат, ₽/год",
  overlap_key: "Ключ пересечения",
  mandatory: "Обязательное мероприятие",
};
const mappingFields = {...fields, ...optionalFields};
const legacyAliases: Record<string, string> = {title: "name", annual_net_savings_rub: "expected_annual_net_savings_rub"};

type Row = {line: number; state: string; values: Record<string, string>; errors: Record<string, string>};
type Preview = {headers: string[]; rows: Row[]; ready: boolean; imported?: number};
export function PortfolioImport({onComplete, offices, datasetId}: {onComplete: () => void; datasetId: string; offices: {code: string; resources: string[]}[]}) {
  const [file, setFile] = useState<{name: string; content_base64: string}>();
  const [headers, setHeaders] = useState<string[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [preview, setPreview] = useState<Preview>();
  const [message, setMessage] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [busy, setBusy] = useState(false);
  async function send(path: string, input: unknown): Promise<Preview> {
    const response = await fetch(`/api/demo/savings-portfolio/import/${path}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(input)});
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "Ошибка импорта.");
    return body;
  }
  async function choose(selected?: File) {
    setFile(undefined); setPreview(undefined); setHeaders([]); setMessage("");
    if (!selected) return;
    if (selected.size > 1024 * 1024) {setMessage("Файл должен быть не больше 1 МБ."); return;}
    setBusy(true);
    try {
      const encoded = await new Promise<string>((resolve, reject) => {const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(",")[1]); reader.onerror = reject; reader.readAsDataURL(selected);});
      const next = {name: selected.name, content_base64: encoded};
      const result = await send("preview", {file: next});
      setFile(next); setHeaders(result.headers); setMapping(Object.fromEntries(Object.keys(mappingFields).map(k => [k, [k, legacyAliases[k]].find(h => result.headers.includes(h)) ?? ""])));
    } catch (e) {setMessage((e as Error).message);} finally {setBusy(false);}
  }
  async function perform(confirm: boolean) {
    setBusy(true); setMessage("");
    try {
      const result = await send(confirm ? "confirm" : "preview", {file, source_id: sourceId.trim(), mapping: Object.fromEntries(Object.entries(mapping).filter(([, column]) => column))});
      if (confirm) {setMessage(`Добавлено: ${result.imported}. Повторные записи пропущены.`); setPreview(undefined); onComplete();}
      else setPreview(result);
    } catch (e) {setMessage((e as Error).message); setPreview(undefined);} finally {setBusy(false);}
  }
  function download(example: boolean) {
    const office = offices.find(o => o.resources.some(r => ["electricity", "heat", "water"].includes(r)));
    if (example && !office) {setMessage("Нет доступного ОПС с поддерживаемым ресурсом для примера."); return;}
    const code = `"${(office?.code || "").replace(/"/g, '""')}"`;
    const resource = office?.resources.find(r => ["electricity", "heat", "water"].includes(r));
    const csv = Object.keys(fields).join(",") + "\n" + (example ? `MEASURE-001,${code},Пример мероприятия,${resource},30000.00,90000.00\n` : "");
    const url = URL.createObjectURL(new Blob(["\ufeff", csv], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a"); link.href = url; link.download = example ? "measures.example.csv" : "measures.template.csv"; link.click(); URL.revokeObjectURL(url);
  }
  return <details><summary>Загрузить мероприятия</summary><p>CSV UTF-8 или XLSX, до 1 МБ и 1000 строк. Запись всех новых строк только после подтверждения; ошибки или конфликты блокируют импорт целиком. Повтор без изменений пропускается.</p>
    {datasetId === "pei-demo-2026q3-v2" ? <p>
      Шаблон v2 · <a href="/examples/import/measures.v2.template.csv" download>CSV</a>{" · "}
      <a href="/examples/import/measures.v2.template.xlsx" download>XLSX</a>
      {offices.some(office => office.code === "V2-OPS-0010") && <>{" · "}Пример для V2-OPS-0010 ·{" "}
        <a href="/examples/import/measures.v2.example.csv" download>CSV</a>{" · "}
        <a href="/examples/import/measures.v2.example.xlsx" download>XLSX</a>
      </>}
    </p> : <><button type="button" onClick={() => download(false)}>Скачать шаблон</button>{" "}
      <button type="button" onClick={() => download(true)}>Скачать пример CSV</button></>}
    {offices.some(office => office.code === "DEMO-OPS-0012") && offices.some(office => office.code === "DEMO-OPS-0015") &&
      <a href="/examples/import/measures.example.xlsx" download>Скачать XLSX для ОПС 0012 и 0015</a>}
    <p>Пример использует первое доступное отделение и его ресурс; суммы иллюстративные.</p>
    <label className="field">Файл <input type="file" accept=".csv,.xlsx" disabled={busy} onChange={e => void choose(e.target.files?.[0])} /></label>
    {!!headers.length && <><label className="field">Источник партии
      <input value={sourceId} disabled={busy} onChange={e => {setSourceId(e.target.value); setPreview(undefined);}} />
    </label><p>Для нового формата укажите валовую экономию, изменение операционных затрат и источник партии. Для старого файла достаточно чистой экономии.</p><div className="lab-form">{Object.entries(mappingFields).map(([key, label]) => <label className="field" key={key}>{label}<select value={mapping[key] || ""} onChange={e => {setMapping({...mapping, [key]: e.target.value}); setPreview(undefined);}}><option value="">Выберите колонку</option>{headers.map(h => <option key={h} value={h}>{h}</option>)}</select></label>)}</div><button type="button" disabled={busy} onClick={() => void perform(false)}>Предпросмотр</button></>}
    {preview && <><div className="table-wrap"><table><thead><tr><th>Строка</th><th>ID</th><th>Название</th><th>Результат</th></tr></thead><tbody>{preview.rows.map(row => <tr key={row.line}><td>{row.line}</td><td>{row.values.external_id}</td><td>{row.values.title}</td><td>{({new: "Новая", unchanged: "Уже загружена", conflict: "Конфликт изменения", error: "Ошибка"} as Record<string, string>)[row.state]} {Object.entries(row.errors).map(([k,v]) => `${k in mappingFields ? mappingFields[k as keyof typeof mappingFields] : k}: ${v}`).join("; ")}</td></tr>)}</tbody></table></div><button type="button" disabled={!preview.ready || busy} onClick={() => void perform(true)}>Подтвердить загрузку</button></>}
    <p role="status">{message}</p>
  </details>;
}
