import { useEffect, useState, type FormEvent } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { DispatchLayout } from "./dispatch-layout";

type Office = { id: string; name: string; timezone: string };
type Observation = {
  id?: string;
  data: {
    start: string;
    end: string;
    quantity: number | string;
    baseline: number | string;
    excess: number | string;
    unit: string;
    residual_cost_rub?: number | string | null;
    hypothesis: string;
    checks: string[];
    dataset?: string | null;
    model: string;
  };
};
type Incident = {
  id: string;
  office_id: string;
  title: string;
  period_start: string;
  period_end: string;
  work_id: string | null;
  work_status: string | null;
  planned_day: string | null;
  dispatchable: boolean;
  observations: Observation[];
};
type IncidentList = { incidents: Incident[]; offices: Office[] };

const query = new URLSearchParams(location.search);
const focusedIncident = query.get("id");
const focusedOffice = query.get("office_id");
const workStates: Record<string, string> = {
  planned: "Запланирована", assigned: "Назначена", accepted: "Принята",
  in_progress: "В работе", completed: "Выполнена", verified: "Проверена",
  rejected: "Отклонена", cancelled: "Отменена",
};
const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });

async function request<Result>(path: string, body?: Record<string, unknown>): Promise<Result> {
  const response = await fetch(path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : undefined);
  const data = await response.json();
  if (!response.ok) throw new Error(data?.error || "Не удалось выполнить запрос.");
  return data as Result;
}

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "Не удалось выполнить запрос.";
}

