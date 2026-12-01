import { useEffect, useState, type FormEvent } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { DispatchLayout } from "./dispatch-layout";
import { SearchableSelect } from "./entity-search";
import { isCalendarDate, officeCalendarDate } from "./resource-periods";
import { addDays } from "./operations-api";

type Office = { id: string; name: string; region_id: string; region_name: string; group_id?: string; timezone: string };
type Observation = {
  id?: string;
  data: {
    id?: string;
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
  resource: string;
  safety_priority: boolean;
  due_at: string | null;
  assignee: string | null;
};
type IncidentList = { incidents: Incident[]; offices: Office[] };
type Signal = { id: string; status: string; unit: string; period: { start: string; end_exclusive: string }; observation: { quantity: number; baseline: number; excess: number; residual_cost_rub: number | null }; hypothesis: string; action: { summary: string; checks?: string[] } };
type ArchiveIncident = { id: string; office_id: string; type: string; opened_at: string; status: string; severity: string; restored_at: string; impact: string; estimated_loss_rate_rub_hour: string; response_minutes: string; restoration_minutes: string };
type ArchiveList = { dataset_id: string; incidents: ArchiveIncident[]; offices: Pick<Office, "id" | "name" | "region_id">[] };
type Tab = "signals" | "open" | "dispatch" | "closed" | "archive";

const query = new URLSearchParams(location.search);
const focusedIncident = query.get("id");
const focusedOffice = query.get("office_id");
const workStates: Record<string, string> = {
  planned: "Запланирована", assigned: "Назначена", accepted: "Принята",
  in_progress: "В работе", completed: "Выполнена", verified: "Проверена",
  rejected: "Отклонена", cancelled: "Отменена",
};
const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const calendarDate = new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC" });

function showPeriod(start: string, endExclusive: string) {
  if (!isCalendarDate(start) || !isCalendarDate(endExclusive) || start >= endExclusive) return `${start} — ${endExclusive}`;
  const last = addDays(endExclusive, -1);
  const format = (day: string) => calendarDate.format(new Date(`${day}T12:00:00Z`));
  return start === last ? format(start) : `${format(start)} — ${format(last)}`;
}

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
      {showPeriod(incident.period_start, incident.period_end)} · {workStates[incident.work_status ?? ""] || "Выезд ещё не создан"}
    </p>
    <p>{incident.safety_priority ? "Аварийный приоритет · " : ""}{incident.due_at ? `Срок: ${new Date(incident.due_at).toLocaleString("ru-RU", {timeZone: office?.timezone ?? "UTC"})} · ` : ""}Исполнитель: {incident.assignee || "не назначен"}</p>
    <div className="incident-observations"><details>
      <summary>Наблюдения и гипотезы ({incident.observations.length})</summary>
      <ul>{incident.observations.map(({ id, data }, index) => {
        const assessment = data.residual_cost_rub == null ? "" : ` · ${numbers.format(Number(data.residual_cost_rub))} ₽ по тарифу`;
        const detail = `Факт ${numbers.format(Number(data.quantity))}, база ${numbers.format(Number(data.baseline))}, отклонение ${numbers.format(Number(data.excess))} ${data.unit}${assessment}`;
        return <li key={id ?? index}>
          {showPeriod(data.start, data.end)} · {detail} · {data.hypothesis} · {data.checks.join(". ")} · {data.dataset || "источник не указан"} · {data.model}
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
  const [tab, setTab] = useState<Tab>("open");
  const [archive, setArchive] = useState<ArchiveList | null>(null);
  const [archiveError, setArchiveError] = useState("");
  const [archiveOffice, setArchiveOffice] = useState("");
  const [archiveSearch, setArchiveSearch] = useState("");
  const [search, setSearch] = useState("");
  const [officeFilter, setOfficeFilter] = useState(focusedOffice ?? "");
  const [resource, setResource] = useState("electricity");
  const [regionFilter, setRegionFilter] = useState([...new Set(query.getAll("region").filter(Boolean))]);
  const [groupFilter, setGroupFilter] = useState(query.get("group") ?? "");
  const [resourceFilter, setResourceFilter] = useState(query.get("resource") ?? "");
  const [priorityFilter, setPriorityFilter] = useState(query.get("priority") === "urgent" ? "urgent" : "");
  const [workStatusFilter, setWorkStatusFilter] = useState("");
  const [dueFilter, setDueFilter] = useState("");
  const [assigneeFilter, setAssigneeFilter] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [signals, setSignals] = useState<Signal[] | null>(null);
  const [signalStatus, setSignalStatus] = useState("Выберите отделение и рассчитайте диагностику.");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    async function load() {
      try {
        await window.peiSession;
        setCanCreate(window.peiCan("operations.create"));
        const list = await request<IncidentList>("/api/incidents");
        const focus = list.incidents.find((incident) => incident.id === focusedIncident);
        if (focus && (focus.work_status === "verified" || focus.work_status === "cancelled")) setTab("closed");
        setStartOffice(focus?.office_id ?? focusedOffice ?? list.offices[0]?.id ?? "");
        setData(list);
        setStatus("");
        const options = await request<{ date_max: string }>("/api/demo/simulation/office/options");
        const last = new Date(options.date_max + "T00:00:00Z");
        const quarter = new Date(Date.UTC(last.getUTCFullYear(), Math.floor(last.getUTCMonth() / 3) * 3, 1));
        last.setUTCDate(last.getUTCDate() + 1);
        setStart(quarter.toISOString().slice(0, 10));
        setEnd(last.toISOString().slice(0, 10));
      } catch (error) {
        setStatus(errorMessage(error));
      }
    }
    void load();
  }, []);

  useEffect(() => {
    if (focusedIncident) document.getElementById(`incident-${focusedIncident}`)?.scrollIntoView();
  }, [data.offices]);

  useEffect(() => {
    if (tab !== "archive" || archive || archiveError) return;
    void request<ArchiveList>("/api/incidents/archive").then(setArchive).catch((error) => setArchiveError(errorMessage(error)));
  }, [tab, archive, archiveError]);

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
  const regionOptions = [...new Map(data.offices.map((office) => [office.region_id, office.region_name || office.region_id]))]
    .sort((left, right) => left[1].localeCompare(right[1], "ru"));
  const groupOptions = [...new Set(data.offices.filter((office) => !regionFilter.length || regionFilter.includes(office.region_id))
    .flatMap((office) => office.group_id ? [office.group_id] : []))].sort();
  const dueBoundary = dueFilter ? new Date(dueFilter + "T00:00:00").getTime() : null;
  const dueOrder = (item: Incident) => item.due_at ? new Date(item.due_at).getTime() : Number.MAX_SAFE_INTEGER;
  const closed = (item: Incident) => item.work_status === "verified" || item.work_status === "cancelled";
  const counts = { open: data.incidents.filter((item) => !closed(item)).length, dispatch: data.incidents.filter((item) => item.dispatchable).length, closed: data.incidents.filter(closed).length };
  const visible = data.incidents.filter((item) => {
    const matchesTab = tab === "closed" ? closed(item) : tab === "dispatch" ? item.dispatchable : !closed(item);
    return matchesTab && (!officeFilter || item.office_id === officeFilter) &&
      (!regionFilter.length || regionFilter.includes(offices.get(item.office_id)?.region_id ?? "")) &&
      (!groupFilter || offices.get(item.office_id)?.group_id === groupFilter) &&
      (!resourceFilter || item.resource === resourceFilter) &&
      (!priorityFilter || (priorityFilter === "urgent") === item.safety_priority) &&
      (!workStatusFilter || (workStatusFilter === "no_work" ? !item.work_status : item.work_status === workStatusFilter)) &&
      (dueBoundary === null || (item.due_at != null && officeCalendarDate(offices.get(item.office_id)?.timezone ?? "UTC", new Date(item.due_at)).getTime() <= dueBoundary)) &&
      (!assigneeFilter || (assigneeFilter === "unassigned" ? !item.assignee : `assignee:${item.assignee}` === assigneeFilter)) &&
      `${item.id} ${item.title} ${item.office_id} ${offices.get(item.office_id)?.name ?? ""} ${item.assignee ?? ""}`.toLowerCase().includes(search.toLowerCase());
  }).sort((a, b) => Number(b.safety_priority) - Number(a.safety_priority) || dueOrder(a) - dueOrder(b));

  async function diagnose(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isCalendarDate(start) || !isCalendarDate(end) || start >= end) {
      setSignals(null); setSignalStatus("Укажите корректные даты: конечная дата не может быть раньше начальной."); return;
    }
    setBusy(true); setSignals(null); setSignalStatus("Рассчитываем сигналы…");
    try {
      const result = await request<{ analysis: { status: string }; recommendations: Signal[] }>("/api/demo/anomalies", { office_id: officeFilter, resource, start, end });
      const found = result.recommendations.filter((item) => item.status === "potential");
      setSignals(found);
      setSignalStatus(found.length ? "" : ({ not_applicable: "Ресурс отсутствует в архиве отделения.", unavailable: "Нет данных для сопоставления.", low_confidence: "Недостаточно истории для надёжной оценки." } as Record<string, string>)[result.analysis.status] || "За выбранный период сигналы не обнаружены.");
    } catch (error) { setSignalStatus(errorMessage(error)); }
    finally { setBusy(false); }
  }

  async function register(signal: Signal) {
    setBusy(true);
    try {
      const result = await request<{ incident: Incident }>("/api/incidents/register", { office_id: officeFilter, resource, start, end, source_mode: "daily", recommendation_id: signal.id });
      location.assign("/incidents?" + new URLSearchParams({ id: result.incident.id }));
    } catch (error) { setSignalStatus(errorMessage(error)); setBusy(false); }
  }

  return <DispatchLayout title="Инциденты" description="Сигналы перерасхода, выездная диагностика и маршрут бригады.">
    <nav className="card lab-card" aria-label="Очередь инцидентов">
      {([ ["signals", `Новые сигналы${signals ? ` (${signals.length})` : ""}`], ["open", `Открытые инциденты (${counts.open})`], ["dispatch", `Выезды (${counts.dispatch})`], ["closed", `Закрытые (${counts.closed})`], ["archive", "Архив"] ] as [Tab, string][]).map(([key, label]) => <button key={key} type="button" className="button button-subtle" aria-pressed={tab === key} onClick={() => setTab(key)}>{label}</button>)}
    </nav>
    {tab !== "archive" && <section className="card lab-card">
      <label className="field">Отделение
        <select disabled={busy} value={officeFilter} onChange={(event) => { setOfficeFilter(event.target.value); setSignals(null); setSignalStatus("Рассчитайте диагностику для выбранного отделения."); }}>
          <option value="">Все доступные отделения</option>{data.offices.map((office) => <option key={office.id} value={office.id}>{office.name}</option>)}
        </select>
      </label>
      {tab !== "signals" && <>
        <label className="field">Поиск по объекту, ID или исполнителю<input value={search} onChange={(event) => setSearch(event.target.value)} /></label>
        <SearchableSelect label="Регионы" multiple value={regionFilter}
          options={[{ value: "", label: "Все регионы" }, ...regionOptions.map(([value, label]) => ({ value, label }))]}
          onChange={(values) => { setRegionFilter(values); setGroupFilter(""); }} />
        <label className="field">Группа<select value={groupFilter} onChange={(event) => setGroupFilter(event.target.value)}><option value="">Все группы</option>{groupOptions.map((group) => <option key={group} value={group}>{group}</option>)}</select></label>
        <label className="field">Ресурс<select value={resourceFilter} onChange={(event) => setResourceFilter(event.target.value)}><option value="">Все ресурсы</option><option value="electricity">Электричество</option><option value="heat">Тепло</option><option value="water">Вода</option><option value="gas">Газ</option></select></label>
        <label className="field">Приоритет<select value={priorityFilter} onChange={(event) => setPriorityFilter(event.target.value)}><option value="">Все приоритеты</option><option value="urgent">Аварийный</option><option value="normal">Обычный</option></select></label>
        <label className="field">Статус работы<select value={workStatusFilter} onChange={(event) => setWorkStatusFilter(event.target.value)}><option value="">Все статусы</option><option value="no_work">Работа не создана</option>{Object.entries(workStates).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <label className="field">Срок до включительно<input type="date" value={dueFilter} onChange={(event) => setDueFilter(event.target.value)} /></label>
        <label className="field">Исполнитель<select value={assigneeFilter} onChange={(event) => setAssigneeFilter(event.target.value)}><option value="">Все исполнители</option><option value="unassigned">Не назначен</option>{[...new Set(data.incidents.map((item) => item.assignee).filter((value): value is string => Boolean(value)))].sort().map((value) => <option key={value} value={`assignee:${value}`}>{value}</option>)}</select></label>
      </>}
      {tab === "signals" && <form className="lab-form" onSubmit={diagnose}>
        <label className="field">Ресурс<select disabled={busy} value={resource} onChange={(event) => { setResource(event.target.value); setSignals(null); setSignalStatus("Рассчитайте диагностику для выбранного ресурса."); }}><option value="electricity">Электричество</option><option value="heat">Тепло</option><option value="water">Вода</option><option value="gas">Газ</option></select></label>
        <label className="field">Начало<input disabled={busy} type="date" value={start} onChange={(event) => { setStart(event.target.value); setSignals(null); setSignalStatus("Рассчитайте диагностику для выбранного периода."); }} required /></label>
        <label className="field">По дату включительно<input disabled={busy} type="date" value={end && isCalendarDate(end) ? addDays(end, -1) : ""} onChange={(event) => { setEnd(event.target.value && isCalendarDate(event.target.value) ? addDays(event.target.value, 1) : ""); setSignals(null); setSignalStatus("Рассчитайте диагностику для выбранного периода."); }} required /></label>
        <button className="button button-primary" disabled={busy || !officeFilter}>Рассчитать диагностику</button>
      </form>}
    </section>}
    {tab === "archive" && <section className="card lab-card">
      <p>Архивные события доступны только для просмотра и не входят в рабочую очередь. {archive && `Источник: ${archive.dataset_id}.`}</p>
      <label className="field">Отделение<select value={archiveOffice} onChange={(event) => setArchiveOffice(event.target.value)}><option value="">Все доступные отделения</option>{archive?.offices.filter((office) => archive.incidents.some((incident) => incident.office_id === office.id)).map((office) => <option key={office.id} value={office.id}>{office.name}</option>)}</select></label>
      <label className="field">Поиск по ID, типу или отделению<input value={archiveSearch} onChange={(event) => setArchiveSearch(event.target.value)} /></label>
      {archiveError && <p role="alert">{archiveError} <button type="button" className="button button-subtle" onClick={() => setArchiveError("")}>Повторить</button></p>}
      {!archive && !archiveError && <p role="status">Загрузка архива…</p>}
      {archive && (() => {
        const offices = new Map(archive.offices.map((office) => [office.id, office]));
        const rows = archive.incidents.filter((incident) => (!archiveOffice || incident.office_id === archiveOffice) && `${incident.id} ${incident.type} ${incident.office_id} ${offices.get(incident.office_id)?.name ?? ""}`.toLowerCase().includes(archiveSearch.toLowerCase()));
        return rows.length ? rows.map((incident) => <article className="card lab-card" key={incident.id}>
          <h2>{offices.get(incident.office_id)?.name || incident.office_id} · {incident.type}</h2>
          <p>ID: {incident.id} · Открыт: {incident.opened_at || "не указано"} · Восстановление: {incident.restored_at || "не указано"}</p>
          <p>Статус источника: {incident.status || "не указан"} · Уровень: {incident.severity || "не указан"} · Последствие: {incident.impact || "не указано"}</p>
          <p>Оценка потерь: {incident.estimated_loss_rate_rub_hour ? `${incident.estimated_loss_rate_rub_hour} ₽/ч` : "нет данных"} · Реакция: {incident.response_minutes ? `${incident.response_minutes} мин` : "нет данных"} · Восстановление: {incident.restoration_minutes ? `${incident.restoration_minutes} мин` : "нет данных"}</p>
        </article>) : <p>Архивных событий для выбранных условий нет.</p>;
      })()}
    </section>}
    {tab === "signals" && <section><p role="status">{signalStatus}</p>{signals?.map((signal) => {
      const linked = data.incidents.find((item) => item.observations.some(({ data: observation }) => observation.id === signal.id));
      return <article className="card lab-card" key={signal.id}><h2>Суточный расход выше базы</h2><p>{showPeriod(signal.period.start, signal.period.end_exclusive)} · факт {numbers.format(Number(signal.observation.quantity))}, база {numbers.format(Number(signal.observation.baseline))}, превышение {numbers.format(Number(signal.observation.excess))} {signal.unit}</p><p>{signal.hypothesis}</p><p>{signal.observation.residual_cost_rub == null ? "Стоимость отклонения неизвестна" : `Оценка отклонения: ${numbers.format(Number(signal.observation.residual_cost_rub))} ₽`}</p><p>{signal.action.summary}</p><ul>{signal.action.checks?.map((check) => <li key={check}>{check}</li>)}</ul>{linked ? <a href={"/incidents?" + new URLSearchParams({ id: linked.id })}>Открыть инцидент</a> : canCreate && <button className="button button-primary" disabled={busy} onClick={() => void register(signal)}>Зарегистрировать инцидент</button>} <a href={"/anomalies?" + new URLSearchParams({ office_id: officeFilter, resource, start, end })}>Открыть диагностику и источники</a></article>;
    })}</section>}
    {tab === "dispatch" && <section className="card lab-card" aria-label="Подбор маршрута">
      <form id="dispatch" className="lab-form" onSubmit={dispatch}>
        <label className="field">Стартовое отделение бригады
          <select name="start_office_id" required value={startOffice} onChange={(event) => setStartOffice(event.target.value)}>
            {data.offices.map((office) => <option key={office.id} value={office.id}>{office.name}</option>)}
          </select>
        </label>
        <button className="button button-primary" type="submit" disabled={!selected.length}>Сравнить маршруты</button>
      </form>
      <p className="lab-details">Отметьте до восьми выездов в списке.</p>
    </section>}
    <p id="incidents-status" className="lab-status" role="status">{status}</p>
    {tab !== "signals" && tab !== "archive" && <div id="incidents-list">
      {!visible.length && <p>В этой очереди нет записей с выбранными фильтрами. <button className="button button-subtle" onClick={() => { setOfficeFilter(""); setSearch(""); setRegionFilter([]); setGroupFilter(""); setResourceFilter(""); setPriorityFilter(""); setWorkStatusFilter(""); setDueFilter(""); setAssigneeFilter(""); }}>Сбросить фильтры</button> <button className="button button-subtle" onClick={() => setTab("signals")}>Открыть сигналы</button></p>}
      {visible.map((incident) => <IncidentCard key={incident.id} incident={incident}
        office={offices.get(incident.office_id)} canCreate={canCreate} selected={selected.includes(incident.id)}
        onSelect={select} onCreate={update} onError={setStatus} />)}
    </div>}
  </DispatchLayout>;
}

const root = createRoot(document.getElementById("root")!);
flushSync(() => root.render(<Incidents />));
