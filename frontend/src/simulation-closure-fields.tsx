import { useState } from "react";

type OfficeOption = { id: string; name?: string; code?: string };

export function ClosureFields({ offices }: { offices: OfficeOption[] }) {
  const [officeId, setOfficeId] = useState("");
  const officeOption = (office: OfficeOption) => (
    <option value={office.id} key={office.id}>{office.code || office.id} · {office.name ?? "ОПС"}</option>
  );
  return <>
    <label className="field">Закрываемое отделение
      <select name="closure_office" required value={officeId} onChange={(event) => setOfficeId(event.target.value)}>
        <option value="">Выберите ОПС</option>
        {offices.map(officeOption)}
      </select>
    </label>
    <label className="field">Начало периода<input name="closure_start" type="date" defaultValue="2026-07-01" required /></label>
    <label className="field">Конец периода не включается<input name="closure_end" type="date" defaultValue="2026-10-01" required /></label>
    <label className="field">Операторов в каждом ОПС<input name="closure_operators" type="number" min="1" max="100" required /></label>
    <label className="field">Посещений на оператора в час<input name="closure_service" type="number" min="0.01" max="1000" step="0.01" required /></label>
    <label className="field">Принимающее отделение
      <select key={officeId} name="closure_destination" disabled={!officeId}>
        <option value="">Без перевода</option>
        {offices.filter((office) => office.id !== officeId).map(officeOption)}
      </select>
    </label>
    <label className="field">Доля перевода, %<input name="closure_share" type="number" min="0" max="100" step="0.1" defaultValue="100" required /></label>
  </>;
}

export function closureParameters(form: HTMLFormElement) {
  const fields = new FormData(form);
  const destination = String(fields.get("closure_destination") ?? "");
  return {
    office: fields.get("closure_office"),
    start: fields.get("closure_start"),
    end: fields.get("closure_end"),
    operators: Number(fields.get("closure_operators")),
    service_per_hour: Number(fields.get("closure_service")),
    shares: destination ? { [destination]: Number(fields.get("closure_share")) / 100 } : {},
  };
}