function localTimestamp(date: Date, timezone: string) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(date);
  const fields = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${fields.year}-${fields.month}-${fields.day}T${fields.hour}:${fields.minute}`;
}

function WorkForm({ incident, office, onCreate, onError }: {
  incident: Incident; office: Office; onCreate: (incident: Incident) => void; onError: (message: string) => void;
}) {
  const [pending, setPending] = useState(false);
  const [formTimes] = useState(() => {
    const now = Date.now();
    return {
      planned: localTimestamp(new Date(now), office.timezone),
      due: localTimestamp(new Date(now + 4 * 3600000), office.timezone),
    };
  });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = event.currentTarget.elements;
    const input = (name: string) => fields.namedItem(name) as HTMLInputElement;
    setPending(true);
    try {
      const { incident: updated } = await request<{ incident: Incident }>("/api/incidents/work", {
        id: incident.id,
        planned_at: input("planned_at").value,
        due_at: input("due_at").value,
        repair_hours: input("repair_hours").valueAsNumber,
        loss_per_hour: input("loss_per_hour").valueAsNumber,
        safety_priority: input("safety_priority").checked,
      });
      onCreate(updated);
    } catch (error) {
      onError(errorMessage(error));
    } finally {
      setPending(false);
    }
  }

  return <form className="lab-form incident-work" onSubmit={submit}>
    <label className="field">Начало работ, местное время
      <input type="datetime-local" name="planned_at" defaultValue={formTimes.planned} required />
    </label>
    <label className="field">Срок завершения, местное время
      <input type="datetime-local" name="due_at" defaultValue={formTimes.due} required />
    </label>
    <label className="field">Длительность работ, ч
      <input type="number" name="repair_hours" min="0.1" max="24" step="0.1" defaultValue="1" required />
    </label>
    <label className="field">Оценка потерь, ₽/ч
      <input type="number" name="loss_per_hour" min="0" max="1000000" step="any" required />
    </label>
    <label><input type="checkbox" name="safety_priority" /> Аварийный приоритет</label>
    <button className="button button-primary" type="submit" disabled={pending}>Создать выездную работу</button>
  </form>;
}

function IncidentCard({ incident, office, canCreate, selected, onSelect, onCreate, onError }: {
  incident: Incident;
  office?: Office;
  canCreate: boolean;
  selected: boolean;
  onSelect: (id: string, checked: boolean) => void;
  onCreate: (incident: Incident) => void;
  onError: (message: string) => void;
}) {
  const linkedWork = incident.work_id && "/operations?" + new URLSearchParams({
    office_id: incident.office_id, work_id: incident.work_id, planned_day: incident.planned_day ?? "",
  });

  return <article className="card lab-card" id={`incident-${incident.id}`}>
    <h2>{office?.name || incident.office_id} · {incident.title}</h2>
    <p className="incident-details">
      {incident.period_start} — {incident.period_end} (конец не включён) · {workStates[incident.work_status ?? ""] || "Выезд ещё не создан"}
    </p>
    <div className="incident-observations"><details>
      <summary>Наблюдения и гипотезы ({incident.observations.length})</summary>
      <ul>{incident.observations.map(({ id, data }, index) => {
        const assessment = data.residual_cost_rub == null ? "" : ` · ${numbers.format(Number(data.residual_cost_rub))} ₽ по тарифу`;
        const detail = `Факт ${numbers.format(Number(data.quantity))}, база ${numbers.format(Number(data.baseline))}, отклонение ${numbers.format(Number(data.excess))} ${data.unit}${assessment}`;
        return <li key={id ?? index}>
          {data.start} — {data.end} · {detail} · {data.hypothesis} · {data.checks.join(". ")} · {data.dataset || "источник не указан"} · {data.model}
        </li>;
      })}</ul>
    </details></div>
    {linkedWork
      ? <p className="incident-linked"><a className="button button-subtle" href={linkedWork}>Открыть работу</a></p>
      : canCreate && office && <WorkForm incident={incident} office={office} onCreate={onCreate} onError={onError} />}
    {incident.dispatchable && <label className="incident-select">
      <input type="checkbox" checked={selected}
        onChange={(event) => onSelect(incident.id, event.currentTarget.checked)} /> Включить выезд в маршрут
    </label>}
  </article>;
}

function Incidents() {
  const [data, setData] = useState<IncidentList>({ incidents: [], offices: [] });
  const [startOffice, setStartOffice] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [canCreate, setCanCreate] = useState(false);
  const [status, setStatus] = useState("Загрузка…");

  useEffect(() => {
    async function load() {
      try {
        await window.peiSession;
        setCanCreate(window.peiCan("operations.create"));
        const scope = focusedOffice ? "?" + new URLSearchParams({ office_id: focusedOffice }) : "";
        const list = await request<IncidentList>("/api/incidents" + scope);
        const focus = list.incidents.find((incident) => incident.id === focusedIncident);
        setStartOffice(focus?.office_id ?? focusedOffice ?? list.offices[0]?.id ?? "");
        setData(list);
        setStatus(list.incidents.length ? "" : "Зарегистрируйте сигнал в карточке ночной диагностики.");
      } catch (error) {
        setStatus(errorMessage(error));
      }
    }
    void load();
  }, []);

  useEffect(() => {
    if (focusedIncident) document.getElementById(`incident-${focusedIncident}`)?.scrollIntoView();
  }, [data.offices]);

  function select(id: string, checked: boolean) {
    if (checked && selected.length >= 8) {
      setStatus("Выберите не более восьми выездов.");
      return;
    }
    setSelected(checked ? [...selected, id] : selected.filter((item) => item !== id));
  }

  function update(incident: Incident) {
    setData((current) => ({
      ...current,
      incidents: current.incidents.map((item) => item.id === incident.id ? incident : item),
    }));
    setStatus("Работа создана. Её можно включить в маршрут.");
  }

  function dispatch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected.length) return;
    const params = new URLSearchParams({ start_office_id: startOffice });
    for (const id of selected) params.append("incident_id", id);
    location.assign("/navigation?" + params);
  }

  const offices = new Map(data.offices.map((office) => [office.id, office]));
  return <DispatchLayout title="Инциденты" description="Сигналы перерасхода, выездная диагностика и маршрут бригады.">
    <details className="card lab-card" open={!data.incidents.length}>
      <summary>Как зарегистрировать инцидент и назначить выезд</summary>
      <ol><li>Откройте <a href="/anomalies">диагностику отклонений</a> и выберите отделение с обнаруженным сигналом.</li>
        <li>В карточке сигнала нажмите «Зарегистрировать инцидент».</li>
        <li>Вернитесь сюда, откройте инцидент и создайте выездную работу. Отметьте работы для сравнения маршрутов.</li></ol>
    </details>
    <section className="card lab-card" aria-label="Подбор маршрута">
      <form id="dispatch" className="lab-form" onSubmit={dispatch}>
        <label className="field">Стартовое отделение бригады
          <select name="start_office_id" required value={startOffice} onChange={(event) => setStartOffice(event.target.value)}>
            {data.offices.map((office) => <option key={office.id} value={office.id}>{office.name}</option>)}
          </select>
        </label>
        <button className="button button-primary" type="submit" disabled={!selected.length}>Сравнить маршруты</button>
      </form>
      <p className="lab-details">Отметьте до восьми выездов в списке.</p>
      <p id="incidents-status" className="lab-status" role="status">{status}</p>
    </section>
    <div id="incidents-list">
      {data.incidents.map((incident) => <IncidentCard key={incident.id} incident={incident}
        office={offices.get(incident.office_id)} canCreate={canCreate} selected={selected.includes(incident.id)}
        onSelect={select} onCreate={update} onError={setStatus} />)}
    </div>
  </DispatchLayout>;
}

const root = createRoot(document.getElementById("root")!);
flushSync(() => root.render(<Incidents />));
